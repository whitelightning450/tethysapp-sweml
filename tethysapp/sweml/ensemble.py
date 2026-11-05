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


def build_ensemble_traces(frame, start, end, show=("median", "mean", "min", "max", "envelope"), units=None):
    """
    Returns (data, layout, summary) for a Tethys plot. Each trace is a legend entry, so the viewer can switch any
    series on or off; `show` sets which are visible initially. `units` is shown only if the caller knows them.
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
    }
    return data, layout, summary
