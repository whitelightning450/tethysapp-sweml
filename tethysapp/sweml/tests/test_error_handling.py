"""
Failure paths: bad input, bad data, unreachable S3 and long date listings. Mocked S3 and SYNTHETIC values only.
"""
import boto3
import pandas as pd
import pytest
from botocore.exceptions import EndpointConnectionError, ProfileNotFound, ReadTimeoutError
from moto import mock_aws

from tethysapp.sweml import data_access as da
from tethysapp.sweml import ensemble as en


@pytest.fixture(autouse=True)
def fake_aws(monkeypatch, tmp_path):
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    clear_client = da.get_s3_client.cache_clear  # kept: a test may replace get_s3_client
    clear_client()
    da._latest_cache.clear()
    yield
    clear_client()
    da._latest_cache.clear()


class FailingClient:
    def __init__(self, error):
        self.error = error

    def get_object(self, **_):
        raise self.error

    def get_paginator(self, _):
        raise self.error


@pytest.mark.parametrize("error", [EndpointConnectionError(endpoint_url="https://secret.invalid"),
                                   ReadTimeoutError(endpoint_url="https://secret.invalid")])
def test_network_failures_become_safe_connection_errors(monkeypatch, caplog, error):
    monkeypatch.setattr(da, "get_s3_client", lambda: FailingClient(error))
    with pytest.raises(da.DataConnectionError) as caught:
        da.read_object_bytes("some/key")
    title = da.point_failure_title(caught.value, 1.0, 2.0)
    assert title == da.CONNECTION_ERROR_MESSAGE and "secret" not in str(caught.value) + title
    assert da.list_available_dates("p") == [] and da.latest_available_date("p") is None
    assert type(error).__name__ in caplog.text and "secret" not in caplog.text


def test_bad_profile_is_an_access_error(monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "no-such-profile")
    with pytest.raises(da.DataAccessError) as caught:
        da.read_object_bytes("k")
    assert caught.value.user_message == da.ACCESS_ERROR_MESSAGE


@pytest.mark.parametrize("body", [b"{broken", b"\xff\xfe", b"[1]", b"null", b'{"type":"FeatureCollection","features":5}',
                                  b'{"type":"FeatureCollection","features":[1]}',
                                  b'{"type":"FeatureCollection","features":[{"properties":{"SWE":1,"x":1,"y":1}},{"properties":null}]}'])
def test_invalid_geojson_is_a_format_error(body, tmp_path):
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=da.BUCKET_NAME)
        s3.put_object(Bucket=da.BUCKET_NAME, Key="k", Body=body)
        with pytest.raises(da.DataFormatError):
            da.read_geojson("k")
    path = tmp_path / "x.geojson"
    path.write_bytes(body)
    for reader in (da.read_local_geojson, da.read_local_native_geojson):
        with pytest.raises(da.DataFormatError):
            reader(path)


@mock_aws
def test_date_listing_reads_every_page():
    s3 = boto3.client("s3")
    s3.create_bucket(Bucket=da.BUCKET_NAME)
    days = [d.strftime("%Y-%m-%d") for d in pd.date_range("2024-01-01", periods=1001)]
    for day in days:
        s3.put_object(Bucket=da.BUCKET_NAME, Key=f"{da.V2_GEOJSON_PREFIX}/SWE_{day}.geojson", Body=b"")
    assert da.list_available_dates(da.V2_GEOJSON_PREFIX) == days
    assert da.latest_available_date(da.V2_GEOJSON_PREFIX) == days[-1]


def test_point_csv_key_allows_only_known_layers():
    assert da.point_csv_key("SWE", 2023, 39.215, -106.789) == f"{da.V1_CSV_PREFIX}/swe_1000m_39.215_-106.789.csv"
    assert da.point_csv_key("SWE_UCRB", 2023, 39.215, -106.789) == \
        "SWEMLv1Regional/UCRB/2023/Data/csv/swe_1000m_39.215_-106.789.csv"
    for bad in ("SWE_UCRB/../../x", "SWE_Other", "xSWE", "SWE_", "", None, da.V2_LAYER_NAME):
        with pytest.raises(da.InvalidRequest):
            da.point_csv_key(bad, 2023, 1.0, 2.0)


@pytest.mark.parametrize("props", [{}, {"x": "1", "y": 2.0}, {"x": 1.0, "y": None}, {"x": True, "y": 1.0},
                                   {"x": float("nan"), "y": 1.0}, {"x": 1.0, "y": float("inf")}, {"x": 181, "y": 0},
                                   {"x": 0, "y": -91}])
def test_bad_coordinates_are_rejected(props):
    with pytest.raises(da.InvalidRequest):
        da.point_coordinates(props)


def test_good_coordinates_and_water_year():
    assert da.point_coordinates({"x": -106.789, "y": 39}) == (39, -106.789)
    assert da.water_year_start("2026-09-30") == 2025 and da.water_year_start("2026-10-01") == 2026


@pytest.mark.parametrize("date", [None, 5, "", "0001-01-01", "9999-01-01", "../../x", "2026-1-1", "2026-01-01\n",
                                  "\u0662\u0660\u0662\u0666-01-01"])
def test_bad_plot_dates_are_rejected(date):
    with pytest.raises(da.InvalidRequest):
        da.water_year_start(date)


def test_point_csv_missing_values_stay_missing():
    frame = da.parse_point_csv(b"date,SWE\n2024-01-01,0\n2024-01-02,\n2024-01-03,inf\n2024-01-04,text\n2024-01-05,2.5\n,1\n")
    values = frame.iloc[:, 1]
    assert len(frame) == 5 and values.isna().tolist() == [False, True, True, True, False]
    assert values.iloc[0] == 0 and values.iloc[4] == 2.5


@pytest.mark.parametrize("raw", [b"", b"a,b\n1,2\n", b"date\n2024-01-01\n", b"date,SWE\nnot-a-date,1\n"])
def test_bad_point_csv_is_a_format_error(raw):
    with pytest.raises(da.DataFormatError):
        da.parse_point_csv(raw)


@pytest.mark.parametrize("geoid", ["<img src=x onerror=1>", "NWM31_1_2<b>", "121414", ""])
def test_native_title_never_echoes_unvalidated_input(geoid):
    title, _, _ = da.native_plot_response({"geoid": geoid}, "<script>")
    assert "<" not in title and "unrecognised id" in title and "unknown" in title


def test_stale_utah_setting_is_unavailable_not_fatal(monkeypatch):
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, "/nonexistent/SWE_2013-03-05.geojson")
    assert da.utah_nwm_available(True) is None
    with pytest.raises(da.DataFormatError):
        da.dev_utah_nwm_file(True)


def test_production_mode_ignores_every_development_setting(monkeypatch):
    from tethysapp.sweml import ensemble_source as es, native_timeseries as nt
    for name in (da.DEV_LOCAL_V2_ENV, da.DEV_UTAH_NWM_ENV, es.MAPPING_ENV, es.MEMBERS_ENV, nt.TIMESERIES_ENV):
        monkeypatch.setenv(name, "/anything")
    assert da.dev_local_v2_file(False) is None and da.utah_nwm_available(False) is None
    assert es.configured_sources(False) is None and es.verified_sample_cells(False) == []
    assert nt.supported_cells(False) == [] and nt.navigation_cells(False) == []


def test_infinite_member_values_are_treated_as_missing():
    frame = pd.DataFrame({"HOO 2013": [float("inf"), 1.0], "HOO 2014": [2.0, float("-inf")]},
                         index=["2025-10-01", "2025-10-02"])
    stats = en.ensemble_statistics(frame, "2025-10-01", "2025-10-02")
    assert stats["max"].tolist() == [2.0, 1.0] and stats["min"].tolist() == [2.0, 1.0] and stats["n_valid"].tolist() == [1, 1]


def test_nan_and_infinity_become_null_so_the_browser_can_parse_the_layer(tmp_path):
    path = tmp_path / "x.geojson"
    path.write_text('{"type":"FeatureCollection","features":[' + ",".join(
        '{"properties":{"geoid":"NWM31_1_%d","SWE":%s,"x":1,"y":1}}' % (i, v)
        for i, v in enumerate(["NaN", "Infinity", "-Infinity", "0"])) + "]}")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=da.BUCKET_NAME)
        s3.put_object(Bucket=da.BUCKET_NAME, Key="k", Body=path.read_bytes())
        loaded = [da.read_geojson("k"), da.read_local_geojson(path), da.read_local_native_geojson(path)]
    for data in loaded:
        assert [f["properties"]["SWE"] for f in data["features"]] == [None, None, None, 0]
