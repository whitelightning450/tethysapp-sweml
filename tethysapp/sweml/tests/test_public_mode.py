"""Dataset registry and read-only public mode. Every dataset here is SYNTHETIC."""
import hashlib
import json

import pytest

from .test_controllers import RequestFactory, controllers, da  # loads Tethys against a throwaway TETHYS_HOME
from tethysapp.sweml import datasets  # the same module object the controllers use

UTAH = da.MODEL_UTAH_NWM


def geojson(path, date, members=3):
    props = {"date": date, "n_members": members, **{field: 1.0 for field in datasets.UNITS}}
    features = [{"type": "Feature", "properties": {**props, "geoid": f"NWM31_1_{i}"},
                 "geometry": {"type": "Point", "coordinates": [-111.0, 40.0]}} for i in (1, 2)]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return {"dataset_id": f"synthetic-{date}", "date": date, "domain": "SYNTHETIC", "grid": datasets.GRID,
            "resolution_m": 1000, "model_version": "synthetic", "members": ["a", "b", "c"], "units": dict(datasets.UNITS),
            "missing_data": "SYNTHETIC", "cell_count": 2, "geojson": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "source": "SYNTHETIC",
            "validation_status": "accepted", "publication_approved": True}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    def write(*entries):
        path = tmp_path / "registry.json"
        path.write_text(json.dumps({"datasets": list(entries)}))
        monkeypatch.setenv(datasets.REGISTRY_ENV, str(path))
        monkeypatch.setattr(controllers.settings, "DEBUG", False)
        monkeypatch.setattr(da, "get_s3_client", lambda: pytest.fail("public mode must never reach S3"))
    return write


def entry(tmp_path, day="2013-03-05", **changes):
    return {**geojson(tmp_path / f"SYNTHETIC_{day}.geojson", day), **changes}


def test_registry_is_off_by_default(monkeypatch):
    monkeypatch.delenv(datasets.REGISTRY_ENV, raising=False)
    assert not datasets.public_mode() and datasets.load_datasets() == {}


def test_accepted_datasets_are_served_with_debug_off(tmp_path, registry):
    registry(entry(tmp_path), entry(tmp_path, "2026-11-17"))
    assert sorted(datasets.utah_datasets(False)) == ["2013-03-05", "2026-11-17"]
    assert datasets.utah_datasets(False)["2026-11-17"]["members"] == 3


@pytest.mark.parametrize("changes", [
    {"validation_status": "provisional"}, {"publication_approved": False}, {"publication_approved": "yes"},
    {"sha256": "0" * 64}, {"cell_count": 3}, {"date": "2026-11-18"}, {"members": ["a", "b"]}, {"members": ["a", "a", "b"]},
    {"units": {**datasets.UNITS, "SWE": "cm"}}, {"grid": "750m"}, {"source": ""}, {"geojson": "relative.geojson"},
    {"geojson": __file__}])
def test_a_dataset_failing_any_check_is_not_served_and_others_still_are(tmp_path, registry, changes):
    registry(entry(tmp_path), entry(tmp_path, "2026-11-17", **changes))
    assert list(datasets.load_datasets()) == ["2013-03-05"]


def test_an_unreadable_registry_serves_nothing_and_stays_public(tmp_path, monkeypatch):
    path = tmp_path / "registry.json"
    path.write_text("not json")
    monkeypatch.setenv(datasets.REGISTRY_ENV, str(path))
    assert datasets.public_mode() and datasets.utah_datasets(True) == {}


@pytest.mark.parametrize("query,expected", [
    ({"model_id": UTAH, "date": "2026-11-17"}, "No approved Utah prediction is available for 2026-11-17"),
    ({"model_id": da.MODEL_V1, "date": "2013-03-05"}, "provides only the Utah"),
    ({"model_id": da.MODEL_V2}, "provides only the Utah")])
def test_unavailable_dates_and_other_models_show_a_message_and_no_data(tmp_path, registry, monkeypatch, query, expected):
    registry(entry(tmp_path))
    assert list(datasets.load_datasets()) == ["2013-03-05"]  # validation reads the file; do that before forbidding reads
    messages = []
    monkeypatch.setattr(controllers.messages, "error", lambda request, text: messages.append(str(text)))
    monkeypatch.setattr(da, "read_local_native_geojson", lambda path: pytest.fail("no dataset may be loaded"))
    assert controllers.swe().compose_layers(RequestFactory().get("/", query), None, None) == []
    assert expected in messages[0] and str(tmp_path) not in messages[0]


def test_public_context_uses_the_selected_datasets_own_date_and_members(tmp_path, registry, monkeypatch):
    registry(entry(tmp_path), entry(tmp_path, "2026-11-17"))
    monkeypatch.setattr(controllers.MapLayout, "get_context", lambda self, *a, **k: {})
    context = controllers.swe().get_context(RequestFactory().get("/"))  # plain URL: newest approved Utah dataset
    assert (context["native_date"], context["native_members"], context["public_mode"]) == ("November 17, 2026", 3, True)
    assert context["dev_sample_cells"] == [] and context["native_plot_cells"] == []
    missing = controllers.swe().get_context(RequestFactory().get("/", {"model_id": UTAH, "date": "2026-11-16"}))
    assert not missing["native_utah"] and "no data" in missing["nav_subtitle"]


@pytest.mark.parametrize("layer", ["SWE", "SWE_UCRB", da.V2_LAYER_NAME])
def test_public_mode_rejects_every_non_utah_plot(tmp_path, registry, layer):
    registry(entry(tmp_path))
    title, series, _ = controllers.swe().get_plot_for_layer_feature(
        None, layer, "1", {"popup_title": "2013-03-05"}, {"x": -111.0, "y": 40.0, "geoid": "0"}, None)
    assert series == [] and title == "The plot request for this cell is not valid."


def test_data_outside_the_registry_folder_or_a_reused_id_is_not_served(tmp_path, monkeypatch):
    approved = tmp_path / "approved"
    approved.mkdir()
    good, outside = entry(approved), entry(tmp_path, "2026-11-17")
    twin = {**entry(approved, "2026-11-18"), "dataset_id": good["dataset_id"]}
    path = approved / "registry.json"
    path.write_text(json.dumps({"datasets": [good, outside, twin]}))
    monkeypatch.setenv(datasets.REGISTRY_ENV, str(path))
    assert list(datasets.load_datasets()) == ["2013-03-05"]


def test_unused_native_fields_are_not_sent_and_values_are_unchanged(tmp_path, registry, monkeypatch):
    item = entry(tmp_path)
    data = json.loads(open(item["geojson"]).read())
    for feature in data["features"]:
        feature["properties"].update(model="m", grid="g", viirs_policy="p", swe_cm_std=2.5)
    open(item["geojson"], "w").write(json.dumps(data))
    item["sha256"] = hashlib.sha256(open(item["geojson"], "rb").read()).hexdigest()
    registry(item)
    sent = []
    monkeypatch.setattr(controllers.swe, "build_geojson_layer", lambda self, **kwargs: sent.append(kwargs["geojson"]))
    monkeypatch.setattr(controllers.swe, "build_layer_group", lambda self, **kwargs: kwargs)
    controllers.swe().compose_layers(RequestFactory().get("/", {"model_id": UTAH, "date": "2013-03-05"}), None, None)
    props = sent[0]["features"][0]["properties"]
    assert not set(controllers.NATIVE_UNUSED_PROPERTIES) & set(props)
    assert {k: props[k] for k in datasets.UNITS} == {k: 1.0 for k in datasets.UNITS}
    assert json.loads(open(item["geojson"]).read()) == data  # the source file is untouched
