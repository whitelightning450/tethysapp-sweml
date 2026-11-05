"""
S3 access and model-specific data locations for the SWEML app.

This module has no Django/Tethys imports so it can be unit tested on its own. Credentials are never read from
source: boto3's standard provider chain (AWS_PROFILE, AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, ~/.aws/credentials)
is used, with the legacy AWSaccessKeys.csv only as a last resort when the chain finds nothing.
"""
import datetime
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.exceptions import ClientError, NoCredentialsError

BUCKET_NAME = os.environ.get("SWEML_BUCKET_NAME", "national-snow-model")

MODEL_V1 = "SWEMLv1.0"
MODEL_REGIONAL_V1 = "SWEML_regionalv1.0"
MODEL_V2 = "SWEMLv2.0"
MODEL_IDS = (MODEL_V1, MODEL_REGIONAL_V1, MODEL_V2)

REGION_IDS = ("Tuolumne_Basin", "UCRB")

# Model-specific prefixes (no trailing slash). The V2 prefix can be overridden without a code change.
V1_GEOJSON_PREFIX = "Neural_Network/Hold_Out_Year/Daily/GeoJSON"
V1_CSV_PREFIX = "Neural_Network/Hold_Out_Year/Daily/csv"
V2_GEOJSON_PREFIX = os.environ.get("SWEML_V2_GEOJSON_PREFIX", "SWEMLv2.0/DailyPredictions/GeoJSON")

V1_LAYER_NAME = "SWE"
V2_LAYER_NAME = "SWE_SWEMLv2.0"

# Properties every feature must carry for the map and popup to work.
REQUIRED_PROPERTIES = ("SWE", "x", "y")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MISSING_CODES = {"NoSuchKey", "404", "NotFound"}


class InvalidRequest(ValueError):
    """The model, region or date supplied by the user is not valid."""


# Shown to the browser for any access failure; it never includes the bucket, object key or AWS error details.
ACCESS_ERROR_MESSAGE = "SWE data could not be accessed. Check the AWS credentials configured for this portal."


class DataUnavailable(Exception):
    """The requested object does not exist in the bucket."""


class DataAccessError(Exception):
    """Credentials are missing or the bucket refused the request."""


class DataFormatError(Exception):
    """The object exists but does not have the expected structure."""


def get_credentialed_session():
    session = boto3.Session()
    if session.get_credentials() is not None:
        return session
    csv_path = Path(__file__).parent / "AWSaccessKeys.csv"
    if csv_path.exists():
        import pandas as pd
        access = pd.read_csv(csv_path)
        return boto3.Session(
            aws_access_key_id=access["Access key ID"][0],
            aws_secret_access_key=access["Secret access key"][0],
        )
    raise DataAccessError(
        "No AWS credentials found. Configure AWS_PROFILE, AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or "
        "~/.aws/credentials."
    )


@lru_cache(maxsize=1)
def get_s3_client():
    return get_credentialed_session().client("s3")


def point_failure_title(error, lat, lon):
    """Plot title for a failed point-series read: a missing object is "No Data Found", an access failure is not."""
    if isinstance(error, DataAccessError):
        return ACCESS_ERROR_MESSAGE
    return f"No Data Found for SWE at Lat: {lat:.3f} Lon: {lon:.3f}"


def parse_date(date):
    """Return a validated YYYY-MM-DD string."""
    if not date or not _DATE_RE.match(date):
        raise InvalidRequest(f"Invalid date '{date}'. Expected YYYY-MM-DD.")
    try:
        datetime.datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise InvalidRequest(f"Invalid date '{date}'.")
    return date


def geojson_location(model_id, date, region_id=None):
    """
    Return (key, layer_name) of the daily GeoJSON for the model. Unknown models raise InvalidRequest so that a
    model can never fall into another model's data path.
    """
    date = parse_date(date)
    if model_id == MODEL_V1:
        return f"{V1_GEOJSON_PREFIX}/SWE_{date}.geojson", V1_LAYER_NAME
    if model_id == MODEL_V2:
        return f"{V2_GEOJSON_PREFIX}/SWE_{date}.geojson", V2_LAYER_NAME
    if model_id == MODEL_REGIONAL_V1:
        if region_id not in REGION_IDS:
            raise InvalidRequest(f"Invalid region '{region_id}'.")
        year = int(date[0:4]) - 1 if int(date[5:7]) < 10 else int(date[0:4])
        return f"SWEMLv1Regional/{region_id}/{year}/Data/GeoJSON/SWE_{date}.geojson", f"SWE_{region_id}"
    raise InvalidRequest(f"Unknown model '{model_id}'.")


def _client_error(error, key):
    code = error.response.get("Error", {}).get("Code", "")
    if code in _MISSING_CODES:
        return DataUnavailable(f"Object not found: {key}")
    return DataAccessError(f"S3 request for {key} failed with code {code}")


def read_object_bytes(key):
    try:
        return get_s3_client().get_object(Bucket=BUCKET_NAME, Key=key)["Body"].read()
    except NoCredentialsError:
        raise DataAccessError("No AWS credentials found.")
    except ClientError as e:
        raise _client_error(e, key)


def _validate_geojson(data, label):
    features = data.get("features") if isinstance(data, dict) else None
    if data.get("type") != "FeatureCollection" or not features:
        raise DataFormatError(f"{label} is not a non-empty FeatureCollection.")
    props = features[0].get("properties") or {}
    missing = [p for p in REQUIRED_PROPERTIES if p not in props]
    if missing:
        raise DataFormatError(f"{label} features are missing properties: {', '.join(missing)}")
    return data


def read_geojson(key):
    """Download and validate a daily SWE GeoJSON. The data is returned unmodified."""
    data = json.loads(read_object_bytes(key).decode("utf-8"))
    return _validate_geojson(data, key)


# Development-only override: SWEML_DEV_LOCAL_V2_GEOJSON names ONE absolute local file (kept outside the repository)
# that is served instead of S3 for SWEMLv2.0 and only for the date in its filename (SWE_<YYYY-MM-DD>*.geojson).
# The path comes from the server's environment, never from a request, and callers must also pass debug=True.
DEV_LOCAL_V2_ENV = "SWEML_DEV_LOCAL_V2_GEOJSON"
_LOCAL_NAME_RE = re.compile(r"^SWE_(\d{4}-\d{2}-\d{2})(?:_[A-Za-z0-9._-]+)?\.geojson$")


def dev_local_v2_file(debug):
    """Return (path, date) of the configured local V2 file, None if unset/disabled; raise DataFormatError if bad."""
    configured = os.environ.get(DEV_LOCAL_V2_ENV)
    if not configured or not debug:
        return None
    path = Path(configured)
    match = _LOCAL_NAME_RE.match(path.name)
    if not path.is_absolute() or not match:
        raise DataFormatError(f"{DEV_LOCAL_V2_ENV} must be an absolute path to a SWE_<YYYY-MM-DD>*.geojson file.")
    if path.is_symlink() or not path.is_file():
        raise DataFormatError(f"{DEV_LOCAL_V2_ENV} does not point to a regular file.")
    package_root = Path(__file__).resolve().parent.parent.parent
    if package_root in path.resolve().parents:
        raise DataFormatError(f"{DEV_LOCAL_V2_ENV} must point outside the repository.")
    return path, parse_date(match.group(1))


def read_local_geojson(path):
    """Read and validate a local development GeoJSON. The data is returned unmodified."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DataFormatError(f"Local GeoJSON could not be read: {type(e).__name__}")
    return _validate_geojson(data, Path(path).name)


def list_available_dates(prefix, max_keys=1000):
    """Dates (YYYY-MM-DD) of SWE_<date>.geojson objects under a prefix."""
    try:
        response = get_s3_client().list_objects_v2(Bucket=BUCKET_NAME, Prefix=f"{prefix}/SWE_", MaxKeys=max_keys)
    except (ClientError, NoCredentialsError, DataAccessError):
        return []
    dates = []
    for obj in response.get("Contents", []):
        match = re.search(r"SWE_(\d{4}-\d{2}-\d{2})\.geojson$", obj["Key"])
        if match:
            dates.append(match.group(1))
    return sorted(dates)


# The newest available date is looked up with one narrowly scoped listing of the model's own prefix and cached
# briefly so page loads do not list S3 every time. The cache is per server process and refreshes after the TTL.
LATEST_DATE_TTL_SECONDS = 300
_latest_cache = {}


def latest_available_date(prefix, now=time.monotonic):
    """Most recent SWE_<date>.geojson date under the prefix, or None if it cannot be determined."""
    cached = _latest_cache.get(prefix)
    if cached and now() - cached[0] < LATEST_DATE_TTL_SECONDS:
        return cached[1]
    dates = list_available_dates(prefix)
    latest = dates[-1] if dates else None
    if latest:  # failures and empty listings are not cached
        _latest_cache[prefix] = (now(), latest)
    return latest
