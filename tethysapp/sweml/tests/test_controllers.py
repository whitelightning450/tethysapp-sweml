"""
The app's page and plot hooks with Tethys loaded against a throwaway TETHYS_HOME (the real portal is never touched).
"""
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("tethys_portal")
os.environ["TETHYS_HOME"] = tempfile.mkdtemp()
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tethys_portal.settings")
import django  # noqa: E402

django.setup()
from django.contrib.messages.storage.cookie import CookieStorage  # noqa: E402
from django.test import RequestFactory  # noqa: E402

from tethysapp.sweml import controllers, data_access as da  # noqa: E402

PROPS = {"x": -106.789, "y": 39.215, "geoid": "0"}
DATA = {"popup_title": "2024-01-15"}


@pytest.fixture
def s3_keys(monkeypatch):
    """Every S3 key the app asks for; the read itself returns a small SYNTHETIC series."""
    keys = []

    def read(key):
        keys.append(key)
        return b"date,SWE\n2024-01-14,1.0\n2024-01-15,\n"

    monkeypatch.setattr(da, "read_object_bytes", read)
    return keys


def plot(layer, props=PROPS, data=DATA):
    return controllers.swe().get_plot_for_layer_feature(None, layer, "1", data, props, None)


@pytest.mark.parametrize("layer,key", [
    ("SWE", f"{da.V1_CSV_PREFIX}/swe_1000m_39.215_-106.789.csv"),
    ("SWE_UCRB", "SWEMLv1Regional/UCRB/2023/Data/csv/swe_1000m_39.215_-106.789.csv"),
    ("SWE_Tuolumne_Basin", "SWEMLv1Regional/Tuolumne_Basin/2023/Data/csv/swe_1000m_39.215_-106.789.csv")])
def test_legacy_point_plots_keep_their_keys_and_leave_gaps(s3_keys, layer, key):
    title, data, _ = plot(layer)
    assert s3_keys == [key] and title == "SWE at Lat: 39.215 Lon: -106.789" and data[0]["y"] == [1.0, None]


@pytest.mark.parametrize("layer,props,data", [
    ("SWE_UCRB/../../other", PROPS, DATA), ("SWE_Elsewhere", PROPS, DATA), ("evil", PROPS, DATA),
    ("SWE", {"x": "../../k", "y": 39.2}, DATA), ("SWE", {}, DATA), ("SWE", [1], DATA), ("SWE", PROPS, [1]),
    ("SWE", PROPS, {}), ("SWE", PROPS, {"popup_title": "0001-01-01"}), (da.V2_LAYER_NAME, {"geoid": "0"}, DATA)])
def test_invalid_plot_requests_never_reach_s3(s3_keys, layer, props, data):
    title, series, _ = plot(layer, props, data)
    assert s3_keys == [] and series == [] and title == "The plot request for this cell is not valid."


@pytest.mark.parametrize("query", [{"model_id": da.MODEL_V1, "date": "2024-01-15"},
                                   {"model_id": da.MODEL_V2, "date": "2026-01-15"},
                                   {"model_id": da.MODEL_UTAH_NWM}])
def test_stale_utah_setting_does_not_break_the_page_context(monkeypatch, query):
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, "/nonexistent/SWE_2013-03-05.geojson")
    monkeypatch.setattr(controllers.MapLayout, "get_context", lambda *a, **k: {})
    context = controllers.swe().get_context(RequestFactory().get("/", query))
    assert context["native_utah"] is False


@pytest.mark.parametrize("failure,message", [
    (da.DataConnectionError("x"), da.CONNECTION_ERROR_MESSAGE), (da.DataAccessError("x"), da.ACCESS_ERROR_MESSAGE),
    (b"{broken", "unexpected format"),
    (b'{"type":"FeatureCollection","features":[{"properties":{"SWE":1,"x":1,"y":1},"geometry":5}]}', "unexpected format")])
def test_map_failures_show_a_message_instead_of_crashing(monkeypatch, failure, message):
    def read(_):
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(da, "read_object_bytes", read)
    request = RequestFactory().get("/", {"model_id": da.MODEL_V1, "date": "2024-01-15"})
    request._messages = CookieStorage(request)
    assert controllers.swe().compose_layers(request, None, None) == []
    assert any(message in str(m) for m in request._messages)


def _compose(model, date):
    request = RequestFactory().get("/", {"model_id": model, "date": date})
    request._messages = CookieStorage(request)
    return controllers.swe().compose_layers(request, None, None), [str(m) for m in request._messages]


def test_stale_local_v2_setting_blocks_every_v2_date_but_not_other_models(monkeypatch):
    """
    Pins CURRENT behaviour (a decision for the owner, see the preparation report): when SWEML_DEV_LOCAL_V2_GEOJSON names
    a file that no longer exists, every SWEMLv2.0 date shows a format message instead of falling back to S3, because
    silently substituting S3 data for the local file would show different values. Nothing crashes; other models are unaffected.
    """
    monkeypatch.setenv(da.DEV_LOCAL_V2_ENV, "/nonexistent/SWE_2026-04-15_fixed.geojson")
    monkeypatch.setattr(da, "read_object_bytes", lambda key: (b'{"type":"FeatureCollection","features":[{"type":"Feature",'
        b'"properties":{"SWE":1.5,"x":-106.789,"y":39.215,"geoid":"0"},"geometry":{"type":"Polygon",'
        b'"coordinates":[[[0,0],[0,1],[1,1],[0,0]]]}}]}'))
    for date in ("2026-04-15", "2026-01-15"):
        layers, messages = _compose(da.MODEL_V2, date)
        assert layers == [] and any("unexpected format" in m for m in messages)
    layers, messages = _compose(da.MODEL_V1, "2024-01-15")
    assert len(layers) == 1 and messages == []


@pytest.mark.parametrize("model,subtitle", [(da.MODEL_V2, "SWEMLv2.0 SWE Predictions"), (da.MODEL_V1, "SWE 1-km Predictions")])
def test_subtitle_claims_1km_only_for_1km_products(monkeypatch, model, subtitle):
    monkeypatch.setattr(controllers.MapLayout, "get_context",
                        lambda self, *a, **k: {"nav_subtitle": self.map_subtitle})  # key as in Tethys MapLayout
    request = RequestFactory().get("/", {"model_id": model, "date": "2026-04-15"})
    assert controllers.swe().get_context(request)["nav_subtitle"] == subtitle


def test_native_heading_date_follows_the_configured_file(monkeypatch, tmp_path):
    path = tmp_path / "SYNTHETIC_2026-11-17.geojson"
    path.write_text("{}")
    monkeypatch.setenv(da.DEV_UTAH_NWM_ENV, str(path))
    monkeypatch.setattr(controllers.settings, "DEBUG", True)
    monkeypatch.setattr(controllers.MapLayout, "get_context", lambda self, *a, **k: {})
    request = RequestFactory().get("/", {"model_id": da.MODEL_UTAH_NWM})
    context = controllers.swe().get_context(request)
    assert context["native_date"] == "November 17, 2026"
    assert context["nav_subtitle"] == "Utah 1-km SWE, November 17, 2026 (experimental)"
    assert "2013" not in (Path(__file__).parent.parent / "templates/sweml/swe.html").read_text().split("<strong>Utah snow")[1].split("</p>")[0]
