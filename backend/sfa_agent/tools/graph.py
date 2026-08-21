_TRUE_STRINGS = {"true", "yes", "1", "y", "on"}
_FALSE_STRINGS = {"false", "no", "0", "n", "off"}

_CURRENCY_COLUMN_MARKERS = (
    "revenue", "income", "profit", "loss", "cost", "expense", "expenditure",
    "sales", "price", "amount", "budget", "cash", "debt", "asset", "liabilit",
    "equity", "investment", "valuation", "market_cap", "payroll", "fee",
    "turnover", "ebitda", "ebit", "cashflow", "cash_flow", "capex", "opex",
    "spend", "spending", "arpu", "aov", "usd", "eur", "gbp", "aud", "cad",
    "jpy", "chf", "inr", "cny", "mxn",
)

_PERCENT_COLUMN_MARKERS = (
    "percent", "percentage", "pct", "margin", "ratio", "rate", "growth",
    "yield", "roi", "roa", "roe", "cagr", "share", "concentration",
    "occupancy", "utilization", "coverage", "churn", "retention",
    "conversion",
)

from datetime import datetime
import re

from .math import _resolve_prior
from api.constants import GraphType, MetricFormat
from ..constants import (
    AXES_TYPES, PIE_LIKE, COMPARISON, OHLC_TYPES, SIZE_TYPES,
    BINNED_TYPES, GROUPED_TYPES, MATRIX_TYPES, FLOATING_TYPES,
)

# Comparison intent detected in a chart's title/description. A chart whose text
# says "X vs Y" must show both X and Y — never a single series.
_COMPARISON_RE = re.compile(
    r"\b(?:vs\.?|versus|compare[sd]?|comparing|comparison)\b", re.IGNORECASE
)


def _is_query_source(prov) -> bool:
    """True if a prior result's provenance points at a directly chartable,
    re-runnable query result (run_sql against a connected database).

    Pinned-graph priors carry no provenance at all and stay allowed. Derived
    results (calculate / financial_ratios / live market & financials data)
    carry provenance without tent_id+sql, so they are not re-runnable and are
    rejected — a chart built from them could never be re-materialized from the
    source query.
    """
    if not prov:
        return True
    if isinstance(prov, list):
        prov = prov[0] if prov else None
    if not isinstance(prov, dict):
        return True
    return prov.get("tent_id") is not None and prov.get("sql") is not None


def _derived_source_error() -> dict:
    """The corrective error for make_chart called on a derived (non-query) result."""
    return {
        "error": (
            "Cannot chart this result: make_chart builds charts from raw "
            "run_sql query results only, and this source is a derived result "
            "(calculate / financial_ratios / live market or financials data). "
            "Re-call make_chart with source_query_index pointing at the run_sql "
            "result directly, or re-run the query first."
        )
    }


def _flatten_mongo_rows(prior_results: list[dict]) -> list[dict]:
    """Promote nested ``_id`` group keys (Mongo aggregates) to top-level fields.

    A Mongo ``$group`` pipeline returns rows shaped like ``{"_id": {"year":
    2023, "month": 12}, "revenue": ...}`` — the grouped keys are buried under
    ``_id``, so the result exposes columns ``['_id', 'revenue']`` instead of
    ``['year', 'month', 'revenue']``. Charts that name those keys via
    x_columns/y_column can never resolve them (the "cannot resolve to distinct
    prior results with columns [...]" error). Flatten each row's ``_id`` dict
    into the row itself so chart engines see the grouped keys as real columns.
    Returns a new list; rows without a dict ``_id`` pass through untouched.
    """
    flattened: list[dict] = []
    for prior in prior_results:
        if not prior or "error" in prior:
            flattened.append(prior)
            continue
        raw = prior.get("data") or []
        changed = False
        rows: list[dict] = []
        for row in raw:
            if isinstance(row, dict) and isinstance(row.get("_id"), dict):
                merged = dict(row)
                nested = merged.pop("_id")
                for key, value in nested.items():
                    if key not in merged:
                        merged[key] = value
                rows.append(merged)
                changed = True
            else:
                rows.append(row)
        if not changed:
            flattened.append(prior)
            continue
        columns = list(prior.get("columns") or [])
        if "_id" in columns:
            columns = [c for c in columns if c != "_id"]
        for key in raw[0]["_id"].keys():
            if key not in columns:
                columns.append(key)
        entry = dict(prior)
        entry["data"] = rows
        entry["columns"] = columns
        flattened.append(entry)
    return flattened


def _source_identity(prior: dict | None) -> str | None:
    """Human-readable identity of a source result (e.g. "AAPL") when it has one.

    Market/financials results carry ticker/source at the top level and inside
    their provenance dict; plain SQL results carry the connected tent's display
    name as ``source_label`` in their provenance. Returns None when the source
    is anonymous (the caller falls back to "source <index>").
    """
    if not prior:
        return None
    prov = prior.get("provenance") or {}
    for key in ("ticker", "source"):
        value = prior.get(key) or prov.get(key)
        if value:
            return str(value)
    label = prov.get("source_label")
    return str(label) if label else None


def _series_label(identity: str | None, column: str) -> str:
    """Series label for a chart built from a single source. The source identity
    is prefixed (e.g. "AAPL · close") so the user and the model can tell which
    ticker/table a series came from; anonymous SQL sources stay bare."""
    return f"{identity} · {column}" if identity else column


def _parse_date_label(label: object) -> datetime | None:
    """Parse a chart x label as a date when it is date-like, else None."""
    s = str(label).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y-%m",
        "%Y/%m",
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%Y",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _chronological_order(labels: list[str]) -> list[int] | None:
    """Ascending index order for date-like labels, or None when the labels are
    not dates (or already ascending). Never reorders categorical labels."""
    if len(labels) < 2:
        return None
    parsed = [_parse_date_label(lbl) for lbl in labels]
    if any(p is None for p in parsed):
        return None
    order = sorted(range(len(labels)), key=lambda i: parsed[i])
    if order == list(range(len(labels))):
        return None
    return order


def _merge_sources(
    prior_results: list[dict],
    indices: list[int],
    required_columns: list[str],
    cols: list[str],
    y2_columns: list[str] | None,
    x_columns: list[str] | None,
    x_column: str,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Overlay multiple source results into one chart (one series per source).

    Builds the union of x labels across sources and emits a dataset per
    (source, column) so comparisons like "AAPL vs GOOGL" actually show both
    series (a prior run emitted only the GOOGL dataset). Missing points use
    null so the client breaks the line instead of dipping to zero.

    Each requested index resolves to a DISTINCT prior result: once an index is
    claimed by a source, later indices fall back past it, so two wrong indices
    can never collapse onto the same result and emit two identical series (the
    "AAPL vs AAPL" bug). When a requested index cannot resolve to an unused
    result with the chart's columns, an actionable error lists the available
    indices instead of silently charting.

    Returns ((labels, datasets, axis_labels), resolved_indices, None) on success
    where resolved_indices lists the ACTUAL prior-result positions each requested
    index resolved to (after _resolve_prior's column-match fallback), or
    (None, None, error) when any source is unresolvable or empty. Callers must
    report resolved_indices (not the raw ``indices``) so persisted provenance /
    re-materialization source queries point at the results the chart was really
    built from.
    """
    sources: list[tuple[int, dict]] = []
    claimed: set[int] = set()
    for i in indices:
        p, resolved = _resolve_prior(prior_results, i, required_columns, exclude_indices=claimed)
        if p is None or "error" in p or not (p.get("data") or []):
            available = ", ".join(
                f"{j}: {p2.get('columns', [])}"
                for j, p2 in enumerate(prior_results)
                if "error" not in p2 and j not in claimed
            ) or "none"
            return None, None, (
                f"Cannot chart: source_query_indices {indices} could not be resolved to "
                f"distinct prior results with columns {required_columns}. Index {i} "
                f"points at a failed or empty result, a result missing those columns, or "
                f"a result already used by another requested index. Available prior "
                f"results (index: columns) — pass the correct distinct indices: {available}."
            )
        claimed.add(resolved)
        sources.append((resolved, p))

    y2_set = set(c for c in (y2_columns or []) if c)
    x_fields = x_columns or [x_column]

    all_labels: list[str] = []
    seen: set[str] = set()
    per_source: list[tuple[int, dict[str, dict[str, object]]]] = []
    for resolved, p in sources:
        rows: dict[str, dict[str, object]] = {}
        for row in p.get("data") or []:
            lbl = " / ".join(str(row.get(c, "")) for c in x_fields)
            entry = rows.setdefault(lbl, {})
            for col in cols:
                entry[col] = row.get(col, 0)
        per_source.append((resolved, rows))
        for lbl in rows:
            if lbl not in seen:
                seen.add(lbl)
                all_labels.append(lbl)

    order = _chronological_order(all_labels)
    if order is not None:
        all_labels = [all_labels[i] for i in order]

    single_col = len(cols) == 1
    datasets: list[dict] = []
    for resolved, rows in per_source:
        source_name = _source_identity(prior_results[resolved]) or f"source {resolved}"
        for col in cols:
            datasets.append({
                "label": source_name if single_col else f"{source_name} · {col}",
                "axis": "y2" if col in y2_set else "y",
                "values": [rows.get(lbl, {}).get(col) for lbl in all_labels],
            })

    axis_labels: dict = {
        "x": x_label or (" / ".join(x_columns) if x_columns else x_column),
        "y": y_label or (cols[0] if len(cols) == 1 else " | ".join(cols)),
    }
    if y2_set:
        axis_labels["y2"] = " | ".join(sorted(y2_set))

    return (all_labels, datasets, axis_labels), [resolved for resolved, _ in sources], None


def _infer_value_format(column: str) -> str | None:
    """Pick a default axis number format from a column name when the caller did
    not specify one. Percent markers win over currency markers so a column like
    `income_tax_rate` formats as percent, not as currency (`tax_expense`
    still hits currency via 'expense'). Money wins over date markers so
    `monthly_revenue` stays currency. Date/time names format as dates;
    count/quantity names as plain numbers. Case-insensitive substring match."""
    if not column:
        return None
    lowered = column.lower()
    for marker in _PERCENT_COLUMN_MARKERS:
        if marker in lowered:
            return MetricFormat.PERCENT
    for marker in _CURRENCY_COLUMN_MARKERS:
        if marker in lowered:
            return MetricFormat.CURRENCY
    for marker in ("date", "time"):
        if marker in lowered:
            return MetricFormat.DATE
    for marker in ("count", "total", "qty", "quantity"):
        if marker in lowered:
            return MetricFormat.NUMBER
    return None


def _format_number(n: float) -> str:
    """Plain thousand-separated number for bin/axis labels."""
    return f"{n:,.2f}" if n != int(n) else f"{int(n):,}"


def _percentile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolation percentile (numpy.quantile semantics) on sorted data."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    frac = pos - lo
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def _coerce_bool(value, default: bool = False) -> bool:
    """Qwen emits boolean fields as strings; coerce at the tool boundary so the
    rest of the code always sees a real bool (Error #3)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
    return default


def _available_columns(prior: dict) -> list[str]:
    columns = prior.get("columns")
    if columns:
        return list(columns)
    raw = prior.get("data") or []
    if raw and isinstance(raw[0], dict):
        return list(raw[0].keys())
    return []


def _missing_columns(prior: dict, required: list[str]) -> list[str]:
    """Columns required by the requested chart that are absent from the source
    result. Prevents silently charting zeros/wrong labels (B-L15)."""
    available = _available_columns(prior)
    return [c for c in required if not c or c not in available]


def _chart_required_columns(
    chart_type: str,
    x_column: str,
    y_column: str,
    label_column: str,
    value_column: str,
    value_columns: list[str] | None = None,
    x_columns: list[str] | None = None,
    ohlc_columns: list[str] | None = None,
    size_column: str = "",
) -> list[str]:
    """Columns the chart needs from its source result, per chart type."""
    if chart_type in OHLC_TYPES:
        return [c for c in (ohlc_columns or []) if c]
    if chart_type in SIZE_TYPES:
        return [c for c in [x_column, y_column, size_column] if c]
    if chart_type in BINNED_TYPES:
        return [value_column] if value_column else []
    if chart_type in GROUPED_TYPES:
        return [c for c in [label_column, value_column] if c]
    if chart_type in MATRIX_TYPES:
        cols = [c for c in (value_columns or []) if c]
        return [c for c in [x_column] + cols if c]
    if chart_type in FLOATING_TYPES:
        return [c for c in [x_column, value_column or y_column] if c]
    if chart_type in AXES_TYPES:
        cols = [c for c in (value_columns or []) if c]
        if not cols:
            cols = [y_column] if y_column else []
        # x_columns (compound labels like "year / quarter") only apply to the
        # category axes — scatter keeps its single numeric x_column.
        x_req = (x_columns or []) if chart_type != "scatter" else []
        return [c for c in [x_column] + x_req + cols if c]
    if chart_type in PIE_LIKE:
        return [c for c in [label_column, value_column] if c]
    return []


# ── Per-type transforms (candlestick / bubble / histogram / box / heatmap /
#    waterfall). Each returns ((labels, datasets, axis_labels) or None, error)
#    so the caller can short-circuit with an actionable message. ──────────────


def _build_candlestick(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    x_column: str,
    ohlc_columns: list[str] | None,
    value_columns: list[str] | None,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """OHLC bars from open/high/low/close columns, optional volume on a second
    axis. Points use {x: index, o, h, l, c} so the client's candlestick
    renderer can place them on the (linear) x scale next to the category
    labels."""
    ohlc = [c for c in (ohlc_columns or []) if c]
    if len(ohlc) < 4:
        return None, (
            "Cannot chart: candlestick requires ohlc_columns=[open, high, low, "
            f"close] (got {ohlc})."
        )
    missing = _missing_columns(prior, ohlc)
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    if not x_column:
        return None, "Cannot chart: x_column is required for candlestick."
    labels = [str(row.get(x_column, "")) for row in raw]
    points = [
        {
            "x": i,
            "o": row.get(ohlc[0], 0),
            "h": row.get(ohlc[1], 0),
            "l": row.get(ohlc[2], 0),
            "c": row.get(ohlc[3], 0),
        }
        for i, row in enumerate(raw)
    ]
    datasets = [{
        "label": _series_label(identity, " / ".join(ohlc)),
        "type": "candlestick",
        "values": points,
    }]
    axis_labels = {"x": x_label or x_column, "y": y_label or "Price"}
    volume = [c for c in (value_columns or []) if c]
    if volume:
        vol = volume[0]
        if not _missing_columns(prior, [vol]):
            datasets.append({
                "label": _series_label(identity, vol),
                "type": "bar",
                "axis": "y2",
                "values": [{"x": i, "y": row.get(vol, 0)} for i, row in enumerate(raw)],
            })
            axis_labels["y2"] = vol
    return (labels, datasets, axis_labels), None


def _build_bubble(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    x_column: str,
    y_column: str,
    size_column: str,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Bubble points at (x_column, y_column) with the bubble radius driven by
    size_column (scaled to a 4–32 px range)."""
    if not (x_column and y_column):
        return None, "Cannot chart: bubble requires x_column and y_column."
    if not size_column:
        return None, "Cannot chart: bubble requires size_column (the metric that controls the bubble radius)."
    missing = _missing_columns(prior, [x_column, y_column, size_column])
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    sizes: list[float] = []
    for row in raw:
        try:
            sizes.append(abs(float(row.get(size_column, 0))))
        except (TypeError, ValueError):
            sizes.append(0.0)
    lo, hi = (min(sizes), max(sizes)) if sizes else (0.0, 0.0)
    span = hi - lo

    def radius(sz: float) -> float:
        if span == 0:
            return 8
        return 4 + (sz - lo) / span * 28

    points = [
        {"x": row.get(x_column, 0), "y": row.get(y_column, 0), "r": radius(sz)}
        for row, sz in zip(raw, sizes)
    ]
    datasets = [{"label": _series_label(identity, y_column), "values": points}]
    axis_labels = {"x": x_label or x_column, "y": y_label or y_column}
    return ([], datasets, axis_labels), None


def _build_histogram(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    value_column: str,
    bins: int,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Equal-width histogram of value_column into `bins` buckets. The result is
    a bar-shaped payload: labels are the bin ranges, values are the counts."""
    if not value_column:
        return None, "Cannot chart: histogram requires value_column."
    missing = _missing_columns(prior, [value_column])
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    values: list[float] = []
    for row in raw:
        v = row.get(value_column)
        if v is None or v == "":
            continue
        try:
            values.append(float(v))
        except (TypeError, ValueError):
            continue
    if not values:
        return None, f"Cannot chart: no numeric values in column '{value_column}' for a histogram."
    n_bins = max(1, int(bins or 10))
    lo, hi = min(values), max(values)
    if hi == lo:
        labels = [str(lo)]
        counts = [len(values)]
    else:
        width = (hi - lo) / n_bins
        edges = [lo + i * width for i in range(n_bins + 1)]
        labels = []
        counts = []
        for i in range(n_bins):
            start, end = edges[i], edges[i + 1]
            if i == n_bins - 1:
                count = sum(1 for v in values if start <= v <= end)
            else:
                count = sum(1 for v in values if start <= v < end)
            counts.append(count)
            labels.append(f"{_format_number(start)}–{_format_number(end)}")
    datasets = [{"label": _series_label(identity, value_column), "values": counts}]
    axis_labels = {"x": x_label or value_column, "y": y_label or "Count"}
    return (labels, datasets, axis_labels), None


def _build_box(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    label_column: str,
    value_column: str,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Five-number summary (box-and-whisker) of value_column per label_column
    group. Items carry min/q1/median/q3/max/mean/outliers for the client's
    boxplot renderer."""
    if not (label_column and value_column):
        return None, "Cannot chart: box requires label_column and value_column."
    missing = _missing_columns(prior, [label_column, value_column])
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    groups: dict[str, list[float]] = {}
    for row in raw:
        v = row.get(value_column)
        if v is None or v == "":
            continue
        try:
            groups.setdefault(str(row.get(label_column, "")), []).append(float(v))
        except (TypeError, ValueError):
            continue
    if not groups:
        return None, f"Cannot chart: no numeric values in column '{value_column}' to group."
    labels = []
    stats = []
    for key in groups:
        g = sorted(groups[key])
        q1 = _percentile(g, 0.25)
        med = _percentile(g, 0.5)
        q3 = _percentile(g, 0.75)
        iqr = q3 - q1
        lo_f = q1 - 1.5 * iqr
        hi_f = q3 + 1.5 * iqr
        outliers = [x for x in g if x < lo_f or x > hi_f]
        whisker_lo = min(x for x in g if x >= lo_f)
        whisker_hi = max(x for x in g if x <= hi_f)
        labels.append(key)
        stats.append({
            "min": whisker_lo,
            "q1": q1,
            "median": med,
            "q3": q3,
            "max": whisker_hi,
            "mean": sum(g) / len(g),
            "outliers": outliers,
        })
    datasets = [{"label": _series_label(identity, value_column), "values": stats}]
    axis_labels = {"x": x_label or label_column, "y": y_label or value_column}
    return (labels, datasets, axis_labels), None


def _build_heatmap(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    x_column: str,
    value_columns: list[str] | None,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Matrix heatmap: x_column names the columns, each value_column becomes one
    matrix row. Cells are {x: column index, y: row index, v: value}."""
    cols = [c for c in (value_columns or []) if c]
    if not x_column:
        return None, "Cannot chart: heatmap requires x_column."
    if not cols:
        return None, "Cannot chart: heatmap requires value_columns (one series per matrix row)."
    missing = _missing_columns(prior, [x_column] + cols)
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    labels = [str(row.get(x_column, "")) for row in raw]
    points = []
    for j, col in enumerate(cols):
        for i, row in enumerate(raw):
            points.append({"x": i, "y": j, "v": row.get(col, 0), "col": col})
    datasets = [{"label": _series_label(identity, x_column), "values": points}]
    axis_labels = {
        "x": x_label or x_column,
        "y": y_label or " | ".join(cols),
        "y_labels": cols,
    }
    return (labels, datasets, axis_labels), None


def _build_waterfall(
    prior: dict,
    raw: list[dict],
    identity: str | None,
    x_column: str,
    value_column: str,
    x_label: str,
    y_label: str,
) -> tuple[tuple[list[str], list[dict], dict] | None, str | None]:
    """Running-total waterfall. Every category is a floating bar [before, after]
    so the client can draw each step as a bridge from the previous total; a
    final 'Total' bar spans 0 → net."""
    if not (x_column and value_column):
        return None, "Cannot chart: waterfall requires x_column and a value_column (or y_column)."
    missing = _missing_columns(prior, [x_column, value_column])
    if missing:
        return None, (
            f"Cannot chart: column(s) not found in the source result — "
            f"missing {', '.join(missing)}. "
            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
        )
    labels = []
    points: list[list[float]] = []
    running = 0.0
    for row in raw:
        v = row.get(value_column, 0)
        try:
            v = float(v) if v is not None and v != "" else 0.0
        except (TypeError, ValueError):
            v = 0.0
        start = running
        running += v
        labels.append(str(row.get(x_column, "")))
        points.append([start, running])
    labels.append("Total")
    points.append([0, running])
    datasets = [{"label": _series_label(identity, value_column), "values": points}]
    axis_labels = {"x": x_label or x_column, "y": y_label or value_column}
    return (labels, datasets, axis_labels), None


def execute_graph(
    prior_results: list[dict],
    source_query_index: int = 0,
    chart_type: str = "bar",
    title: str = "",
    x_column: str = "",
    y_column: str = "",
    x_columns: list[str] | None = None,
    x_label: str = "",
    y_label: str = "",
    label_column: str = "",
    value_column: str = "",
    value_columns: list[str] | None = None,
    y2_columns: list[str] | None = None,
    source_query_indices: list[int] | None = None,
    x2_column: str = "",
    x2_every_n: int = 0,
    x_every_n: int = 0,
    x_format: str = "",
    y_format: str = "",
    y2_format: str = "",
    x2_format: str = "",
    description: str = "",
    show_points: bool = False,
    smooth: bool = False,
    fill_area: bool = False,
    stacked: bool = False,
    horizontal: bool = False,
    show_donut: bool = False,
    ohlc_columns: list[str] | None = None,
    size_column: str = "",
    bins: int = 0,
    signed: bool = False,
    currency_code: str = "",
    unit: str = "",
) -> dict:
    """Build a Chart.js-ready payload from a prior run_sql result.

    Supported chart_type values: bar, line, area, scatter, pie, doughnut,
    candlestick, bubble, histogram, box, heatmap, waterfall.

    Per-type required inputs:
      bar/line/area/scatter   x_column + y_column (or value_columns[])
      pie/doughnut            label_column + value_column
                             **LIMIT: ≤15 distinct labels only.**
                             If label_column has more than 15 unique values,
                             use a horizontal bar chart instead — pie/doughnut
                             with many slices is unreadable and slow.
      candlestick             x_column + ohlc_columns=[open, high, low, close]
                              (value_columns[] optionally adds volume on y2)
      bubble                  x_column + y_column + size_column
      histogram               value_column (bins for the bucket count)
      box                     label_column + value_column
      heatmap                 x_column + value_columns[] (one row per column)
      waterfall               x_column + value_column (or y_column)

    All types accept title, description, x_label, y_label. y_format/y2_format
    may be 'currency', 'percent', 'number', 'compact', 'date', or 'text'.
    signed/currency_code/unit refine the value-axis formats (e.g. signed=true
    shows +/-, currency_code='EUR' switches the symbol, unit appends a suffix).

    Returns a dict with: labels, datasets, axis_labels, options (includes
    'formats'), provenance, and either 'graph_id' or (for errors) 'error'.
    """
    show_points = _coerce_bool(show_points, False)
    smooth = _coerce_bool(smooth, False)
    fill_area = _coerce_bool(fill_area, False)
    stacked = _coerce_bool(stacked, False)
    horizontal = _coerce_bool(horizontal, False)
    show_donut = _coerce_bool(show_donut, False)
    signed = _coerce_bool(signed, False)
    try:
        bins = max(0, int(bins or 0))
    except (TypeError, ValueError):
        bins = 0

    if not prior_results:
        return {"error": "No prior results to chart from."}

    # Mongo aggregation pipelines group into a nested ``_id`` dict. Promote its
    # keys to real columns (e.g. year/month) so the column resolution below —
    # _resolve_prior for single-source charts and _merge_sources for overlays —
    # can match x_columns/y_column against them.
    prior_results = _flatten_mongo_rows(prior_results)

    # Resolve the source result by column match: prefer the requested index,
    # but fall back to any earlier result that has the chart's columns (mirror
    # of execute_math's _resolve_prior). Without this, a model that passes the
    # wrong index gets a hard error and re-burns tokens on the same mistake.
    required_columns = _chart_required_columns(
        chart_type, x_column, y_column, label_column, value_column,
        value_columns, x_columns, ohlc_columns, size_column,
    )
    prior, prior_index = _resolve_prior(prior_results, source_query_index, required_columns)

    if prior is None:
        available = ", ".join(
            str(i) + ":" + str(p.get("columns", []))
            for i, p in enumerate(prior_results)
            if "error" not in p
        ) or "none"
        return {
            "error": (
                f"source_query_index {source_query_index} not found and no prior "
                f"result contains columns {required_columns}. Available: {available}"
            )
        }

    if "error" in prior:
        return {"error": f"Cannot chart: source query {source_query_index} failed: {prior['error']}"}

    raw = prior.get("data", [])
    if not raw:
        return {"error": "Prior query returned no data — nothing to chart."}

    if chart_type not in GraphType.values_list():
        return {
            "error": (
                f"Unsupported chart type: {chart_type}. Supported types: "
                f"{', '.join(GraphType.values_list())}."
            )
        }

    multi = source_query_indices or []
    if not isinstance(multi, list):
        multi = [multi] if isinstance(multi, int) else []
    if multi and len(multi) < 2:
        return {
            "error": (
                "source_query_indices must list at least 2 source indices to "
                "overlay a comparison (got "
                + ", ".join(str(i) for i in multi)
                + "). Pass the indices of every source to compare, e.g. "
                "source_query_indices=[0, 1]."
            )
        }

    # Charts must be built from raw query results only. Derived results
    # (calculate / financial_ratios / live market & financials data) carry no
    # re-runnable SQL, so a chart from them could never be re-materialized from
    # the source query. Gate every resolved source — the primary (after the
    # column-match fallback above) plus any comparison sources.
    for idx in (multi or [prior_index]):
        if 0 <= idx < len(prior_results) and not _is_query_source(
            prior_results[idx].get("provenance")
        ):
            return _derived_source_error()

    # A chart whose title/description says "X vs Y" must show every side of the
    # comparison — never silently ship a single series (charts 118/119).
    comparison_intent = bool(
        _COMPARISON_RE.search(title or "") or _COMPARISON_RE.search(description or "")
    )
    if comparison_intent and len(multi) > 1 and chart_type == "scatter":
        return {
            "error": (
                "Comparison charts ('vs' in the title/description) cannot be "
                "scatter — overlaying multiple sources is only supported for "
                "line, bar, or area. Re-call make_chart with chart_type='line' "
                "(or bar/area) and source_query_indices=[...]."
            )
        }

    merge_out = None
    source_identity = _source_identity(prior)

    if chart_type in OHLC_TYPES:
        built = _build_candlestick(
            prior, raw, source_identity, x_column, ohlc_columns,
            value_columns, x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in SIZE_TYPES:
        built = _build_bubble(
            prior, raw, source_identity, x_column, y_column,
            size_column, x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in BINNED_TYPES:
        built = _build_histogram(
            prior, raw, source_identity, value_column or y_column, bins, x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in GROUPED_TYPES:
        built = _build_box(
            prior, raw, source_identity,
            label_column or x_column,
            value_column or y_column or (value_columns[0] if value_columns else ""),
            x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in MATRIX_TYPES:
        built = _build_heatmap(
            prior, raw, source_identity, x_column, value_columns,
            x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in FLOATING_TYPES:
        built = _build_waterfall(
            prior, raw, source_identity, x_column,
            value_column or y_column, x_label, y_label,
        )
        if built[0] is None:
            return {"error": built[1]}
        labels, datasets, axis_labels = built[0]

    elif chart_type in AXES_TYPES:
        if not (x_column or (x_columns or [])):
            return {"error": "Cannot chart: x_column is required."}
        cols = [c for c in (value_columns or []) if c]
        if not cols:
            cols = [y_column] if y_column else []
        if not cols:
            return {
                "error": (
                    "Cannot chart: a y_column (or value_columns[] for multiple "
                    "series) is required for line/bar/area/scatter charts."
                )
            }
        merge_out = None
        merge_err = None
        merge_resolved: list[int] | None = None
        if len(multi) > 1 and chart_type in COMPARISON:
            merge_out, merge_resolved, merge_err = _merge_sources(
                prior_results,
                multi,
                required_columns,
                cols,
                y2_columns,
                x_columns,
                x_column,
                x_label,
                y_label,
            )
        if merge_out is not None:
            labels, datasets, axis_labels = merge_out
            prior_index = (merge_resolved or multi)[0]
        elif merge_err is not None:
            return {"error": merge_err}
        else:
            x_required = (x_columns or []) if chart_type != "scatter" else []
            missing = _missing_columns(prior, [c for c in [x_column] + x_required + cols if c])
            if missing:
                return {
                    "error": (
                        "Cannot chart: column(s) not found in the source result — "
                        f"missing {', '.join(missing)}. "
                        f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                    )
                }
            y2_set = set(c for c in (y2_columns or []) if c) if chart_type != "scatter" else set()
            y2_in_cols = y2_set & set(cols)
            missing_y2 = _missing_columns(prior, list(y2_in_cols))
            if missing_y2:
                return {
                    "error": (
                        "Cannot chart: secondary y column(s) not found — "
                        f"missing {', '.join(missing_y2)}. "
                        f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                    )
                }
            x2 = ""
            if x2_column and chart_type != "scatter":
                x2_missing = _missing_columns(prior, [x2_column])
                if x2_missing:
                    return {
                        "error": (
                            "Cannot chart: secondary x column not found — "
                            f"missing {x2_column}. "
                            f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                        )
                    }
                x2 = x2_column
            y_axis = y_label or (cols[0] if len(cols) == 1 else " | ".join(cols))
            x_axis_name = (
                " / ".join(x_columns) if (x_columns and chart_type != "scatter") else x_column
            )
            axis_labels = {"x": x_label or x_axis_name, "y": y_axis}
            if y2_in_cols:
                axis_labels["y2"] = " | ".join(sorted(y2_in_cols))
            if x2:
                axis_labels["x2"] = x_label or x2
            if chart_type == "scatter":
                labels = []
                datasets = [
                    {"label": _series_label(source_identity, col),
                     "axis": "y2" if col in y2_set else "y",
                     "values": [{"x": row.get(x_column, 0), "y": row.get(col, 0)} for row in raw]}
                    for col in cols
                ]
            else:
                labels = []
                series_values = [[] for _ in cols]
                labels2 = [] if x2 else None
                for row in raw:
                    if x_columns and chart_type != "scatter":
                        lbl = " / ".join(str(row.get(c, "")) for c in x_columns)
                    else:
                        lbl = str(row.get(x_column, ""))
                    vals = [row.get(col, 0) for col in cols]
                    if labels and lbl == labels[-1] and vals == [sv[-1] for sv in series_values]:
                        continue
                    labels.append(lbl)
                    if labels2 is not None:
                        # Keep the raw secondary-x value for tooltips, aligned to
                        # the (possibly deduplicated) labels.
                        labels2.append(str(row.get(x2, "")))
                    for i, v in enumerate(vals):
                        series_values[i].append(v)
                # Chronological x-axis: a line/bar fed by a DESC-ordered query
                # renders newest→oldest, which reads backwards. When every label
                # parses as a date, sort ascending and keep all series (and the
                # x2 tooltip list) aligned.
                if chart_type in COMPARISON:
                    order = _chronological_order(labels)
                    if order is not None:
                        labels = [labels[i] for i in order]
                        series_values = [[sv[i] for i in order] for sv in series_values]
                        if labels2 is not None:
                            labels2 = [labels2[i] for i in order]
                if x2:
                    every_n = 0
                    try:
                        every_n = max(1, int(x2_every_n or 0))
                    except (TypeError, ValueError):
                        every_n = 0
                    # Raw values feed the tooltip; the blanked list only drives the
                    # top-axis labels.
                    axis_labels["x2_values"] = labels2
                    if every_n > 1:
                        # Blank the top-axis label except at every Nth point so a
                        # year (say) only appears once per group of 4 quarters.
                        labels2 = [lbl if i % every_n == 0 else "" for i, lbl in enumerate(labels2)]
                    axis_labels["x2_labels"] = labels2
                datasets = [
                    {"label": _series_label(source_identity, col),
                     "axis": "y2" if col in y2_set else "y",
                     "values": series_values[i]}
                    for i, col in enumerate(cols)
                ]

    elif chart_type in PIE_LIKE:
        missing = _missing_columns(prior, [label_column, value_column])
        if missing:
            return {
                "error": (
                    "Cannot chart: column(s) not found in the source result — "
                    f"missing {', '.join(missing)}. "
                    f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                )
            }
        labels = [str(row.get(label_column, "")) for row in raw]
        datasets = [{"label": _series_label(source_identity, y_label or value_column), "values": [row.get(value_column, 0) for row in raw]}]
        axis_labels = {}

        PIE_LABEL_LIMIT = 15
        if len(labels) > PIE_LABEL_LIMIT:
            chart_type = "bar"
            horizontal = True

    else:
        return {"error": f"Unsupported chart type: {chart_type}"}

    # Comparison guardrail: a title/description that asks for a comparison must
    # never ship with fewer than two series (the model gets a corrective error
    # instead of a broken single-source "X vs Y" chart). Scatter is exempt — an
    # "x vs y" scatter IS a comparison within one series. The non-comparison
    # single-series types (candlestick/bubble/histogram/box/heatmap/waterfall)
    # are exempt too — a "vs" in their caption is descriptive, not a merge
    # request, and they cannot overlay multiple sources anyway.
    guardrail_exempt = frozenset(AXES_TYPES) - COMPARISON
    if comparison_intent and chart_type not in guardrail_exempt and len(datasets) < 2:
        return {
            "error": (
                "Your chart requests a comparison ('vs' in the title/description) "
                "but was built from a single series. Re-call make_chart with "
                "source_query_indices=[...] (the source_query_index values of the "
                "two or more results to overlay, e.g. [0, 1]) so every series is "
                "drawn, or pass value_columns=[...] to compare multiple columns "
                "from one source."
            )
        }

    options = {}

    if chart_type == "line":
        options["show_points"] = show_points
        options["smooth"] = smooth
        options["fill_area"] = fill_area

    if chart_type == "area":
        options["stacked"] = stacked
        options["fill_area"] = True

    if chart_type == "bar":
        options["horizontal"] = horizontal
        options["stacked"] = stacked

    if chart_type == "pie":
        options["show_donut"] = show_donut

    # Axis value formats (currency/percent/date/compact/...) so the client can
    # render tick labels (e.g. "$1M", "64%", "Jan 2025"). An explicit format
    # wins; otherwise a default is inferred from the column name (revenue →
    # currency, margin/pct → percent) so the user never has to ask for it.
    # New chart types have family-specific value columns (OHLC close, the
    # histogram count axis, the heatmap legend), so inference is per family.
    formats = {}
    if chart_type in OHLC_TYPES:
        close_col = (ohlc_columns[3] if ohlc_columns and len(ohlc_columns) > 3 else "")
        for key, column, explicit in (
            ("x", x_column, x_format),
            ("y", close_col, y_format),
            ("y2", (value_columns[0] if value_columns else ""), y2_format),
        ):
            fmt = explicit or _infer_value_format(column)
            if fmt:
                formats[key] = fmt
    elif chart_type in BINNED_TYPES:
        formats["y"] = y_format or "number"
    elif chart_type in MATRIX_TYPES:
        formats["y"] = y_format or "number"
    elif chart_type in SIZE_TYPES or chart_type in FLOATING_TYPES:
        for key, column, explicit in (
            ("x", x_column, x_format),
            ("y", y_column, y_format),
        ):
            fmt = explicit or _infer_value_format(column)
            if fmt:
                formats[key] = fmt
    elif chart_type in GROUPED_TYPES:
        for key, column, explicit in (
            ("x", label_column or x_column, x_format),
            ("y", value_column or y_column or (value_columns[0] if value_columns else ""), y_format),
        ):
            fmt = explicit or _infer_value_format(column)
            if fmt:
                formats[key] = fmt
    else:
        for key, column, explicit in (
            ("x", x_column, x_format),
            ("y", y_column or (value_columns[0] if value_columns else ""), y_format),
            ("y2", y2_columns[0] if y2_columns else "", y2_format),
            ("x2", x2_column, x2_format),
        ):
            fmt = explicit or _infer_value_format(column)
            if fmt:
                formats[key] = fmt

    # A currency_code implies a currency value axis even when the column name
    # does not advertise one (e.g. a bare 'value' column).
    if currency_code and "y" not in formats:
        formats["y"] = "currency"

    if formats:
        # Value-axis format modifiers: signed (+/-), currency_code (symbol) and
        # unit (suffix) upgrade a plain format string into a structured spec so
        # the client can render e.g. "+$1.5M per share". Plain formats (no
        # modifiers) stay bare strings for backward compatibility.
        if signed or currency_code or unit:
            for key in ("y", "y2"):
                if key in formats and isinstance(formats[key], str):
                    spec: dict = {"type": formats[key]}
                    if signed:
                        spec["signed"] = True
                    if currency_code:
                        spec["currency"] = currency_code
                    if unit:
                        spec["unit"] = unit
                    formats[key] = spec
        options["formats"] = formats

    # Main x-axis label skip: the client shows the label only every Nth point
    # (mirror of x2_every_n). Only meaningful for category (non-scatter) axes.
    if chart_type in COMPARISON:
        try:
            x_every_n = max(1, int(x_every_n or 0))
        except (TypeError, ValueError):
            x_every_n = 0
        if x_every_n > 1:
            options["x_every_n"] = x_every_n

    if not description:
        # Fallback caption so the chart card never renders blank, even if the
        # model did not supply one (the registry marks it required, but a
        # strict tool can still return an empty string). Only explicit title /
        # axis labels are used — never raw column names.
        caption_parts = [part for part in (title, x_label, y_label) if part]
        description = " · ".join(caption_parts) or f"{chart_type} chart"

    if merge_out is not None:
        resolved_indices = merge_resolved or multi
        resolved_source_names = [
            _source_identity(prior_results[r]) or f"source {r}" for r in resolved_indices
        ]
    else:
        resolved_indices = [prior_index]
        resolved_source_names = [source_identity or f"source {prior_index}"]

    return {
        "chart_type": chart_type,
        "title": title,
        "description": description,
        "labels": labels,
        "datasets": datasets,
        "axis_labels": axis_labels,
        "options": options,
        "resolved_source_index": resolved_indices[0],
        "resolved_source_indices": resolved_indices,
        "resolved_source_names": resolved_source_names,
    }
