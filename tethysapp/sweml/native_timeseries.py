"""
Development-only sampled-date ensemble series for a few native NWM 1-km Utah cells.

SWEML_DEV_UTAH_NWM_TIMESERIES names ONE absolute directory outside the repository (never taken from a request) holding
the CHPC package members_utah_timeseries_v1.parquet, eligibility_status_v1.csv and timeseries_manifest_v1.json. Nothing
is read unless it is set and the caller passes debug=True. The package is checked at load time: the data files must match
the SHA-256 values in the manifest, and the member rows must agree with the manifest's eligible (cell, date) pairs.

The series are SAMPLED dates about a week apart, not daily. A sampled date that was not predicted (excluded: no genuine
VIIRS observation) stays blank; nothing is filled, interpolated or set to zero. Native string ids (NWM31_<row>_<col>) are
matched exactly and are never converted to numbers. No Django imports.
"""
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

from . import data_access as da
from . import ensemble as en
from .ensemble_source import NoSampleData, SourceError

TIMESERIES_ENV = "SWEML_DEV_UTAH_NWM_TIMESERIES"
EXPECTED_MEMBERS = 12
UNITS = "cm"  # the member column is swe_cm; the package manifest documents all SWE in centimetres
MEMBERS_FILE = "members_utah_timeseries_v1.parquet"
SUMMARY_FILE = "summary_utah_timeseries_v1.parquet"
ELIGIBILITY_FILE = "eligibility_status_v1.csv"
MANIFEST_FILE = "timeseries_manifest_v1.json"
NATIVE_ID_RE = re.compile(r"^NWM31_\d{1,5}_\d{1,5}$")
MEMBER_COLUMNS = ("cell_id", "date", "hoo_year", "swe_cm", "swe_raw_cm")
# Display names for the navigation buttons only (presentation; every id, coordinate and count comes from the package).
LOCATION_LABELS = {"NWM31_2088_1111": "Wasatch Mountains", "NWM31_2096_1180": "Uinta Mountains",
                   "NWM31_1876_1007": "Tushar Mountains", "NWM31_1945_1144": "Lower-elevation sample"}
LABEL_ORDER = list(LOCATION_LABELS)

NATIVE_NOTE = ("Sampled dates only (about one week apart), not a daily series. A date with no prediction had no genuine "
               "VIIRS observation and is left blank, not zero. Historical estimates, not current snowpack; model spread "
               "is not a calibrated confidence interval.")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _directory(debug, dataset=None):
    if dataset is not None:  # public mode: only the approved dataset's own package, whatever DEBUG is
        if not dataset.get("timeseries"):
            return None
        path = Path(dataset["timeseries"])
    else:
        configured = os.environ.get(TIMESERIES_ENV)
        if not configured or not debug:
            return None
        path = Path(configured)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        raise SourceError(f"{TIMESERIES_ENV} must be an absolute path to a regular directory.")
    package_root = Path(__file__).resolve().parent.parent.parent
    if package_root in path.resolve().parents:
        raise SourceError(f"{TIMESERIES_ENV} must point outside the repository.")
    return path


@lru_cache(maxsize=2)
def _load(directory, signature):
    """Validated package: {'members': DataFrame, 'schedule': [dates], 'cells': [ids], 'excluded': {(cell, date)}}."""
    d = Path(directory)
    for name in (MEMBERS_FILE, SUMMARY_FILE, ELIGIBILITY_FILE, MANIFEST_FILE):
        if not (d / name).is_file() or (d / name).is_symlink():
            raise SourceError(f"{name} is missing from the time-series package.")
    try:
        manifest = json.loads((d / MANIFEST_FILE).read_text(encoding="utf-8"))
        members = pd.read_parquet(d / MEMBERS_FILE)
        summary = pd.read_parquet(d / SUMMARY_FILE)
        eligibility = pd.read_csv(d / ELIGIBILITY_FILE, dtype=str)
    except (OSError, ValueError) as e:
        raise SourceError(f"The time-series package could not be read: {type(e).__name__}")
    # integrity: the data files must be exactly the ones the manifest describes
    for name in (MEMBERS_FILE, SUMMARY_FILE, ELIGIBILITY_FILE):
        if _sha256(d / name) != manifest.get("checksums", {}).get(name):
            raise SourceError(f"{name} does not match the checksum in the manifest.")
    cells, schedule = manifest.get("target_cells"), manifest.get("prediction_dates")
    if not cells or not schedule or any(not NATIVE_ID_RE.match(str(c)) for c in cells):
        raise SourceError("The manifest needs native target_cells and prediction_dates.")
    missing = [c for c in MEMBER_COLUMNS if c not in members.columns]
    if missing:
        raise SourceError(f"Member table is missing columns: {', '.join(missing)}")
    if sorted(manifest.get("hoo_years", [])) != sorted(int(y) for y in members["hoo_year"].unique()):
        raise SourceError("Member years do not match the manifest.")
    if set(members["cell_id"]) - set(cells) or set(members["date"].astype(str)) - set(schedule):
        raise SourceError("Member rows fall outside the manifest's cells or sampling dates.")
    if members.duplicated(subset=["cell_id", "date", "hoo_year"]).any():
        raise SourceError("Duplicate (cell, date, member) rows.")
    per_pair = members.groupby(["cell_id", "date"]).size()
    if (per_pair != EXPECTED_MEMBERS).any():
        raise SourceError(f"Every available (cell, date) must have exactly {EXPECTED_MEMBERS} members.")
    values = pd.to_numeric(members["swe_cm"], errors="coerce")
    if values.isna().any() or (values < 0).any():
        raise SourceError("swe_cm must be finite and non-negative.")
    eligible = {(p["cell_id"], str(p["date"])) for p in manifest.get("eligible_pairs", [])}
    if eligible != {(c, str(x)) for c, x in per_pair.index}:
        raise SourceError("Member rows do not match the manifest's eligible pairs.")
    declared = {(r.cell_id, r.date) for r in eligibility.itertuples() if r.prediction_status == "predicted"}
    if declared != eligible:
        raise SourceError("The eligibility file does not match the manifest's eligible pairs.")
    # cell centroids for navigation: from the summary, one finite pair per cell, and every plotted cell must have one
    if not {"cell_id", "cen_lat", "cen_lon"} <= set(summary.columns):
        raise SourceError("The summary is missing cell_id, cen_lat or cen_lon.")
    coords = {}
    for cell, group in summary.groupby("cell_id"):
        pairs = group[["cen_lat", "cen_lon"]].drop_duplicates()
        if len(pairs) != 1 or not pairs.notna().all(axis=None):
            raise SourceError("Each cell must have exactly one finite centroid in the summary.")
        coords[str(cell)] = (float(pairs.iloc[0]["cen_lat"]), float(pairs.iloc[0]["cen_lon"]))
    if set(per_pair.index.get_level_values(0)) - set(coords):
        raise SourceError("A plotted cell has no centroid in the summary.")
    return {"members": members.assign(date=members["date"].astype(str)), "schedule": [str(x) for x in schedule],
            "cells": [str(c) for c in cells], "coords": coords}


def _package(debug, dataset=None):
    directory = _directory(debug, dataset)
    if directory is None:
        return None
    signature = tuple((n, (directory / n).stat().st_mtime_ns) for n in (MEMBERS_FILE, SUMMARY_FILE, ELIGIBILITY_FILE, MANIFEST_FILE)
                      if (directory / n).exists())
    package = _load(str(directory), signature)
    # a series belongs to the map only if the map's date is one the package sampled; other products get no plots
    if dataset is not None:
        date = dataset["date"]
    else:
        native = da.utah_nwm_available(debug)
        date = native[1] if native else None
    return None if date and date not in package["schedule"] else package


def supported_cells(debug, dataset=None):
    """Native ids that have a validated sampled series: [] when disabled or the package cannot be used."""
    try:
        package = _package(debug, dataset)
    except SourceError:
        return []
    return sorted(set(package["members"]["cell_id"])) if package else []


def navigation_cells(debug, dataset=None):
    """
    [{id, label, lat, lon, available, sampled}] for the supported cells, in display order: coordinates from the summary,
    `available` = sampled dates with a prediction, `sampled` = planned dates. [] when disabled or the package is unusable.
    """
    try:
        package = _package(debug, dataset)
    except SourceError:
        return []
    if not package:
        return []
    members = package["members"]
    available = members.groupby("cell_id")["date"].nunique()
    cells = sorted(available.index, key=lambda c: (LABEL_ORDER.index(c) if c in LABEL_ORDER else len(LABEL_ORDER), c))
    return [{"id": c, "label": LOCATION_LABELS.get(c, f"Native cell {c}"), "lat": package["coords"][c][0],
             "lon": package["coords"][c][1], "available": int(available[c]), "sampled": len(package["schedule"])}
            for c in cells]


def plot_for_cell(debug, native_id, dataset=None):
    """(title, data, layout) for one supported native cell. Raises NoSampleData (unsupported) or SourceError."""
    if not isinstance(native_id, str) or not NATIVE_ID_RE.match(native_id):
        raise NoSampleData("Not a native NWM cell id.")
    package = _package(debug, dataset)
    if package is None:
        raise NoSampleData("Native time series are not configured.")
    rows = package["members"].loc[package["members"]["cell_id"] == native_id]
    if rows.empty:
        raise NoSampleData("No sampled-date predictions for this cell.")
    wide = rows.pivot(index="date", columns="hoo_year", values="swe_cm")
    wide.columns = [f"HOO {y}" for y in wide.columns]
    schedule = package["schedule"]
    try:
        data, layout, summary = en.build_ensemble_traces(
            wide, schedule[0], schedule[-1], units=UNITS, expected_members=EXPECTED_MEMBERS, schedule=schedule)
    except en.EnsembleDataError as e:
        raise SourceError(str(e))
    clipped = int((rows["swe_raw_cm"] < 0).sum())
    notes = [NATIVE_NOTE,
             "SWE is the package's non-negative swe_cm (the raw model output is kept separately as swe_raw_cm)"
             + (f"; {clipped} of {len(rows)} member values for this cell were negative before being set to 0." if clipped
                else ".")]
    en.stack_notes(layout, notes)
    available = summary["days_with_all_models"]
    title = (f"Utah NWM 1-km, cell {native_id}: {available} of {summary['n_days']} sampled dates available, "
             f"{EXPECTED_MEMBERS} models per available date")
    return title, data, layout
