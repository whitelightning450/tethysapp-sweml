"""
Tests for the development-only local SWEMLv2.0 GeoJSON override. No AWS access; only synthetic files in tmp_path.

Run with:  python -m pytest tethysapp/sweml/tests/test_local_dev_geojson.py
"""
import json
import subprocess
from pathlib import Path

import pytest

from tethysapp.sweml import data_access as da

REPO = Path(__file__).resolve().parents[3]


def write(path, props=None, kind="FeatureCollection"):
    props = {"SWE": 1.5, "x": -106.789, "y": 39.215, "geoid": "0"} if props is None else props
    path.write_text(json.dumps({"type": kind, "features": [
        {"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": [0, 0]}}]}))
    return path


@pytest.fixture
def good(tmp_path, monkeypatch):
    f = write(tmp_path / "SWE_2026-04-15_fixed.geojson")
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, str(f))
    return f


def test_unset_returns_none(monkeypatch):
    monkeypatch.delenv(da.DEV_LOCAL_V2_ENV, raising=False)
    assert da.dev_local_v2_file(True) is None


def test_ignored_when_not_debug(good):
    assert da.dev_local_v2_file(False) is None


def test_valid_file_returns_path_and_date_from_filename(good):
    assert da.dev_local_v2_file(True) == (good, "2026-04-15")


def test_data_returned_unmodified(good):
    assert da.read_local_geojson(good)["features"][0]["properties"]["SWE"] == 1.5


@pytest.mark.parametrize("name", ["data.geojson", "SWE_2026-13-45.geojson", "SWE_2026-04-15.json"])
def test_bad_filename_rejected(tmp_path, monkeypatch, name):
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, str(write(tmp_path / name)))
    with pytest.raises(da.DataFormatError if name != "SWE_2026-13-45.geojson" else da.InvalidRequest):
        da.dev_local_v2_file(True)


def test_relative_path_rejected(monkeypatch):
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, "SWE_2026-04-15.geojson")
    with pytest.raises(da.DataFormatError):
        da.dev_local_v2_file(True)


def test_missing_file_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, str(tmp_path / "SWE_2026-04-15.geojson"))
    with pytest.raises(da.DataFormatError):
        da.dev_local_v2_file(True)


def test_symlink_rejected(tmp_path, monkeypatch):
    target = write(tmp_path / "real.geojson")
    link = tmp_path / "SWE_2026-04-15.geojson"
    link.symlink_to(target)
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, str(link))
    with pytest.raises(da.DataFormatError):
        da.dev_local_v2_file(True)


def test_file_inside_repository_rejected(monkeypatch):
    inside = REPO / "tethysapp" / "sweml" / "tests" / "SWE_2026-04-15.geojson"
    write(inside)
    try:
        monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, str(inside))
        with pytest.raises(da.DataFormatError):
            da.dev_local_v2_file(True)
    finally:
        inside.unlink()


def test_malformed_json_rejected(tmp_path):
    f = tmp_path / "SWE_2026-04-15.geojson"
    f.write_text("{not json")
    with pytest.raises(da.DataFormatError):
        da.read_local_geojson(f)


def test_wrong_structure_and_missing_properties_rejected(tmp_path):
    with pytest.raises(da.DataFormatError):
        da.read_local_geojson(write(tmp_path / "a.geojson", kind="Feature"))
    with pytest.raises(da.DataFormatError):
        da.read_local_geojson(write(tmp_path / "b.geojson", props={"SWE": 1}))


def test_error_message_does_not_leak_path(tmp_path):
    f = tmp_path / "SWE_secretdir.geojson"
    f.write_text("{not json")
    with pytest.raises(da.DataFormatError) as e:
        da.read_local_geojson(f)
    assert str(tmp_path) not in str(e.value)


def test_geojson_files_are_gitignored():
    result = subprocess.run(["git", "check-ignore", "-q", "tethysapp/sweml/SWE_2026-04-15_fixed.geojson"],
                            cwd=REPO)
    assert result.returncode == 0


def test_no_geojson_tracked():
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout.split()
    assert [t for t in tracked if t.lower().endswith(".geojson")] == []
