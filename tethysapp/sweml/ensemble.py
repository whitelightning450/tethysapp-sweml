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
# A shaded band would be drawn straight across a sampled date that has no prediction, so sparse series use per-date bars.
SPREAD_NOTE_SAMPLED = "Vertical bars = min to max across contributing models on each available date (ensemble spread, not a confidence interval)."


class EnsembleDataError(ValueError):
    """The ensemble table cannot be plotted as given."""


def _clean(values):
    """Plotly-safe list: NaN becomes None so the line breaks instead of being drawn or filled."""
    return [None if (v is None or (isinstance(v, float) and math.isnan(v))) else float(v) for v in values]


CM_PER_INCH = 2.54
MEMBER_COLUMNS = ("cell_id", "date", "hoo_year", "swe_cm", "units", "run_id", "pipeline_ver")


def _wrap(text, width):
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + [line] if line else lines


def stack_notes(layout, extra=()):
    """One wrapped note block under the legend, with room for it (separate paper-fraction notes overlapped and clipped)."""
    texts = [a["text"] for a in layout["annotations"]] + list(extra)
    layout["annotations"] = [{"text": "<br>".join(line for t in texts for line in _wrap(t, 135)), "xref": "paper",
                              "yref": "paper", "x": 0, "y": -0.36, "yanchor": "top", "xanchor": "left", "align": "left",
                              "showarrow": False, "font": {"size": 11}}]
    layout.update(height=620, margin={"b": 215}, legend={"orientation": "h", "y": -0.2, "yanchor": "top"})


def members_long_to_wide(rows, expected_members=12, cell_id=None):
    """
    Turn long per-member rows (the reported CHPC export schema: cell_id, date, hoo_year, swe_cm, units, run_id,
    pipeline_ver) for ONE cell into a date x member table in centimetres, plus metadata. Refuses mixed cells, units,
    a date with conflicting run ids, mixed pipeline versions, duplicate (date, member) rows, and more members than expected -- nothing is guessed.
    """
    missing = [c for c in MEMBER_COLUMNS if c not in rows.columns]
    if missing:
        raise EnsembleDataError(f"Member table is missing columns: {', '.join(missing)}")
    if rows.empty:
        raise EnsembleDataError("Member table is empty.")
    cells = rows["cell_id"].unique()
    if len(cells) != 1 or (cell_id is not None and str(cells[0]) != str(cell_id)):
        raise EnsembleDataError("Member table must contain exactly the requested cell.")
    for col, label in (("units", "units"), ("pipeline_ver", "pipeline versions")):
        if rows[col].nunique(dropna=False) != 1:
            raise EnsembleDataError(f"Member table mixes {label}.")
    # Consecutive pipeline runs may cover different dates, but every member of one date must share one run.
    if (rows.groupby("date")["run_id"].nunique(dropna=False) != 1).any():
        raise EnsembleDataError("Member table has conflicting run ids within a date.")
    if str(rows["units"].iloc[0]).strip().lower() not in ("cm", "centimeters", "centimetres"):
        raise EnsembleDataError("Member SWE must be in centimetres.")
    if rows.duplicated(subset=["date", "hoo_year"]).any():
        raise EnsembleDataError("Duplicate (date, member) rows.")
    members = sorted(rows["hoo_year"].unique())
    if len(members) > expected_members:
        raise EnsembleDataError(f"{len(members)} members found but at most {expected_members} are expected.")
    wide = rows.pivot(index="date", columns="hoo_year", values="swe_cm")
    wide.columns = [f"HOO {y}" for y in wide.columns]
    by_run = rows.groupby("run_id")["date"].agg(first_date="min", last_date="max", n_dates="nunique")
    runs = [{"run_id": r, **row._asdict()} for r, row in zip(by_run.index, by_run.itertuples(index=False))]
    runs.sort(key=lambda r: r["first_date"])
    meta = {"cell_id": str(cells[0]), "runs": runs, "pipeline_ver": rows["pipeline_ver"].iloc[0],
            "members_present": len(members), "expected_members": expected_members}
    return wide, meta


def convert_swe(frame_cm, units):
    """Explicit unit choice for plotting: 'cm' returns the data unchanged, 'inches' divides by 2.54 exactly once."""
    if units == "cm":
        return frame_cm
    if units == "inches":
        return frame_cm / CM_PER_INCH
    raise EnsembleDataError(f"Unsupported plot units '{units}'.")


def ensemble_statistics(frame, start, end, schedule=None):
    """
    frame: DataFrame, one row per date (index convertible to dates), one column per independent model run.
    Returns a daily DataFrame over start..end inclusive with min, mean, median, max and n_valid. Dates absent from
    the frame, and dates where every model is NaN, have n_valid 0 and NaN statistics.
    With `schedule` (a list of planned sampling dates) the rows are exactly those dates instead of every day, so a
    sparsely sampled series is never padded with invented daily gaps; dates in the frame outside the schedule are an error.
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
    if schedule is not None:
        days = pd.DatetimeIndex(pd.to_datetime(list(schedule))).normalize().sort_values()
        if len(days) == 0 or days.has_duplicates:
            raise EnsembleDataError("The sampling schedule must be non-empty with unique dates.")
        if not index.isin(days).all():
            raise EnsembleDataError("The ensemble table has dates outside the sampling schedule.")
    else:
        days = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")
        if len(days) == 0:
            raise EnsembleDataError("End date is before start date.")
    numeric = numeric.reindex(days)  # sorts, drops out-of-range dates, adds missing days as all-NaN rows
    numeric = numeric.replace([math.inf, -math.inf], math.nan)  # an infinite prediction is missing, not a value
    return pd.DataFrame({
        "min": numeric.min(axis=1, skipna=True),
        "mean": numeric.mean(axis=1, skipna=True),
        "median": numeric.median(axis=1, skipna=True),
        "max": numeric.max(axis=1, skipna=True),
        "n_valid": numeric.count(axis=1),
    })


def build_ensemble_traces(frame, start, end, show=("median", "mean", "min", "max", "envelope"), units=None,
                          expected_members=None, schedule=None):
    """
    Returns (data, layout, summary) for a Tethys plot. Each trace is a legend entry, so the viewer can switch any
    series on or off; `show` sets which are visible initially. `units` is shown only if the caller knows them.
    With `expected_members`, dates having some but fewer members are flagged as incomplete (markers + summary); they
    are plotted from the members that exist, never filled.
    """
    stats = ensemble_statistics(frame, start, end, schedule)
    sampled = schedule is not None  # a sparse schedule: show every sampled date as a marker, never a smooth curve
    n_models = frame.shape[1]
    dates = [d.strftime("%Y-%m-%d") for d in stats.index]
    counts = [int(n) for n in stats["n_valid"]]
    hover = "%{x|%Y-%m-%d}<br>%{y:.3f}<br>valid models: %{customdata} of " + str(n_models) + "<extra>%{fullData.name}</extra>"

    def trace(name, column, visible, **extra):
        t = {"name": name, "mode": "lines+markers" if sampled else "lines", "x": dates, "y": _clean(stats[column]), "customdata": counts,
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
    if sampled:
        # no fill: it would bridge a sampled date with no prediction. Show each available date's min-max as a bar instead.
        data = [t for t in data if t["name"] != "Min/max envelope"]
        data[0]["showlegend"] = True
        med, lo, hi = stats["median"], stats["min"], stats["max"]
        data.append({"name": "Min-max range (each available date)", "mode": "markers", "x": dates, "y": _clean(med),
                     "customdata": counts, "hoverinfo": "skip", "marker": {"size": 1, "color": "rgba(52,152,219,0.9)"},
                     "error_y": {"type": "data", "symmetric": False, "color": "rgba(52,152,219,0.9)", "thickness": 3,
                                 "width": 8, "array": _clean(hi - med), "arrayminus": _clean(med - lo)}})

    incomplete = [] if not expected_members else [
        i for i, c in enumerate(counts) if 0 < c < expected_members]
    if incomplete:
        data.append({"name": f"Incomplete ensemble (fewer than {expected_members} models)", "mode": "markers",
                     "x": [dates[i] for i in incomplete], "y": _clean(stats["median"].iloc[incomplete]),
                     "customdata": [counts[i] for i in incomplete], "hovertemplate": hover,
                     "marker": {"symbol": "x", "size": 7, "color": "#d35400"}})

    layout = {
        "yaxis": {"title": f"SWE ({units})" if units else "SWE (units not confirmed)"},
        "xaxis": ({"title": "Sampled date", "tickvals": dates, "tickformat": "%b %d, %Y",
                   "range": [(stats.index[0] - pd.DateOffset(days=2)).strftime("%Y-%m-%d"),
                             (stats.index[-1] + pd.DateOffset(days=2)).strftime("%Y-%m-%d")]}
                  if sampled else {"title": "Date", "range": [dates[0], dates[-1]]}),
        "legend": {"orientation": "h"},
        "annotations": [{"text": f"{n_models} models; {SPREAD_NOTE_SAMPLED if sampled else SPREAD_NOTE}", "xref": "paper", "yref": "paper",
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
