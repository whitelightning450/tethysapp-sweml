"""Native Utah sampled-date series. Fixtures are SYNTHETIC (software tests only); one test also checks the real package
independently when it is present on this machine."""
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from .. import ensemble as en
from .. import ensemble_source as es
from .. import native_timeseries as nt

SCHEDULE = ["2013-02-26", "2013-03-05", "2013-03-12"]
CELLS = ["NWM31_1000_2000", "NWM31_1001_2001"]
ELIGIBLE = [("NWM31_1000_2000", "2013-02-26"), ("NWM31_1000_2000", "2013-03-05"), ("NWM31_1001_2001", "2013-03-05"),
            ("NWM31_1001_2001", "2013-03-12")]
YEARS = list(range(2013, 2025))


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def build(tmp_path, members=None, eligible=ELIGIBLE, mutate_manifest=None, summary_mutate=None):
    d = tmp_path / "pkg"
    d.mkdir()
    rng = np.random.default_rng(0)
    if members is None:
        rows = [{"cell_id": c, "date": dt, "hoo_year": y, "swe_raw_cm": float(rng.normal(20, 5)), "swe_cm": 0.0}
                for c, dt in eligible for y in YEARS]
        members = pd.DataFrame(rows)
        members["swe_raw_cm"] = members["swe_raw_cm"].round(3)
        members["swe_cm"] = members["swe_raw_cm"].clip(lower=0)
    members.to_parquet(d / nt.MEMBERS_FILE)
    status = [(c, dt, "predicted" if (c, dt) in set(eligible) else "excluded_missing_viirs") for c in CELLS for dt in SCHEDULE]
    pd.DataFrame(status, columns=["cell_id", "date", "prediction_status"]).to_csv(d / nt.ELIGIBILITY_FILE, index=False)
    centroids = {"NWM31_1000_2000": (40.0, -111.0), "NWM31_1001_2001": (40.01, -111.01)}   # SYNTHETIC coordinates
    summary = pd.DataFrame([{"cell_id": c, "date": dt, "cen_lat": centroids[c][0], "cen_lon": centroids[c][1]} for c, dt in eligible])
    if summary_mutate:
        summary = summary_mutate(summary)
    summary.to_parquet(d / nt.SUMMARY_FILE)
    manifest = {"target_cells": CELLS, "prediction_dates": SCHEDULE, "hoo_years": YEARS,
                "eligible_pairs": [{"cell_id": c, "date": dt} for c, dt in eligible],
                "checksums": {nt.MEMBERS_FILE: _sha(d / nt.MEMBERS_FILE), nt.SUMMARY_FILE: _sha(d / nt.SUMMARY_FILE),
                              nt.ELIGIBILITY_FILE: _sha(d / nt.ELIGIBILITY_FILE)}}
    if mutate_manifest:
        mutate_manifest(manifest)
    (d / nt.MANIFEST_FILE).write_text(json.dumps(manifest))
    return d, members


@pytest.fixture(autouse=True)
def _fresh():
    nt._load.cache_clear()
    yield
    nt._load.cache_clear()


def test_supported_cells_and_gating(tmp_path, monkeypatch):
    d, _ = build(tmp_path)
    monkeypatch.delenv(nt.TIMESERIES_ENV, raising=False)
    assert nt.supported_cells(True) == []
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    assert nt.supported_cells(False) == []                       # DEBUG only
    assert nt.supported_cells(True) == sorted(CELLS)
    monkeypatch.setenv(nt.TIMESERIES_ENV, "relative/dir")
    assert nt.supported_cells(True) == []                        # invalid configuration never enables plotting


def test_plot_uses_the_sampled_dates_only_and_leaves_excluded_dates_blank(tmp_path, monkeypatch):
    d, members = build(tmp_path)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    title, data, layout = nt.plot_for_cell(True, "NWM31_1000_2000")
    json.dumps([title, data, layout])
    median = next(t for t in data if t["name"] == "Median")
    assert median["x"] == SCHEDULE and len(median["x"]) == 3        # no invented daily index
    assert median["y"][2] is None and median["y"][0] is not None     # excluded sampled date stays blank, not zero
    assert all(t["mode"] == "lines+markers" and t["connectgaps"] is False for t in data if t["name"] in ("Max", "Min", "Mean", "Median"))
    assert "2 of 3 sampled dates available" in title and "NWM31_1000_2000" in title and "274" not in title
    assert layout["yaxis"]["title"] == "SWE (cm)" and layout["xaxis"]["tickvals"] == SCHEDULE
    assert any("not a daily series" in a["text"] for a in layout["annotations"])
    assert not any("April 15" in a["text"] for a in layout["annotations"])  # no historical provenance leaks in


def test_sampled_chart_never_draws_a_band_across_a_missing_date(tmp_path, monkeypatch):
    d, members = build(tmp_path)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    _, data, layout = nt.plot_for_cell(True, "NWM31_1000_2000")           # date 3 (2013-03-12) has no prediction
    assert not any("fill" in t for t in data) and not any(t["name"] == "Min/max envelope" for t in data)
    bars = next(t for t in data if t["name"].startswith("Min-max range"))
    sub = members[members.cell_id == "NWM31_1000_2000"]
    for i, dt in enumerate(SCHEDULE):
        vals = sub[sub.date == dt].swe_cm
        if vals.empty:                                                    # blank date: no bar, no value
            assert bars["y"][i] is None and bars["error_y"]["array"][i] is None and bars["error_y"]["arrayminus"][i] is None
        else:
            assert abs(bars["error_y"]["array"][i] - (vals.max() - vals.median())) < 1e-9
            assert abs(bars["error_y"]["arrayminus"][i] - (vals.median() - vals.min())) < 1e-9
    assert any("Vertical bars" in a["text"] for a in layout["annotations"]) and not any("Shaded band" in a["text"] for a in layout["annotations"])


def test_plotted_statistics_equal_an_independent_calculation(tmp_path, monkeypatch):
    d, members = build(tmp_path)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    _, data, _ = nt.plot_for_cell(True, "NWM31_1001_2001")
    sub = members[members.cell_id == "NWM31_1001_2001"]
    for name, fn in (("Median", "median"), ("Mean", "mean"), ("Min", "min"), ("Max", "max")):
        y = next(t for t in data if t["name"] == name)["y"]
        for dt, got in zip(SCHEDULE, y):
            vals = sub[sub.date == dt].swe_cm
            assert (got is None) if vals.empty else abs(got - getattr(vals, fn)()) < 1e-9


def test_unsupported_and_legacy_ids_are_rejected_not_routed_elsewhere(tmp_path, monkeypatch):
    d, _ = build(tmp_path)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    for bad in ("NWM31_9999_9999", "121414", "750M_38.135505_-119.499367", "NWM31_x_1", "", None, 5):
        with pytest.raises(es.NoSampleData):
            nt.plot_for_cell(True, bad)
    monkeypatch.delenv(nt.TIMESERIES_ENV)
    with pytest.raises(es.NoSampleData):
        nt.plot_for_cell(True, "NWM31_1000_2000")


def test_integrity_and_schema_failures_are_refused(tmp_path, monkeypatch):
    def tamper(tmp, f):
        d, _ = build(tmp)
        f(d)
        monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
        nt._load.cache_clear()
        with pytest.raises(es.SourceError):
            nt.plot_for_cell(True, "NWM31_1000_2000")
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir(); (tmp_path / "c").mkdir()
    tamper(tmp_path / "a", lambda d: (d / nt.ELIGIBILITY_FILE).write_text((d / nt.ELIGIBILITY_FILE).read_text() + "\n"))  # checksum
    _, m = build(tmp_path / "b")
    bad = m.copy(); bad.loc[0, "swe_cm"] = -1.0
    shutil_dir = tmp_path / "bb"; shutil_dir.mkdir()
    d2, _ = build(shutil_dir, members=bad)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d2)); nt._load.cache_clear()
    with pytest.raises(es.SourceError, match="non-negative"):
        nt.plot_for_cell(True, "NWM31_1000_2000")
    short = m.iloc[1:]                                              # 11 members for one pair
    d3, _ = build(tmp_path / "c", members=short)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d3)); nt._load.cache_clear()
    with pytest.raises(es.SourceError, match="exactly 12"):
        nt.plot_for_cell(True, "NWM31_1000_2000")


def test_duplicate_member_rows_and_dates_outside_the_schedule_are_refused(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    base = build(tmp_path / "x")[1]
    dup = pd.concat([base, base.iloc[[0]]], ignore_index=True)
    (tmp_path / "y").mkdir(); d, _ = build(tmp_path / "y", members=dup)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d)); nt._load.cache_clear()
    with pytest.raises(es.SourceError, match="Duplicate"):
        nt.plot_for_cell(True, "NWM31_1000_2000")
    off = base.copy(); off["date"] = off["date"].replace("2013-02-26", "2013-02-27")
    (tmp_path / "z").mkdir(); d, _ = build(tmp_path / "z", members=off)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d)); nt._load.cache_clear()
    with pytest.raises(es.SourceError, match="outside"):
        nt.plot_for_cell(True, "NWM31_1000_2000")


def test_navigation_cells_come_from_the_package(tmp_path, monkeypatch):
    d, _ = build(tmp_path)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d))
    nav = nt.navigation_cells(True)
    assert [c["id"] for c in nav] == ["NWM31_1000_2000", "NWM31_1001_2001"]
    first = nav[0]
    assert (first["lat"], first["lon"]) == (40.0, -111.0)                    # centroid from the summary, not hardcoded
    assert first["available"] == 2 and first["sampled"] == 3                  # dates with a prediction / planned dates
    assert first["label"] == "Native cell NWM31_1000_2000"                    # unknown ids get a neutral label
    assert nt.navigation_cells(False) == []                                   # DEBUG only
    monkeypatch.delenv(nt.TIMESERIES_ENV)
    assert nt.navigation_cells(True) == []


def test_navigation_labels_and_order_for_the_four_known_cells():
    assert nt.LABEL_ORDER == ["NWM31_2088_1111", "NWM31_2096_1180", "NWM31_1876_1007", "NWM31_1945_1144"]
    assert [nt.LOCATION_LABELS[c] for c in nt.LABEL_ORDER] == ["Wasatch Mountains", "Uinta Mountains", "Tushar Mountains", "Lower-elevation sample"]


def test_summary_tampering_or_bad_centroids_disable_navigation_and_plots(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir(); d, _ = build(tmp_path / "a")
    (d / nt.SUMMARY_FILE).write_bytes((d / nt.SUMMARY_FILE).read_bytes() + b"x")      # checksum no longer matches
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d)); nt._load.cache_clear()
    assert nt.navigation_cells(True) == [] and nt.supported_cells(True) == []
    with pytest.raises(es.SourceError):
        nt.plot_for_cell(True, "NWM31_1000_2000")
    (tmp_path / "b").mkdir()
    def split(summary):                                                              # two different centroids for one cell
        summary.loc[0, "cen_lat"] = 41.0
        return summary
    d2, _ = build(tmp_path / "b", summary_mutate=split)
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d2)); nt._load.cache_clear()
    assert nt.navigation_cells(True) == []
    (tmp_path / "c").mkdir()
    d3, _ = build(tmp_path / "c", summary_mutate=lambda s: s.assign(cen_lat=float("nan")))   # non-finite centroid
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(d3)); nt._load.cache_clear()
    assert nt.navigation_cells(True) == []


def test_package_inside_the_repository_is_refused(monkeypatch):
    repo_dir = Path(nt.__file__).resolve().parent
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(repo_dir))
    with pytest.raises(es.SourceError):
        nt._directory(True)


def test_default_daily_chart_is_unchanged_and_schedule_is_strict():
    frame = pd.DataFrame({"HOO 2013": [1.0, 2.0], "HOO 2014": [2.0, 3.0]}, index=["2025-10-01", "2025-10-03"])
    data, layout, summary = en.build_ensemble_traces(frame, "2025-10-01", "2025-10-05")
    assert summary["n_days"] == 5 and all(t["mode"] == "lines" for t in data[:5]) and layout["xaxis"]["title"] == "Date"
    assert any(t["name"] == "Min/max envelope" and t.get("fill") == "tonexty" for t in data)   # daily charts keep their band
    with pytest.raises(en.EnsembleDataError):                       # a date outside the schedule is never silently dropped
        en.ensemble_statistics(frame, "2025-10-01", "2025-10-05", schedule=["2025-10-01"])
    with pytest.raises(en.EnsembleDataError):
        en.ensemble_statistics(frame, "2025-10-01", "2025-10-05", schedule=[])


REAL = Path(os.path.expanduser("~/utah_nwm_tethys_v2/timeseries_demo_v1"))


@pytest.mark.skipif(not (REAL / nt.MANIFEST_FILE).exists(), reason="real CHPC package not on this machine")
def test_real_package_matches_an_independent_recomputation(monkeypatch):
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(REAL))
    members = pd.read_parquet(REAL / nt.MEMBERS_FILE)
    assert nt.supported_cells(True) == sorted(members.cell_id.unique())
    for cell in nt.supported_cells(True):
        _, data, _ = nt.plot_for_cell(True, cell)
        med = next(t for t in data if t["name"] == "Median")
        for dt, got in zip(med["x"], med["y"]):
            vals = members[(members.cell_id == cell) & (members.date == dt)].swe_cm
            assert (got is None) if vals.empty else abs(got - vals.median()) < 1e-9


STATEWIDE = Path(os.path.expanduser("~/utah_nwm_tethys_v2/final_engineering_day_v2/summary_corrected_20130305_option1.parquet"))


@pytest.mark.skipif(not ((REAL / nt.MANIFEST_FILE).exists() and STATEWIDE.exists()), reason="real packages not on this machine")
def test_real_navigation_matches_the_statewide_product_and_the_members(monkeypatch):
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(REAL))
    statewide = pd.read_parquet(STATEWIDE).set_index("cell_id")
    members = pd.read_parquet(REAL / nt.MEMBERS_FILE)
    nav = nt.navigation_cells(True)
    assert [c["id"] for c in nav] == nt.LABEL_ORDER
    for c in nav:
        assert abs(c["lat"] - statewide.loc[c["id"], "cen_lat"]) < 1e-9 and abs(c["lon"] - statewide.loc[c["id"], "cen_lon"]) < 1e-9
        assert c["available"] == members[members.cell_id == c["id"]].date.nunique() and c["sampled"] == 4


@pytest.mark.parametrize("map_date,offered", [("2013-03-05", True), ("2026-11-17", False)])
def test_series_are_offered_only_for_a_map_date_the_package_sampled(tmp_path, monkeypatch, map_date, offered):
    monkeypatch.setenv(nt.TIMESERIES_ENV, str(build(tmp_path)[0]))
    path = tmp_path / f"SYNTHETIC_{map_date}.geojson"
    path.write_text("{}")
    monkeypatch.setenv("SWEML_DEV_UTAH_NWM_GEOJSON", str(path))
    assert bool(nt.supported_cells(True)) is offered
    assert bool(nt.navigation_cells(True)) is offered
