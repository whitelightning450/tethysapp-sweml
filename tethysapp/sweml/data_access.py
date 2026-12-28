"""
S3 access and model-specific data locations for the SWEML app.

This module has no Django/Tethys imports so it can be unit tested on its own. Credentials are never read from
source: boto3's standard provider chain (AWS_PROFILE, AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, ~/.aws/credentials)
is used, with the legacy AWSaccessKeys.csv only as a last resort when the chain finds nothing.
SWEML_AWS_ACCESS_KEY_ID/SWEML_AWS_SECRET_ACCESS_KEY, when both are set, come first; otherwise, when
SWEML_S3_READER_ROLE_ARN is set, the session reads as that role, assumed from the chain's credentials.
"""
import datetime
import io
import json
import logging
import os
import re
import time
from functools import lru_cache
from pathlib import Path

import boto3
import pandas as pd
from botocore.client import Config
from botocore.credentials import DeferredRefreshableCredentials
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, PartialCredentialsError, ProfileNotFound
from botocore.session import get_session

log = logging.getLogger(__name__)

_STS_CONFIG = Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2, "mode": "standard"})

BUCKET_NAME = os.environ.get("SWEML_BUCKET_NAME", "national-snow-model")

MODEL_V1 = "SWEMLv1.0"
MODEL_REGIONAL_V1 = "SWEML_regionalv1.0"
MODEL_V2 = "SWEMLv2.0"
# Experimental one-date native NWM 1-km Utah product. Development-only: it exists only when a local file is configured
# (see dev_utah_nwm_file) and is never read from S3 or served for another model.
MODEL_UTAH_NWM = "SWEMLv2.0_UtahNWM"
MODEL_IDS = (MODEL_V1, MODEL_REGIONAL_V1, MODEL_V2)

REGION_IDS = ("Tuolumne_Basin", "UCRB")

# Model-specific prefixes (no trailing slash). The V2 prefix can be overridden without a code change.
V1_GEOJSON_PREFIX = "Neural_Network/Hold_Out_Year/Daily/GeoJSON"
V1_CSV_PREFIX = "Neural_Network/Hold_Out_Year/Daily/csv"
V2_GEOJSON_PREFIX = os.environ.get("SWEML_V2_GEOJSON_PREFIX", "SWEMLv2.0/DailyPredictions/GeoJSON")

V1_LAYER_NAME = "SWE"
V2_LAYER_NAME = "SWE_SWEMLv2.0"
UTAH_NWM_LAYER_NAME = "SWE_UtahNWM"
UTAH_NWM_LABEL = "SWEMLv2.0 \u2014 Utah NWM 1-km (Experimental)"

# Properties every feature must carry for the map and popup to work.
REQUIRED_PROPERTIES = ("SWE", "x", "y")

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_MISSING_CODES = {"NoSuchKey", "404", "NotFound"}


class InvalidRequest(ValueError):
    """The model, region or date supplied by the user is not valid."""


# Shown to the browser for any access failure; it never includes the bucket, object key or AWS error details.
ACCESS_ERROR_MESSAGE = "SWE data could not be accessed. Check the AWS credentials configured for this portal."
CONNECTION_ERROR_MESSAGE = "SWE data could not be reached. Please try again later."


class DataUnavailable(Exception):
    """The requested object does not exist in the bucket."""


class DataAccessError(Exception):
    """Credentials are missing or the bucket refused the request."""

    user_message = ACCESS_ERROR_MESSAGE


class DataConnectionError(DataAccessError):
    """S3 could not be reached, or the transfer failed."""

    user_message = CONNECTION_ERROR_MESSAGE


class DataFormatError(Exception):
    """The object exists but does not have the expected structure."""


def _assumed_role_session(role_arn):
    """A session reading as role_arn, renewing its credentials before they expire (the app runs for weeks)."""
    external_id = os.environ.get("SWEML_S3_READER_EXTERNAL_ID")

    def assume():
        kwargs = dict(RoleArn=role_arn, RoleSessionName="sweml-national-snow-model", DurationSeconds=3600)
        if external_id:
            kwargs["ExternalId"] = external_id
        sts = boto3.client("sts", region_name=os.environ.get("AWS_REGION", "us-east-1"), config=_STS_CONFIG)
        try:
            creds = sts.assume_role(**kwargs)["Credentials"]
        except Exception:
            log.error("SWEML could not assume %s (external_id set: %s)", role_arn, bool(external_id), exc_info=True)
            raise
        return {
            "access_key": creds["AccessKeyId"],
            "secret_key": creds["SecretAccessKey"],
            "token": creds["SessionToken"],
            "expiry_time": creds["Expiration"].isoformat(),
        }

    botocore_session = get_session()
    botocore_session._credentials = DeferredRefreshableCredentials(refresh_using=assume, method="sts-assume-role")
    return boto3.Session(botocore_session=botocore_session)


def get_credentialed_session():
    # Keys given for this app win (the CIROH portal's documented fallback), then its cross-account reader role.
    key_id = os.environ.get("SWEML_AWS_ACCESS_KEY_ID")
    secret = os.environ.get("SWEML_AWS_SECRET_ACCESS_KEY")
    if key_id and secret:
        return boto3.Session(aws_access_key_id=key_id, aws_secret_access_key=secret)
    role_arn = os.environ.get("SWEML_S3_READER_ROLE_ARN")
    if role_arn:
        return _assumed_role_session(role_arn)
    session = boto3.Session()
    if session.get_credentials() is not None:
        return session
    csv_path = Path(__file__).parent / "AWSaccessKeys.csv"
    if csv_path.exists():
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
        return error.user_message
    return f"No Data Found for SWE at Lat: {lat:.3f} Lon: {lon:.3f}"


def parse_date(date):
    """Return a validated YYYY-MM-DD string."""
    if not isinstance(date, str) or not _DATE_RE.fullmatch(date):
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


def water_year_start(date):
    """Calendar year in which the water year (1 October to 30 September) containing the date begins."""
    year, month = int(parse_date(date)[:4]), int(date[5:7])
    if not 1900 <= year <= 2100:
        raise InvalidRequest(f"Date out of range: {date!r}.")
    return year if month >= 10 else year - 1


def point_coordinates(props):
    """(lat, lon) from a selected feature's properties. They come from the browser, so only real in-range numbers pass."""
    lat, lon = props.get("y"), props.get("x")
    for value, limit in ((lat, 90), (lon, 180)):
        # the range test also rejects NaN and infinity
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not -limit <= value <= limit:
            raise InvalidRequest("Invalid cell coordinates.")
    return lat, lon


def point_csv_key(layer_name, start_year, lat, lon):
    """
    S3 key of a V1 or regional point CSV. The layer name comes from the browser and is matched exactly against the known
    layers; start_year and lat/lon must come from water_year_start and point_coordinates.
    """
    if layer_name == V1_LAYER_NAME:
        directory = V1_CSV_PREFIX
    else:
        region = next((r for r in REGION_IDS if layer_name == f"SWE_{r}"), None)
        if region is None:
            raise InvalidRequest(f"Unknown plot layer {layer_name!r}.")
        directory = f"SWEMLv1Regional/{region}/{start_year}/Data/csv"
    return f"{directory}/swe_1000m_{lat:.3f}_{lon:.3f}.csv"


def parse_point_csv(raw):
    """Point series as a DataFrame: dates first, SWE second. Blank, text or infinite SWE stays missing, never zero."""
    try:
        frame = pd.read_csv(io.BytesIO(raw))
        frame["date"] = pd.to_datetime(frame["date"])
        swe = frame.columns[1]
        frame[swe] = pd.to_numeric(frame[swe], errors="coerce").replace([float("inf"), float("-inf")], float("nan"))
    except (ValueError, TypeError, KeyError, IndexError) as e:
        raise DataFormatError(f"Point CSV could not be parsed: {type(e).__name__}")
    return frame[frame["date"].notna()]


def _client_error(error, key):
    code = error.response.get("Error", {}).get("Code", "")
    if code in _MISSING_CODES:
        return DataUnavailable(f"Object not found: {key}")
    return DataAccessError(f"S3 request for {key} failed with code {code}")


def read_object_bytes(key):
    try:
        return get_s3_client().get_object(Bucket=BUCKET_NAME, Key=key)["Body"].read()
    except (NoCredentialsError, PartialCredentialsError, ProfileNotFound):
        raise DataAccessError("No usable AWS credentials found.")
    except ClientError as e:
        raise _client_error(e, key)
    except BotoCoreError as e:  # endpoint unreachable, timeouts, interrupted transfers
        raise DataConnectionError(f"S3 request for {key} failed: {type(e).__name__}")


def _loads(text):
    # NaN and Infinity are not JSON: the browser could not parse the layer, so they are read as missing (null)
    return json.loads(text, parse_constant=lambda _: None)


def _features(data, label):
    """The feature list of a non-empty FeatureCollection whose features and properties are objects."""
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list) or not features or data.get("type") != "FeatureCollection":
        raise DataFormatError(f"{label} is not a non-empty FeatureCollection.")
    if not all(isinstance(f, dict) and isinstance(f.get("properties", {}), dict) for f in features):
        raise DataFormatError(f"{label} has a malformed feature.")
    return features


def _validate_geojson(data, label):
    features = _features(data, label)
    props = features[0].get("properties") or {}
    missing = [p for p in REQUIRED_PROPERTIES if p not in props]
    if missing:
        raise DataFormatError(f"{label} features are missing properties: {', '.join(missing)}")
    return data


def read_geojson(key):
    """Download and validate a daily SWE GeoJSON. The data is returned unmodified."""
    raw = read_object_bytes(key)
    try:
        data = _loads(raw.decode("utf-8"))
    except ValueError as e:  # includes JSONDecodeError and UnicodeDecodeError
        raise DataFormatError(f"{key} is not valid JSON: {type(e).__name__}")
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
        data = _loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DataFormatError(f"Local GeoJSON could not be read: {type(e).__name__}")
    return _validate_geojson(data, Path(path).name)


def list_available_dates(prefix):
    """Dates (YYYY-MM-DD) of SWE_<date>.geojson objects under a prefix; [] if the listing cannot be completed."""
    try:
        pages = get_s3_client().get_paginator("list_objects_v2").paginate(Bucket=BUCKET_NAME, Prefix=f"{prefix}/SWE_")
        objects = [obj for page in pages for obj in page.get("Contents", [])]  # a listing returns at most 1,000 keys
    except (ClientError, BotoCoreError, DataAccessError) as e:
        log.warning("Could not list dates under %s: %s", prefix, type(e).__name__)
        return []
    dates = []
    for obj in objects:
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


# Development-only native NWM Utah product. SWEML_DEV_UTAH_NWM_GEOJSON names ONE absolute local file outside the
# repository whose name contains the prediction date (YYYY-MM-DD). The path comes from the server's environment, never
# from a request, and callers must also pass debug=True. Native identifiers (e.g. NWM31_1740_0926) are strings and are
# never converted to numbers.
DEV_UTAH_NWM_ENV = "SWEML_DEV_UTAH_NWM_GEOJSON"
_NATIVE_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
NATIVE_GEOID_RE = re.compile(r"^NWM31_\d{1,5}_\d{1,5}$")


def dev_utah_nwm_file(debug):
    """Return (path, date) of the configured local Utah NWM file, None if unset/disabled; raise DataFormatError if bad."""
    configured = os.environ.get(DEV_UTAH_NWM_ENV)
    if not configured or not debug:
        return None
    path = Path(configured)
    match = _NATIVE_DATE_RE.search(path.name)
    if not path.is_absolute() or path.suffix != ".geojson" or not match:
        raise DataFormatError(f"{DEV_UTAH_NWM_ENV} must be an absolute path to a *.geojson file named with its date.")
    if path.is_symlink() or not path.is_file():
        raise DataFormatError(f"{DEV_UTAH_NWM_ENV} does not point to a regular file.")
    package_root = Path(__file__).resolve().parent.parent.parent
    if package_root in path.resolve().parents:
        raise DataFormatError(f"{DEV_UTAH_NWM_ENV} must point outside the repository.")
    return path, parse_date(match.group(1))


def utah_nwm_available(debug):
    """
    dev_utah_nwm_file for callers that only ask whether the product exists: a bad setting is logged and treated as
    unavailable, so it cannot break pages for other models.
    """
    try:
        return dev_utah_nwm_file(debug)
    except (DataFormatError, InvalidRequest, OSError) as e:
        log.error("Experimental Utah product unavailable: %s", e)
        return None


def read_local_native_geojson(path):
    """Read a local native NWM GeoJSON. Every feature needs a unique string geoid; values are returned unmodified."""
    try:
        data = _loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DataFormatError(f"Local GeoJSON could not be read: {type(e).__name__}")
    features = _features(data, "Native GeoJSON")
    seen = set()
    for feature in features:
        props = feature.get("properties") or {}
        geoid = props.get("geoid")
        if not isinstance(geoid, str) or not NATIVE_GEOID_RE.match(geoid) or "SWE" not in props:
            raise DataFormatError("Native GeoJSON features need a string NWM31_<row>_<col> geoid and an SWE property.")
        if geoid in seen:
            raise DataFormatError("Native GeoJSON has duplicate geoids.")
        seen.add(geoid)
    return data


def native_plot_response(feature_props, popup_title):
    """(title, data, layout) for the Plot action on a native NWM cell: one prediction date, so no series is built."""
    # the title is rendered as HTML, so only validated browser values are echoed
    native_id = str(feature_props.get("geoid", ""))
    if not NATIVE_GEOID_RE.fullmatch(native_id):
        native_id = "(unrecognised id)"
    try:
        popup_title = parse_date(popup_title)
    except InvalidRequest:
        popup_title = None
    title = (f"Cell {native_id}: for this cell the experimental native NWM product has a single prediction date "
             f"({popup_title or 'unknown'}), so no time series is available. Values are in the map popup.")
    return title, [], {"yaxis": {"title": "SWE"}}
