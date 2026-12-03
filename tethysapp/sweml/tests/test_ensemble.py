"""
Tests for sweml.ensemble using SYNTHETIC tables (made-up numbers, invented model names). They check the arithmetic and
missing-data handling only; they say nothing about real SWEMLv2 predictions.

Run with:  python -m pytest tethysapp/sweml/tests/test_ensemble.py
"""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tethysapp.sweml import ensemble as en

START, END = "2025-10-01", "2026-07-01"


def table(days=("2025-10-01", "2025-10-02", "2025-10-03")):
    return pd.DataFrame({"m1": [1.0, 2.0, 3.0], "m2": [3.0, np.nan, 5.0], "m3": [2.0, 4.0, 10.0]},
                        index=pd.to_datetime(list(days)))


def test_target_period_is_274_inclusive_days():
    stats = en.ensemble_statistics(table(), START, END)
    assert len(stats) == 274 and stats.index[0] == pd.Timestamp(START) and stats.index[-1] == pd.Timestamp(END)


def test_statistics_values_and_nan_skipped():
    s = en.ensemble_statistics(table(), START, END)
    d1, d2, d3 = s.iloc[0], s.iloc[1], s.iloc[2]
    assert (d1["min"], d1["mean"], d1["median"], d1["max"], d1["n_valid"]) == (1.0, 2.0, 2.0, 3.0, 3)
    assert (d2["min"], d2["mean"], d2["median"], d2["max"], d2["n_valid"]) == (2.0, 3.0, 3.0, 4.0, 2)
    assert (d3["median"], d3["mean"], d3["max"]) == (5.0, pytest.approx(6.0), 10.0)


def test_bounds_contain_every_valid_prediction():
    s = en.ensemble_statistics(table(), START, END)
    t = table()
    for day in t.index:
        row = t.loc[day].dropna()
        assert s.loc[day, "min"] <= row.min() and s.loc[day, "max"] >= row.max()
        assert s.loc[day, "min"] <= s.loc[day, "median"] <= s.loc[day, "max"]


def test_missing_days_stay_missing_not_interpolated():
    s = en.ensemble_statistics(table(("2025-10-01", "2025-10-02", "2025-10-05")), START, END)
    gap = s.loc["2025-10-03":"2025-10-04"]
    assert gap["n_valid"].tolist() == [0, 0] and gap[["min", "mean", "median", "max"]].isna().all().all()


def test_all_nan_row_has_zero_valid_models():
    t = table()
    t.iloc[1] = np.nan
    assert en.ensemble_statistics(t, START, END).iloc[1]["n_valid"] == 0


def test_unsorted_input_is_ordered_and_out_of_range_dates_dropped():
    t = table(("2025-10-03", "2025-10-01", "2025-09-01"))
    s = en.ensemble_statistics(t, START, END)
    # row values travel with their dates: 10-03 holds [1, 3, 2]; 10-01 holds [2, NaN, 4]; 09-01 is out of range
    assert s.index.is_monotonic_increasing and s.index.min() == pd.Timestamp(START)
    assert (s.loc["2025-10-01", "max"], s.loc["2025-10-01", "n_valid"]) == (4.0, 2)
    assert (s.loc["2025-10-03", "max"], s.loc["2025-10-03", "n_valid"]) == (3.0, 3)


@pytest.mark.parametrize("bad", [
    lambda t: t.drop(columns=list(t.columns)),
    lambda t: t.rename(columns={"m1": "Median"}),
    lambda t: pd.concat([t, t[["m1"]]], axis=1),
    lambda t: t.set_axis(pd.to_datetime(["2025-10-01"] * 3)),
])
def test_invalid_tables_rejected(bad):
    with pytest.raises(en.EnsembleDataError):
        en.ensemble_statistics(bad(table()), START, END)


def test_non_numeric_and_reversed_range_rejected():
    t = table().astype(object)
    t.iloc[0, 0] = "abc"
    with pytest.raises(en.EnsembleDataError):
        en.ensemble_statistics(t, START, END)
    with pytest.raises(en.EnsembleDataError):
        en.ensemble_statistics(table(), END, START)


def test_traces_match_statistics_and_serialise_to_json():
    data, layout, summary = en.build_ensemble_traces(table(), START, END)
    by = {d["name"]: d for d in data}
    assert set(by) == {"Max", "Min/max envelope", "Min", "Mean", "Median"}
    assert by["Median"]["y"][:3] == [2.0, 3.0, 5.0] and by["Max"]["y"][:3] == [3.0, 4.0, 10.0]
    assert by["Min"]["y"][3] is None  # missing day is a gap, not zero
    assert by["Min/max envelope"]["fill"] == "tonexty" and by["Min/max envelope"]["y"] == by["Min"]["y"]
    assert by["Median"]["customdata"][:3] == [3, 2, 3]
    json.dumps({"data": data, "layout": layout})  # no NaN: strict JSON must succeed
    assert "NaN" not in json.dumps(data)
    assert summary["n_models"] == 3 and summary["days_with_any_model"] == 3 and summary["days_with_all_models"] == 2
    assert len(summary["missing_days"]) == 271


def test_dates_are_iso_and_ordered():
    data, _, _ = en.build_ensemble_traces(table(), START, END)
    x = data[4]["x"]
    assert x[0] == "2025-10-01" and x[-1] == "2026-07-01" and x == sorted(x)


def test_show_controls_visibility():
    data, _, _ = en.build_ensemble_traces(table(), START, END, show=("median",))
    vis = {d["name"]: d["visible"] for d in data}
    assert vis["Median"] is True and vis["Mean"] == "legendonly" and vis["Min"] == "legendonly"
    assert vis["Min/max envelope"] == "legendonly"


def test_envelope_without_max_line_still_has_visible_bound():
    data, _, _ = en.build_ensemble_traces(table(), START, END, show=("median", "envelope"))
    by = {d["name"]: d for d in data}
    assert by["Max"]["visible"] is True and by["Max"]["line"]["width"] == 0 and by["Max"]["showlegend"] is False


def test_units_and_spread_wording():
    _, layout, _ = en.build_ensemble_traces(table(), START, END)
    assert layout["yaxis"]["title"] == "SWE (units not confirmed)"
    assert "not a confidence interval" in layout["annotations"][0]["text"] and "3 models" in layout["annotations"][0]["text"]
    _, layout, _ = en.build_ensemble_traces(table(), START, END, units="inches")
    assert layout["yaxis"]["title"] == "SWE (inches)"


def test_model_dropdown_labels_changed_but_identifiers_preserved():
    src = (Path(__file__).resolve().parents[1] / "controllers.py").read_text()
    assert "('SWEMLv1', 'SWEMLv1.0')" in src and "('SWEMLv2', 'SWEMLv2.0')" in src
    assert "('Regional Snow Model v1.0', 'SWEML_regionalv1.0')" in src
    assert "National Snow Model" not in src
    labels = dict(re.findall(r"da\.(MODEL_\w+): '([^']+)'", src))
    options = re.findall(r"\('([^']+)', '(SWEML[^']+)'\)", src)
    assert {l for l, _ in options} == set(labels.values())


# ---- adapter for the reported long member schema (SYNTHETIC rows; invented values) ----

def long_rows(n_members=12, days=("2025-10-01", "2025-10-02"), cell="c1", **overrides):
    rows = [{"cell_id": cell, "date": d, "hoo_year": 2013 + m, "swe_cm": float(m + i), "units": "cm",
             "run_id": "synthetic", "pipeline_ver": "v0"} for i, d in enumerate(days) for m in range(n_members)]
    return pd.DataFrame(rows).assign(**overrides)


def test_long_to_wide_shape_and_values():
    wide, meta = en.members_long_to_wide(long_rows(), expected_members=12, cell_id="c1")
    assert wide.shape == (2, 12) and wide.columns[0] == "HOO 2013" and wide.columns[-1] == "HOO 2024"
    assert wide.iloc[0].tolist() == [float(m) for m in range(12)]
    assert meta["members_present"] == 12
    assert meta["runs"] == [{"run_id": "synthetic", "first_date": "2025-10-01", "last_date": "2025-10-02", "n_dates": 2}]


@pytest.mark.parametrize("make", [
    lambda: long_rows().drop(columns=["units"]),
    lambda: long_rows().iloc[0:0],
    lambda: pd.concat([long_rows(cell="c1"), long_rows(cell="c2")]),
    lambda: long_rows(units="in"),
    lambda: pd.concat([long_rows(), long_rows().assign(run_id="other")]),
    lambda: long_rows().assign(run_id=lambda d: d.run_id.where(d.index != 3, "other")),  # one member, other run
    lambda: pd.concat([long_rows(), long_rows().iloc[:1]]),
    lambda: long_rows(n_members=13),
])
def test_long_to_wide_refuses_bad_tables(make):
    with pytest.raises(en.EnsembleDataError):
        en.members_long_to_wide(make(), expected_members=12)


def test_wrong_requested_cell_refused():
    with pytest.raises(en.EnsembleDataError):
        en.members_long_to_wide(long_rows(cell="c1"), cell_id="c2")


def test_partial_members_are_kept_not_filled():
    rows = long_rows()
    rows = rows[~((rows.date == "2025-10-02") & (rows.hoo_year > 2015))]
    wide, meta = en.members_long_to_wide(rows)
    assert wide.shape == (2, 12) and wide.loc["2025-10-02"].notna().sum() == 3
    assert not (wide.fillna(-1) == 0).iloc[1, 3:].any()  # absent members are NaN, never zero


def test_unit_conversion_is_explicit_and_exact():
    wide, _ = en.members_long_to_wide(long_rows())
    assert en.convert_swe(wide, "cm") is wide
    assert en.convert_swe(wide, "inches").iloc[0, 11] == pytest.approx(11 / 2.54)
    with pytest.raises(en.EnsembleDataError):
        en.convert_swe(wide, "feet")


def test_incomplete_dates_flagged_and_count_shown():
    rows = long_rows(days=("2025-10-01", "2025-10-02", "2025-10-03"))
    rows = rows[~((rows.date == "2025-10-02") & (rows.hoo_year > 2015))]
    wide, _ = en.members_long_to_wide(rows)
    data, layout, summary = en.build_ensemble_traces(wide, START, END, expected_members=12, units="cm")
    assert summary["incomplete_days"] == ["2025-10-02"] and summary["days_with_all_models"] == 2
    marker = data[-1]
    assert marker["mode"] == "markers" and marker["x"] == ["2025-10-02"] and marker["customdata"] == [3]
    assert "12 models" in layout["annotations"][0]["text"] and layout["yaxis"]["title"] == "SWE (cm)"
    json.dumps(data)


def test_complete_ensemble_has_no_incomplete_marker():
    wide, _ = en.members_long_to_wide(long_rows())
    data, _, summary = en.build_ensemble_traces(wide, START, END, expected_members=12)
    assert summary["incomplete_days"] == [] and all(d["mode"] == "lines" for d in data)


def sequential_runs():
    rows = long_rows(days=("2025-10-01", "2025-10-02", "2025-10-03"))
    rows["run_id"] = rows["date"].map({"2025-10-01": "run-A", "2025-10-02": "run-A", "2025-10-03": "run-B"})
    return rows


def test_sequential_runs_with_different_ids_are_accepted_and_recorded():
    wide, meta = en.members_long_to_wide(sequential_runs())
    assert wide.shape == (3, 12)
    assert meta["runs"] == [
        {"run_id": "run-A", "first_date": "2025-10-01", "last_date": "2025-10-02", "n_dates": 2},
        {"run_id": "run-B", "first_date": "2025-10-03", "last_date": "2025-10-03", "n_dates": 1}]


def test_values_are_not_altered_by_run_handling():
    rows = sequential_runs()
    wide, _ = en.members_long_to_wide(rows)
    assert wide.loc["2025-10-03"].tolist() == rows[rows.date == "2025-10-03"].sort_values("hoo_year").swe_cm.tolist()


def test_mixed_pipeline_versions_still_rejected():
    rows = sequential_runs()
    rows.loc[rows.date == "2025-10-03", "pipeline_ver"] = "v1"
    with pytest.raises(en.EnsembleDataError):
        en.members_long_to_wide(rows)
