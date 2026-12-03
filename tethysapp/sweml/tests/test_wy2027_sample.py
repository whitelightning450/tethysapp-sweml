"""
Offline check of ONE real WY2027 map file against what the app reads today. Skipped until a verified file exists:
  SWEML_WY2027_SAMPLE=/absolute/path/SWE_<date>.geojson python -m pytest tethysapp/sweml/tests/test_wy2027_sample.py
It checks the current app's needs only; it does not define the CHPC contract or validate the science.
"""
import math
import os
from pathlib import Path

import pytest

from tethysapp.sweml import data_access as da

SAMPLE = os.environ.get("SWEML_WY2027_SAMPLE")


@pytest.mark.skipif(not SAMPLE, reason="no verified WY2027 sample file provided (SWEML_WY2027_SAMPLE)")
def test_current_app_can_read_the_wy2027_sample():
    path = Path(SAMPLE)
    date = path.name[len("SWE_"):-len(".geojson")]
    key, _ = da.geojson_location(da.MODEL_V2, date)
    assert key.endswith("/" + path.name), "the app expects the name SWE_<YYYY-MM-DD>.geojson"
    assert da.water_year_start(date) == 2026, "not a WY2027 date"
    features = da.read_local_geojson(path)["features"]
    ids = [f["properties"].get("geoid") for f in features]
    assert None not in ids and len(set(ids)) == len(ids), "every feature needs a unique geoid"
    for feature in features:
        properties = feature["properties"]
        da.point_coordinates(properties)
        swe = properties["SWE"]
        assert swe is None or (isinstance(swe, (int, float)) and math.isfinite(swe) and swe >= 0), swe
