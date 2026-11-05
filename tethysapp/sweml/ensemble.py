"""
Plotly series for a per-grid-cell SWE ensemble: median (primary), mean, min, max and a min/max envelope.

No Django/Tethys imports. This module only shapes data it is given; it does not know where ensemble predictions come
from. Missing dates and NaN predictions stay missing (gaps) -- nothing is interpolated or filled. The envelope is the
spread between the lowest and highest member on each date; it is not a calibrated confidence or prediction interval.
"""
import math

import pandas as pd

# Column names that suggest a summary rather than an independent model run.
AGGREGATE_NAMES = {"mean", "median", "min", "max", "ensemble", "ensemble_mean", "ensemble_median", "avg", "average"}

SPREAD_NOTE = "Shaded band = min to max across contributing models (ensemble spread, not a confidence interval)."


class EnsembleDataError(ValueError):
    """The ensemble table cannot be plotted as given."""


def _clean(values):
    """Plotly-safe list: NaN becomes None so the line breaks instead of being drawn or filled."""
    return [None if (v is None or (isinstance(v, float) and math.isnan(v))) else float(v) for v in values]


CM_PER_INCH = 2.54
MEMBER_COLUMNS = ("cell_id", "date", "hoo_year", "swe_cm", "units", "run_id", "pipeline_ver")


def members_long_to_wide(rows, expected_members=12, cell_id=None):
    """
    Turn long per-member rows (the reported CHPC export schema: cell_id, date, hoo_year, swe_cm, units, run_id,
    pipeline_ver) for ONE cell into a date x member table in centimetres, plus metadata. Refuses mixed cells, units,
    runs or pipeline versions, duplicate (date, member) rows, and more members than expected -- nothing is guessed.
    """
    missing = [c for c in MEMBER_COLUMNS if c not in rows.columns]
    if missing:
        raise EnsembleDataError(f"Member table is missing columns: {', '.join(missing)}")
    if rows.empty:
        raise EnsembleDataError("Member table is empty.")
    cells = rows["cell_id"].unique()
    if len(cells) != 1 or (cell_id is not None and str(cells[0]) != str(cell_id)):
        raise EnsembleDataError("Member table must contain exactly the requested cell.")
    for col, label in (("units", "units"), ("run_id", "run ids"), ("pipeline_ver", "pipeline versions")):
        if rows[col].nunique(dropna=False) != 1:
            raise EnsembleDataError(f"Member table mixes {label}.")
    if str(rows["units"].iloc[0]).strip().lower() not in ("cm", "centimeters", "centimetres"):
        raise EnsembleDataError("Member SWE must be in centimetres.")
    if rows.duplicated(subset=["date", "hoo_year"]).any():
        raise EnsembleDataError("Duplicate (date, member) rows.")
    members = sorted(rows["hoo_year"].unique())
    if len(members) > expected_members:
        raise EnsembleDataError(f"{len(members)} members found but at most {expected_members} are expected.")
    wide = rows.pivot(index="date", columns="hoo_year", values="swe_cm")
    wide.columns = [f"HOO {y}" for y in wide.columns]
    meta = {"cell_id": str(cells[0]), "run_id": rows["run_id"].iloc[0], "pipeline_ver": rows["pipeline_ver"].iloc[0],
            "members_present": len(members), "expected_members": expected_members}
    return wide, meta


def convert_swe(frame_cm, units):
    """Explicit unit choice for plotting: 'cm' returns the data unchanged, 'inches' divides by 2.54 exactly once."""
    if units == "cm":
        return frame_cm
    if units == "inches":
        return frame_cm / CM_PER_INCH
    raise EnsembleDataError(f"Unsupported plot units '{units}'.")


def ensemble_statistics(frame, start, end):
    """
    frame: DataFrame, one row per date (index convertible to dates), one column per independent model run.
    Returns a daily DataFrame over start..end inclusive with min, mean, median, max and n_valid. Dates absent from
    the frame, and dates where every model is NaN, have n_valid 0 and NaN statistics.
    """
    if frame.shape[1] == 0:
        raise EnsembleDataError("The ensemble table has no model columns.")
    if len(set(frame.columns)) != frame.shape[1]:
        raise EnsembleDataError("Model column names must be unique.")
    aggregates = sorted(str(c) for c in frame.columns if str(c).strip().lower() in AGGREGATE_NAMES)
    if aggregates:
        raise EnsembleDataError(f"Columns look like ensemble summaries, not model runs: {', '.join(aggregates)}")
    try:
        index = pd.to_datetime(frame.index).normalize()
        numeric = frame.apply(pd.to_numeric, errors="raise")
    except (ValueError, TypeError) as e:
        raise EnsembleDataError(f"Dates or SWE values could not be parsed: {e}")
    if index.has_duplicates:
        raise EnsembleDataError("Duplicate dates in the ensemble table.")
    numeric.index = index
    days = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")
    if len(days) == 0:
        raise EnsembleDataError("End date is before start date.")
    numeric = numeric.reindex(days)  # sorts, drops out-of-range dates, adds missing days as all-NaN rows
    return pd.DataFrame({
        "min": numeric.min(axis=1, skipna=True),
        "mean": numeric.mean(axis=1, skipna=True),
        "median": numeric.median(axis=1, skipna=True),
        "max": numeric.max(axis=1, skipna=True),
        "n_valid": numeric.count(axis=1),
    })


def build_ensemble_traces(frame, start, end, show=("median", "mean", "min", "max", "envelope"), units=None,
                          expected_members=None):
    """
    Returns (data, layout, summary) for a Tethys plot. Each trace is a legend entry, so the viewer can switch any
    series on or off; `show` sets which are visible initially. `units` is shown only if the caller knows them.
    With `expected_members`, dates having some but fewer members are flagged as incomplete (markers + summary); they
    are plotted from the members that exist, never filled.
    """
    stats = ensemble_statistics(frame, start, end)
    n_models = frame.shape[1]
    dates = [d.strftime("%Y-%m-%d") for d in stats.index]
    counts = [int(n) for n in stats["n_valid"]]
    hover = "%{x|%Y-%m-%d}<br>%{y:.3f}<br>valid models: %{customdata} of " + str(n_models) + "<extra>%{fullData.name}</extra>"

    def trace(name, column, visible, **extra):
        t = {"name": name, "mode": "lines", "x": dates, "y": _clean(stats[column]), "customdata": counts,
             "hovertemplate": hover, "connectgaps": False, "visible": True if visible else "legendonly"}
        t.update(extra)
        return t

    envelope = "envelope" in show
    data = [
        # invisible upper bound; the lower bound fills up to it
        trace("Max", "max", "max" in show or envelope, line={"width": 1 if "max" in show else 0, "color": "#c0392b"},
              legendgroup="envelope"),
        trace("Min/max envelope", "min", envelope, line={"width": 0, "color": "rgba(52,152,219,0)"},
              fill="tonexty", fillcolor="rgba(52,152,219,0.25)", legendgroup="envelope", hoverinfo="skip",
              hovertemplate=None),
        trace("Min", "min", "min" in show, line={"width": 1, "color": "#2e86c1"}),
        trace("Mean", "mean", "mean" in show, line={"width": 2, "color": "#7d3c98", "dash": "dot"}),
        trace("Median", "median", "median" in show, line={"width": 3, "color": "#1b2631"}),
    ]
    # The "Max" trace only feeds the envelope when its own line is off; keep it visible so the fill has a bound.
    if not ("max" in show) and envelope:
        data[0]["showlegend"] = False

    incomplete = [] if not expected_members else [
        i for i, c in enumerate(counts) if 0 < c < expected_members]
    if incomplete:
        data.append({"name": f"Incomplete ensemble (fewer than {expected_members} models)", "mode": "markers",
                     "x": [dates[i] for i in incomplete], "y": _clean(stats["median"].iloc[incomplete]),
                     "customdata": [counts[i] for i in incomplete], "hovertemplate": hover,
                     "marker": {"symbol": "x", "size": 7, "color": "#d35400"}})

    layout = {
        "yaxis": {"title": f"SWE ({units})" if units else "SWE (units not confirmed)"},
        "xaxis": {"title": "Date", "range": [dates[0], dates[-1]]},
        "legend": {"orientation": "h"},
        "annotations": [{"text": f"{n_models} models; {SPREAD_NOTE}", "xref": "paper", "yref": "paper",
                         "x": 0, "y": -0.25, "showarrow": False, "font": {"size": 10}}],
    }
    with_data = [c for c in counts if c > 0]
    summary = {
        "n_models": n_models,
        "n_days": len(dates),
        "days_with_any_model": len(with_data),
        "days_with_all_models": sum(1 for c in counts if c == n_models),
        "missing_days": [d for d, c in zip(dates, counts) if c == 0],
        "incomplete_days": [dates[i] for i in incomplete],
    }
    return data, layout, summary
