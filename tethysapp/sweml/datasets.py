"""
Approved Utah native NWM 1-km datasets, listed in a registry file named by SWEML_DATASET_REGISTRY.

Setting the variable switches the app to read-only public mode: only the registry's datasets are served, S3 is never
read, and DEBUG is irrelevant. Unset (the default) leaves the app as before. The registry and every file it names live
outside the repository; nothing here comes from a request. A dataset that fails any check is left out and logged.
Contract: docs/dataset-registry.md. No Django imports.
"""
import hashlib
import json
import logging
import math
import os
from functools import lru_cache
from pathlib import Path

from . import data_access as da

log = logging.getLogger(__name__)

REGISTRY_ENV = "SWEML_DATASET_REGISTRY"
GRID = "NWM-v3.1-CONUS-1km"
# The map and popups assume exactly these fields and units; a package that differs must not be shown.
UNITS = {"SWE": "in", "swe_cm_mean": "cm", "swe_cm_median": "cm", "swe_cm_min": "cm", "swe_cm_max": "cm",
         "swe_cm_spread": "cm"}
REQUIRED = ("dataset_id", "date", "domain", "grid", "resolution_m", "model_version", "members", "units",
            "missing_data", "cell_count", "geojson", "sha256", "source", "validation_status", "publication_approved")


class DatasetError(Exception):
    """A registry or dataset entry that must not be served."""


def public_mode():
    return bool(os.environ.get(REGISTRY_ENV))


def _outside_repository(text):
    path = Path(str(text))
    if not path.is_absolute() or path.is_symlink() or not path.exists():
        raise DatasetError("paths must be absolute, existing and not symbolic links")
    if Path(__file__).resolve().parent.parent.parent in path.resolve().parents:
        raise DatasetError("data must stay outside the repository")
    return path


def _in_data_root(text, data_root):
    """Data must sit in the registry's own folder (the approved data directory), so an entry cannot point elsewhere."""
    path = _outside_repository(text)
    if data_root not in path.resolve().parents:
        raise DatasetError("data must be inside the registry's folder")
    return path


@lru_cache(maxsize=8)
def _check_file(path, mtime_ns, size, sha256, date, cell_count, member_count):
    """Checksum and feature checks, repeated only when the file or the declared values change."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != sha256:
        raise DatasetError("checksum does not match")
    features = da.read_local_native_geojson(path)["features"]
    if len(features) != cell_count:
        raise DatasetError(f"expected {cell_count} cells, found {len(features)}")
    for feature in features:
        props = feature["properties"]
        if props.get("date") != date or props.get("n_members") != member_count:
            raise DatasetError("a cell's date or member count differs from the registry")
        for field in UNITS:
            value = props.get(field)
            if value is not None and not (type(value) in (int, float) and math.isfinite(value) and value >= 0):
                raise DatasetError(f"{field} must be a non-negative number or null")
            if field not in props:
                raise DatasetError(f"a cell has no {field} field")


def _validate(entry, data_root):
    missing = [k for k in REQUIRED if entry.get(k) in (None, "", [])]
    if missing:
        raise DatasetError(f"missing {', '.join(missing)}")
    if entry["validation_status"] != "accepted" or entry["publication_approved"] is not True:
        raise DatasetError("not accepted and approved for publication")
    if entry["grid"] != GRID or entry["resolution_m"] != 1000:
        raise DatasetError("only the native NWM 1-km grid is supported")
    if entry["units"] != UNITS:
        raise DatasetError("units must declare SWE in inches and the five swe_cm statistics in centimetres")
    members = entry["members"]
    if not isinstance(members, list) or len(set(map(str, members))) != len(members):
        raise DatasetError("members must be a list of distinct identities")
    date = da.parse_date(entry["date"])
    path = _in_data_root(entry["geojson"], data_root)
    stat = path.stat()
    _check_file(str(path), stat.st_mtime_ns, stat.st_size, entry["sha256"], date, entry["cell_count"], len(members))
    series = entry.get("timeseries")
    return {"dataset_id": str(entry["dataset_id"]), "date": date, "geojson": path, "members": len(members),
            "timeseries": _in_data_root(series, data_root) if series else None}


def load_datasets():
    """{date: dataset} for every entry that passes; {} when unset or unreadable (never a fallback to other data)."""
    configured = os.environ.get(REGISTRY_ENV)
    if not configured:
        return {}
    try:
        registry = _outside_repository(configured)
        entries = json.loads(registry.read_text(encoding="utf-8"))["datasets"]
        assert isinstance(entries, list)
    except (DatasetError, OSError, ValueError, KeyError, TypeError, AssertionError) as e:
        log.error("Dataset registry cannot be used: %s", e)
        return {}
    found, identifiers = {}, set()
    for number, entry in enumerate(entries):
        try:
            dataset = _validate(entry, registry.resolve().parent)
            if dataset["date"] in found or dataset["dataset_id"] in identifiers:
                raise DatasetError("a second dataset with the same date or dataset_id")
            identifiers.add(dataset["dataset_id"])
            found[dataset["date"]] = dataset
        except (DatasetError, da.DataFormatError, da.InvalidRequest, OSError, ValueError, TypeError, AttributeError) as e:
            log.error("Dataset entry %d is not served: %s", number, e)
    return found


def utah_datasets(debug):
    """{date: dataset} from the registry in public mode, else the single development file (DEBUG only)."""
    if public_mode():
        return load_datasets()
    native = da.utah_nwm_available(debug)
    if not native:
        return {}
    # shortcut: the development file carries no manifest; 12 members is the March 2013 experiment
    return {native[1]: {"dataset_id": "development", "date": native[1], "geojson": native[0], "members": 12,
                        "timeseries": None}}
