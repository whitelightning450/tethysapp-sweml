"""
Tests for the development-only ensemble source. All data here is SYNTHETIC (invented ids and values written to tmp_path);
it checks wiring and safeguards, not real SWEMLv2 predictions.

Run with:  python -m pytest tethysapp/sweml/tests/test_ensemble_source.py
"""
import json
from pathlib import Path

import pandas as pd
import pytest

from tethysapp.sweml import ensemble_source as src

REPO = Path(__file__).resolve().parents[3]
CELL, OTHER = "cell_A", "cell_B"


def member_rows(cell=CELL, days=("2025-10-01", "2025-10-02"), n=12, offset=0.0):
    return pd.DataFrame([{"cell_id": cell, "date": d, "hoo_year": 2013 + m, "swe_cm": m + i + offset, "units": "cm",
                          "run_id": "synthetic-run", "pipeline_ver": "v0"} for i, d in enumerate(days) for m in range(n)])


@pytest.fixture
def files(tmp_path, monkeypatch):
    mapping = tmp_path / "map.csv"
    pd.DataFrame({"geoid": ["10", "20", "30"], "cell_id": [CELL, OTHER, "cell_C"]}).to_csv(mapping, index=False)
    members = tmp_path / "members.csv"
    pd.concat([member_rows(CELL), member_rows(OTHER, offset=100.0)]).to_csv(members, index=False)
    monkeypatch.setenv(src.MAPPING_ENV, str(mapping))
    monkeypatch.setenv(src.MEMBERS_ENV, str(members))
    return mapping, members


def test_disabled_without_debug_or_settings(files, monkeypatch):
    assert src.configured_sources(False) is None
    monkeypatch.delenv(src.MEMBERS_ENV)
    assert src.configured_sources(True) is None


def test_plot_uses_geoid_mapping_and_exact_cell(files):
    title, data, layout = src.plot_for_geoid(src.configured_sources(True), "10")
    median = next(d for d in data if d["name"] == "Median")
    assert median["y"][0] == 5.5 and median["y"][1] == 6.5  # members 0..11 (+1 on day two); cell_B would be +100
    assert "12 of 12 models" in title and CELL in title
    assert layout["yaxis"]["title"] == "SWE (cm)" and "synthetic-run" in layout["annotations"][0]["text"]
    assert len(median["x"]) == 274
    json.dumps(data)


def test_second_cell_gets_its_own_data(files):
    _, data, _ = src.plot_for_geoid(src.configured_sources(True), "20")
    assert next(d for d in data if d["name"] == "Median")["y"][0] == 105.5


@pytest.mark.parametrize("geoid", ["30", "999", "", "1e3", "../etc", "10 ", "-1", "12345678"])
def test_unmapped_or_malformed_geoid_has_no_fallback(files, geoid):
    with pytest.raises(src.NoSampleData):
        src.plot_for_geoid(src.configured_sources(True), geoid)


def test_incomplete_members_flagged_not_filled(files):
    mapping, members = files
    rows = member_rows()
    rows = rows[~((rows.date == "2025-10-02") & (rows.hoo_year > 2015))]
    rows.to_csv(members, index=False)
    title, data, _ = src.plot_for_geoid((mapping, members), "10")
    assert "1 of 274 days complete" in title and data[-1]["mode"] == "markers" and data[-1]["customdata"] == [3]


def test_bad_values_stay_missing(files):
    mapping, members = files
    rows = member_rows()
    rows["swe_cm"] = rows["swe_cm"].astype(object)
    rows.loc[0, "swe_cm"] = "n/a"
    rows.to_csv(members, index=False)
    _, data, _ = src.plot_for_geoid((mapping, members), "10")
    assert next(d for d in data if d["name"] == "Median")["customdata"][0] == 11  # 11 valid members, not 12 with a zero


@pytest.mark.parametrize("edit", [
    lambda r: r.assign(units="in"),
    lambda r: pd.concat([r, member_rows(n=13)]),
    lambda r: r.assign(hoo_year="x"),
    lambda r: r.drop(columns=["run_id"]),
])
def test_bad_member_files_raise_source_error(files, edit):
    mapping, members = files
    edit(member_rows()).to_csv(members, index=False)
    with pytest.raises(src.SourceError):
        src.plot_for_geoid((mapping, members), "10")


def test_mapping_without_columns_or_with_duplicates(files):
    mapping, members = files
    pd.DataFrame({"a": [1]}).to_csv(mapping, index=False)
    with pytest.raises(src.SourceError):
        src.plot_for_geoid((mapping, members), "10")
    pd.DataFrame({"geoid": ["10", "10"], "cell_id": [CELL, OTHER]}).to_csv(mapping, index=False)
    with pytest.raises(src.NoSampleData):
        src.plot_for_geoid((mapping, members), "10")


def test_path_safeguards(tmp_path, monkeypatch, files):
    monkeypatch.setenv(src.MAPPING_ENV, "relative.csv")
    with pytest.raises(src.SourceError):
        src.configured_sources(True)
    inside = REPO / "tethysapp" / "sweml" / "tests" / "tmp_inside_map.csv"
    inside.write_text("geoid,cell_id\n")
    try:
        monkeypatch.setenv(src.MAPPING_ENV, str(inside))
        with pytest.raises(src.SourceError):
            src.configured_sources(True)
    finally:
        inside.unlink()
    link = tmp_path / "link.csv"
    link.symlink_to(files[1])
    monkeypatch.setenv(src.MAPPING_ENV, str(link))
    with pytest.raises(src.SourceError):
        src.configured_sources(True)
    monkeypatch.setenv(src.MAPPING_ENV, str(tmp_path / "missing.csv"))
    with pytest.raises(src.SourceError):
        src.configured_sources(True)


def test_error_messages_do_not_leak_paths(files):
    mapping, members = files
    pd.DataFrame({"a": [1]}).to_csv(mapping, index=False)
    with pytest.raises(src.SourceError) as e:
        src.plot_for_geoid((mapping, members), "10")
    assert str(mapping.parent) not in str(e.value)


def test_csv_files_are_ignored_by_git_check():
    import subprocess
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout.split()
    assert [t for t in tracked if t.lower().endswith((".csv", ".parquet", ".geojson"))] == []


def test_sequential_runs_plot_and_report_provenance(files):
    mapping, members = files
    rows = member_rows(days=("2025-10-01", "2025-10-02", "2025-10-03"))
    rows["run_id"] = rows["date"].map({"2025-10-01": "run-A", "2025-10-02": "run-A", "2025-10-03": "run-B"})
    rows.to_csv(members, index=False)
    title, data, layout = src.plot_for_geoid((mapping, members), "10")
    [block] = layout["annotations"]  # one block, so notes cannot overlap each other
    assert all(len(line) <= 135 for line in block["text"].split("<br>")) and layout["margin"]["b"] >= 200
    assert block["y"] < layout["legend"]["y"] and block["yanchor"] == "top"
    note = block["text"].replace("<br>", " ")
    assert "run-A (2025-10-01 to 2025-10-02)" in note and "run-B (2025-10-03 to 2025-10-03)" in note
    assert "No ground-truth accuracy evaluation has been done." in note and "not a confidence interval" in note
    assert len(next(d for d in data if d["name"] == "Median")["x"]) == 274


def test_conflicting_runs_within_a_date_raise_source_error(files):
    mapping, members = files
    rows = member_rows()
    rows.loc[0, "run_id"] = "other-run"
    rows.to_csv(members, index=False)
    with pytest.raises(src.SourceError):
        src.plot_for_geoid((mapping, members), "10")


# ---- development-only sample cell navigation (server-side gating; synthetic mapping files) ----

def sample_mapping(path, overrides=None):
    rows = {c["geoid"]: c["cell_id"] for c in src.SAMPLE_CELLS}
    rows.update(overrides or {})
    pd.DataFrame({"geoid": list(rows), "cell_id": list(rows.values())}).to_csv(path, index=False)


def test_sample_cells_listed_only_when_verified_by_mapping(files):
    mapping, _ = files
    sample_mapping(mapping)
    cells = src.verified_sample_cells(True)
    assert [c["geoid"] for c in cells] == ["121414", "141041", "7758"]
    assert cells[0]["cell_id"] == "750M_38.135505_-119.499367" and cells[2]["lat"] == 42.55177


def test_sample_cells_hidden_without_debug_or_config(files, monkeypatch):
    sample_mapping(files[0])
    assert src.verified_sample_cells(False) == []
    monkeypatch.delenv(src.MAPPING_ENV)
    assert src.verified_sample_cells(True) == []


def test_sample_cell_dropped_when_mapping_disagrees_or_is_missing(files):
    mapping, _ = files
    sample_mapping(mapping, {"141041": "750M_wrong"})
    assert [c["geoid"] for c in src.verified_sample_cells(True)] == ["121414", "7758"]
    pd.DataFrame({"geoid": ["121414"], "cell_id": ["750M_38.135505_-119.499367"]}).to_csv(mapping, index=False)
    assert [c["geoid"] for c in src.verified_sample_cells(True)] == ["121414"]


def test_sample_cells_empty_for_unusable_configuration(files, monkeypatch):
    monkeypatch.setenv(src.MAPPING_ENV, "relative.csv")
    assert src.verified_sample_cells(True) == []
