"""
Unit tests for sweml.data_access using mocked S3 (moto). No real AWS credentials are used.

Run with:  python -m pytest tethysapp/sweml/tests/test_data_access.py
"""
import json

import boto3
import pytest
from moto import mock_aws

from tethysapp.sweml import data_access as da


@pytest.fixture(autouse=True)
def fake_aws(monkeypatch, tmp_path):
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    da.get_s3_client.cache_clear()
    yield
    da.get_s3_client.cache_clear()


def geojson(props=None):
    props = {"SWE": 1.5, "x": -106.789, "y": 39.215, "geoid": "0"} if props is None else props
    return json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": props,
         "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}}]})


def put(key, body):
    s3 = boto3.client("s3")
    s3.create_bucket(Bucket=da.BUCKET_NAME)
    s3.put_object(Bucket=da.BUCKET_NAME, Key=key, Body=body)


def test_v1_location():
    assert da.geojson_location("SWEMLv1.0", "2024-01-15") == (
        "Neural_Network/Hold_Out_Year/Daily/GeoJSON/SWE_2024-01-15.geojson", "SWE")


def test_v2_location_is_not_v1_or_regional():
    key, layer = da.geojson_location("SWEMLv2.0", "2026-01-15")
    assert key == "SWEMLv2.0/DailyPredictions/GeoJSON/SWE_2026-01-15.geojson"
    assert layer == da.V2_LAYER_NAME
    assert "Regional" not in key and "Neural_Network" not in key


def test_v2_ignores_region():
    assert da.geojson_location("SWEMLv2.0", "2026-01-15", "UCRB") == da.geojson_location("SWEMLv2.0", "2026-01-15")


@pytest.mark.parametrize("date,year", [("2025-03-01", 2024), ("2025-10-01", 2025)])
def test_regional_water_year(date, year):
    key, layer = da.geojson_location("SWEML_regionalv1.0", date, "UCRB")
    assert key == f"SWEMLv1Regional/UCRB/{year}/Data/GeoJSON/SWE_{date}.geojson"
    assert layer == "SWE_UCRB"


@pytest.mark.parametrize("model,date,region", [
    ("SWEMLv3.0", "2026-01-15", None),
    (None, "2026-01-15", None),
    ("", "2026-01-15", None),
    ("SWEML_regionalv1.0", "2026-01-15", None),
    ("SWEML_regionalv1.0", "2026-01-15", "../etc"),
    ("SWEMLv2.0", "2026-1-5", None),
    ("SWEMLv2.0", "2026-13-40", None),
    ("SWEMLv2.0", "../../x", None),
])
def test_invalid_requests_rejected(model, date, region):
    with pytest.raises(da.InvalidRequest):
        da.geojson_location(model, date, region)


@mock_aws
def test_read_geojson_ok():
    put("SWEMLv2.0/DailyPredictions/GeoJSON/SWE_2026-01-15.geojson", geojson())
    data = da.read_geojson("SWEMLv2.0/DailyPredictions/GeoJSON/SWE_2026-01-15.geojson")
    assert data["features"][0]["properties"]["SWE"] == 1.5


@mock_aws
def test_missing_object_is_unavailable_not_access_error():
    put("other.geojson", geojson())
    with pytest.raises(da.DataUnavailable):
        da.read_geojson("SWEMLv2.0/DailyPredictions/GeoJSON/SWE_2026-01-16.geojson")


@mock_aws
def test_missing_bucket_is_access_error():
    with pytest.raises(da.DataAccessError):
        da.read_geojson("x.geojson")


@mock_aws
def test_missing_properties_rejected():
    put("bad.geojson", geojson({"foo": 1}))
    with pytest.raises(da.DataFormatError):
        da.read_geojson("bad.geojson")


@mock_aws
def test_empty_feature_collection_rejected():
    put("empty.geojson", json.dumps({"type": "FeatureCollection", "features": []}))
    with pytest.raises(da.DataFormatError):
        da.read_geojson("empty.geojson")


@mock_aws
def test_list_available_dates():
    for d in ("2026-01-15", "2025-10-15"):
        put(f"{da.V2_GEOJSON_PREFIX}/SWE_{d}.geojson", geojson())
    assert da.list_available_dates(da.V2_GEOJSON_PREFIX) == ["2025-10-15", "2026-01-15"]


def test_missing_credentials_is_access_error(monkeypatch, tmp_path):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setattr(da, "Path", lambda *_: tmp_path / "nofile.py")  # no legacy CSV next to the module
    with pytest.raises(da.DataAccessError):
        da.read_geojson("x.geojson")


@pytest.fixture
def clear_latest_cache():
    da._latest_cache.clear()
    yield
    da._latest_cache.clear()


@mock_aws
def test_latest_available_date(clear_latest_cache):
    for d in ("2025-10-15", "2026-07-11", "2026-01-15"):
        put(f"{da.V2_GEOJSON_PREFIX}/SWE_{d}.geojson", geojson())
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX) == "2026-07-11"


@mock_aws
def test_latest_available_date_is_cached_then_refreshed(clear_latest_cache):
    put(f"{da.V2_GEOJSON_PREFIX}/SWE_2026-01-15.geojson", geojson())
    clock = [0.0]
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX, now=lambda: clock[0]) == "2026-01-15"
    put(f"{da.V2_GEOJSON_PREFIX}/SWE_2026-02-15.geojson", geojson())
    clock[0] = da.LATEST_DATE_TTL_SECONDS - 1
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX, now=lambda: clock[0]) == "2026-01-15"  # cached
    clock[0] = da.LATEST_DATE_TTL_SECONDS + 1
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX, now=lambda: clock[0]) == "2026-02-15"  # refreshed


@mock_aws
def test_latest_available_date_none_when_empty_and_not_cached(clear_latest_cache):
    boto3.client("s3").create_bucket(Bucket=da.BUCKET_NAME)
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX) is None
    assert da.V2_GEOJSON_PREFIX not in da._latest_cache


def test_latest_available_date_none_without_credentials(clear_latest_cache, monkeypatch, tmp_path):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setattr(da, "Path", lambda *_: tmp_path / "nofile.py")
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX) is None


def test_point_series_missing_object_and_access_failure_give_different_safe_messages():
    # missing object: the bucket exists, the key does not
    with mock_aws():
        boto3.client("s3").create_bucket(Bucket=da.BUCKET_NAME)
        with pytest.raises(da.DataUnavailable) as missing:
            da.read_object_bytes("Neural_Network/Hold_Out_Year/Daily/csv/swe_1000m_33.360_-107.830.csv")
    missing_title = da.point_failure_title(missing.value, 33.36, -107.83)
    assert missing_title == "No Data Found for SWE at Lat: 33.360 Lon: -107.830"

    # access failure: the bucket cannot be read at all
    da.get_s3_client.cache_clear()
    with mock_aws():
        with pytest.raises(da.DataAccessError) as denied:
            da.read_object_bytes("anything.csv")
    denied_title = da.point_failure_title(denied.value, 33.36, -107.83)
    assert denied_title == da.ACCESS_ERROR_MESSAGE
    assert denied_title != missing_title

    # nothing internal reaches the browser
    for title in (missing_title, denied_title):
        assert da.BUCKET_NAME not in title and "swe_1000m" not in title and "NoSuchBucket" not in title
        assert "testing" not in title  # the fake access key used by the fixture


def test_point_failure_title_is_access_message_for_any_access_error():
    assert da.point_failure_title(da.DataAccessError("x"), 1.0, 2.0) == da.ACCESS_ERROR_MESSAGE
    assert da.point_failure_title(da.DataUnavailable("x"), 1.0, 2.0).startswith("No Data Found")


@mock_aws
def test_reads_as_the_reader_role_when_one_is_set(monkeypatch):
    monkeypatch.setenv("SWEML_S3_READER_ROLE_ARN", "arn:aws:iam::123456789012:role/ciroh-portal-s3-reader")
    put("some/key.json", b"{}")

    arn = da.get_credentialed_session().client("sts").get_caller_identity()["Arn"]

    assert arn.endswith(":assumed-role/ciroh-portal-s3-reader/sweml-national-snow-model")
    assert da.read_object_bytes("some/key.json") == b"{}"


@mock_aws
def test_app_keys_win_over_the_reader_role(monkeypatch):
    monkeypatch.setenv("SWEML_AWS_ACCESS_KEY_ID", "app-key")
    monkeypatch.setenv("SWEML_AWS_SECRET_ACCESS_KEY", "app-secret")
    monkeypatch.setenv("SWEML_S3_READER_ROLE_ARN", "arn:aws:iam::123456789012:role/ciroh-portal-s3-reader")

    creds = da.get_credentialed_session().get_credentials()

    assert (creds.access_key, creds.secret_key) == ("app-key", "app-secret")
