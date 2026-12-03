"""Native NWM Utah product (development-only). All data here is SYNTHETIC and exists only to test the software."""
import json

import pytest

from .. import data_access as da


def _feature(geoid, swe, **extra):
    props = {"geoid": geoid, "SWE": swe}
    props.update(extra)
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "Polygon", "coordinates": [[[-111.0, 40.0], [-110.99, 40.0], [-110.99, 40.01], [-111.0, 40.0]]]}}


def _write(tmp_path, features, name="SYNTHETIC_SWE_2013-03-05.geojson"):
    path = tmp_path / name
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return path


def test_native_ids_stay_strings_and_zero_is_kept(tmp_path):
    path = _write(tmp_path, [_feature("NWM31_1740_0926", 0.0), _feature("NWM31_1740_0927", None)])
    data = da.read_local_native_geojson(path)
    props = [f["properties"] for f in data["features"]]
    assert [p["geoid"] for p in props] == ["NWM31_1740_0926", "NWM31_1740_0927"]
    assert props[0]["SWE"] == 0.0 and props[1]["SWE"] is None  # zero stays zero, missing stays missing


@pytest.mark.parametrize("bad", ["121414", "NWM31_x_1", "nwm31_1_2", "", None, 5])
def test_native_loader_refuses_legacy_or_malformed_ids(tmp_path, bad):
    with pytest.raises(da.DataFormatError):
        da.read_local_native_geojson(_write(tmp_path, [_feature(bad, 1.0)]))


def test_native_loader_refuses_duplicates_and_missing_swe(tmp_path):
    with pytest.raises(da.DataFormatError):
        da.read_local_native_geojson(_write(tmp_path, [_feature("NWM31_1_2", 1.0), _feature("NWM31_1_2", 2.0)]))
    bad = _feature("NWM31_1_2", 1.0); del bad["properties"]["SWE"]
    with pytest.raises(da.DataFormatError):
        da.read_local_native_geojson(_write(tmp_path, [bad]))


def test_dev_file_gating(tmp_path, monkeypatch):
    path = _write(tmp_path, [_feature("NWM31_1_2", 1.0)])
    monkeypatch.delenv(da.DEV_UTAH_NWM_ENV, raising=False)
    assert da.dev_utah_nwm_file(True) is None
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, str(path))
    assert da.dev_utah_nwm_file(False) is None                       # not in DEBUG
    assert da.dev_utah_nwm_file(True) == (path, "2013-03-05")        # date comes from the file name
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, "relative/SWE_2013-03-05.geojson")
    with pytest.raises(da.DataFormatError):
        da.dev_utah_nwm_file(True)
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, str(tmp_path / "SWE_nodate.geojson"))
    with pytest.raises(da.DataFormatError):
        da.dev_utah_nwm_file(True)


def test_native_model_never_uses_the_s3_path():
    with pytest.raises(da.InvalidRequest):
        da.geojson_location(da.MODEL_UTAH_NWM, "2013-03-05")


def test_native_plot_response_has_no_series():
    title, data, layout = da.native_plot_response({"geoid": "NWM31_1740_0926", "SWE": 3.2}, "2013-03-05")
    assert data == [] and "NWM31_1740_0926" in title and "single prediction date" in title and "2013-03-05" in title


def test_controller_routes_native_layer_before_any_legacy_path():
    """Code inspection as a test: the native branch precedes the V2 and V1 (S3 CSV) branches in the plot hook."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "controllers.py").read_text()
    assert src.index("da.UTAH_NWM_LAYER_NAME:") < src.index("if layer_name == da.V2_LAYER_NAME") < src.index("read_object_bytes")


def test_legacy_geoid_pattern_still_numeric_only():
    from .. import ensemble_source as es
    assert es._GEOID_RE.match("121414") and not es._GEOID_RE.match("NWM31_1740_0926")
