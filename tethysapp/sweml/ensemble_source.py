"""
Development-only source of per-cell SWEMLv2 ensemble member data for the Plot view.

Two files outside the repository are named by server environment variables (never by a request):
  SWEML_DEV_V2_MAPPING_CSV  geoid -> cell_id mapping (columns geoid, cell_id)
  SWEML_DEV_V2_MEMBERS_CSV  long member rows (cell_id, date, hoo_year, swe_cm, units, run_id, pipeline_ver)
Nothing is read unless both are set and the caller passes debug=True. The selected cell is found through the mapping
by geoid; coordinates are never used as a key. No Django imports.
"""
import os
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

from . import ensemble as en

MAPPING_ENV = "SWEML_DEV_V2_MAPPING_CSV"
MEMBERS_ENV = "SWEML_DEV_V2_MEMBERS_CSV"
EXPECTED_MEMBERS = 12
START, END = "2025-10-01", "2026-07-01"  # display window, inclusive
PLOT_UNITS = "cm"  # stored units; shown without conversion (use en.convert_swe(..., "inches") to change)

PROVENANCE_NOTE = ("Operational ensemble time series from earlier pipeline runs; the April 15 map uses corrected VIIRS "
                   "masking, so values can differ. No ground-truth accuracy evaluation has been done.")

# The three cells CHPC validated for development. Offered in the map only when the mapping CSV agrees (see below).
SAMPLE_CELLS = (
    {"label": "Sierra Nevada", "geoid": "121414", "cell_id": "750M_38.135505_-119.499367",
     "lat": 38.135505, "lon": -119.499367},
    {"label": "Colorado Rockies", "geoid": "141041", "cell_id": "750M_39.041506_-106.962899",
     "lat": 39.041506, "lon": -106.962899},
    {"label": "Oregon", "geoid": "7758", "cell_id": "750M_42.55177_-120.772704",
     "lat": 42.55177, "lon": -120.772704},
)

_GEOID_RE = re.compile(r"^\d{1,7}$")
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class SourceError(Exception):
    """Configured data is unusable (bad path, schema or content)."""


class NoSampleData(Exception):
    """The selected cell has no verified sample data."""


def _checked(env):
    path = Path(os.environ[env])
    if not path.is_absolute() or path.suffix.lower() != ".csv":
        raise SourceError(f"{env} must be an absolute path to a .csv file.")
    if path.is_symlink() or not path.is_file():
        raise SourceError(f"{env} does not point to a regular file.")
    if _REPO_ROOT in path.resolve().parents:
        raise SourceError(f"{env} must point outside the repository.")
    return path


def configured_sources(debug):
    """(mapping_path, members_path), or None when disabled/unset. Raises SourceError for invalid settings."""
    if not debug or not (os.environ.get(MAPPING_ENV) and os.environ.get(MEMBERS_ENV)):
        return None
    return _checked(MAPPING_ENV), _checked(MEMBERS_ENV)


@lru_cache(maxsize=4)
def _read(path, mtime_ns, columns):
    try:
        return pd.read_csv(path, dtype=str, usecols=lambda c: c in columns)
    except (OSError, ValueError, pd.errors.ParserError) as e:
        raise SourceError(f"{Path(path).name} could not be read: {type(e).__name__}")


def _table(path, columns):
    return _read(str(path), path.stat().st_mtime_ns, tuple(columns))


def lookup_cell_id(mapping_path, geoid):
    if not isinstance(geoid, str) or not _GEOID_RE.match(geoid):
        raise NoSampleData("Invalid geoid.")
    table = _table(mapping_path, ("geoid", "cell_id"))
    if not {"geoid", "cell_id"} <= set(table.columns):
        raise SourceError("Mapping file needs columns geoid and cell_id.")
    hits = table.loc[table["geoid"] == geoid, "cell_id"]
    if len(hits) != 1:
        raise NoSampleData(f"geoid {geoid} has {len(hits)} mapping rows.")
    return hits.iloc[0]


def plot_for_geoid(sources, geoid):
    """(title, data, layout) for the cell, via mapping -> members -> adapter -> builder. Raises NoSampleData/SourceError."""
    mapping_path, members_path = sources
    cell_id = lookup_cell_id(mapping_path, geoid)
    rows = _table(members_path, en.MEMBER_COLUMNS)
    if not set(en.MEMBER_COLUMNS) <= set(rows.columns):
        raise SourceError("Member file is missing required columns.")
    rows = rows.loc[rows["cell_id"] == cell_id].copy()
    if rows.empty:
        raise NoSampleData(f"No member rows for the selected cell.")
    try:
        rows["hoo_year"] = pd.to_numeric(rows["hoo_year"], errors="raise").astype(int)
    except (ValueError, TypeError):
        raise SourceError("Member file has a non-numeric hoo_year.")
    rows["swe_cm"] = pd.to_numeric(rows["swe_cm"], errors="coerce")  # unparseable stays missing, never zero
    try:
        wide, meta = en.members_long_to_wide(rows, expected_members=EXPECTED_MEMBERS, cell_id=cell_id)
        data, layout, summary = en.build_ensemble_traces(
            en.convert_swe(wide, PLOT_UNITS), START, END, units=PLOT_UNITS, expected_members=EXPECTED_MEMBERS)
    except en.EnsembleDataError as e:
        raise SourceError(str(e))
    runs = "; ".join(f"{r['run_id']} ({r['first_date']} to {r['last_date']})" for r in meta["runs"])
    layout["annotations"][0]["text"] += f" Pipeline runs: {runs}."
    en.stack_notes(layout, [PROVENANCE_NOTE])
    title = (f"SWEMLv2 ensemble, {meta['members_present']} of {EXPECTED_MEMBERS} models "
             f"(cell {cell_id}; {summary['days_with_all_models']} of {summary['n_days']} days complete)")
    return title, data, layout


def verified_sample_cells(debug):
    """
    Sample cells for the development navigation panel: [] unless the dev sources are configured and debug is on, and
    only those whose geoid the mapping CSV resolves to the expected cell_id (selection is by geoid, never by x/y).
    """
    try:
        sources = configured_sources(debug)
        if not sources:
            return []
        verified = []
        for cell in SAMPLE_CELLS:
            try:
                if lookup_cell_id(sources[0], cell["geoid"]) == cell["cell_id"]:
                    verified.append(dict(cell))
            except NoSampleData:
                continue
        return verified
    except SourceError:
        return []
