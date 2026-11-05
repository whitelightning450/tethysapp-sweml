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
