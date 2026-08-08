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

# Comparison intent detected in a chart's title/description. A chart whose text
# says "X vs Y" must show both X and Y — never a single series.
_COMPARISON_RE = re.compile(
    r"\b(?:vs\.?|versus|compare[sd]?|comparing|comparison)\b", re.IGNORECASE
)


def _source_identity(prior: dict | None) -> str | None:
    """Human-readable identity of a source result (e.g. "AAPL") when it has one.

    Market/financials results carry ticker/source at the top level and inside
    their provenance dict; plain SQL results have neither. Returns None when the
    source is anonymous (the caller falls back to "source <index>").
    """
    if not prior:
        return None
    prov = prior.get("provenance") or {}
    for key in ("ticker", "source"):
        value = prior.get(key) or prov.get(key)
        if value:
            return str(value)
    return None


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

    Returns (None, error) when any source is unresolvable or empty.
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
            return None, (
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

    return (all_labels, datasets, axis_labels), None


def _infer_value_format(column: str) -> str | None:
    """Pick a default axis number format from a column name when the caller did
    not specify one. Percent markers win over currency markers so a column like
    `income_tax_rate` formats as percent, not as currency (`tax_expense`
    still hits currency via 'expense'). Case-insensitive substring match."""
    if not column:
        return None
    lowered = column.lower()
    for marker in _PERCENT_COLUMN_MARKERS:
        if marker in lowered:
            return "percent"
    for marker in _CURRENCY_COLUMN_MARKERS:
        if marker in lowered:
            return "currency"
    return None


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
) -> list[str]:
    """Columns the chart needs from its source result, per chart type."""
    if chart_type in ("bar", "line", "area", "scatter"):
        cols = [c for c in (value_columns or []) if c]
        if not cols:
            cols = [y_column] if y_column else []
        # x_columns (compound labels like "year / quarter") only apply to the
        # category axes — scatter keeps its single numeric x_column.
        x_req = (x_columns or []) if chart_type != "scatter" else []
        return [c for c in [x_column] + x_req + cols if c]
    if chart_type in ("pie", "doughnut", "polararea"):
        return [c for c in [label_column, value_column] if c]
    if chart_type == "radar":
        return [c for c in [label_column] + (value_columns or []) if c]
    return []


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
) -> dict:
    show_points = _coerce_bool(show_points, False)
    smooth = _coerce_bool(smooth, False)
    fill_area = _coerce_bool(fill_area, False)
    stacked = _coerce_bool(stacked, False)
    horizontal = _coerce_bool(horizontal, False)
    show_donut = _coerce_bool(show_donut, False)

    if not prior_results:
        return {"error": "No prior results to chart from."}

    # Resolve the source result by column match: prefer the requested index,
    # but fall back to any earlier result that has the chart's columns (mirror
    # of execute_math's _resolve_prior). Without this, a model that passes the
    # wrong index gets a hard error and re-burns tokens on the same mistake.
    required_columns = _chart_required_columns(
        chart_type, x_column, y_column, label_column, value_column, value_columns, x_columns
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

    if chart_type not in (
        "bar", "line", "pie", "area", "scatter", "radar", "doughnut", "polararea"
    ):
        return {"error": f"Unsupported chart type: {chart_type}"}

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

    if chart_type in ("bar", "line", "area", "scatter"):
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
        if len(multi) > 1 and chart_type in ("bar", "line", "area"):
            merge_out, merge_err = _merge_sources(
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
            prior_index = multi[0]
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
                if chart_type in ("bar", "line", "area"):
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

    elif chart_type in ("pie", "doughnut", "polararea"):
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

    elif chart_type == "radar":
        cols = value_columns or []
        missing = _missing_columns(prior, [label_column] + cols)
        if missing:
            return {
                "error": (
                    "Cannot chart: column(s) not found in the source result — "
                    f"missing {', '.join(missing)}. "
                    f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                )
            }
        labels = [str(row.get(label_column, "")) for row in raw]
        datasets = [{"label": _series_label(source_identity, col), "values": [row.get(col, 0) for row in raw]} for col in cols]
        axis_labels = {}

    # Comparison guardrail: a title/description that asks for a comparison must
    # never ship with fewer than two series (the model gets a corrective error
    # instead of a broken single-source "X vs Y" chart). Scatter is exempt — an
    # "x vs y" scatter IS a comparison within one series.
    if comparison_intent and chart_type != "scatter" and len(datasets) < 2:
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
    formats = {}
    for key, column, explicit in (
        ("x", x_column, x_format),
        ("y", y_column or (value_columns[0] if value_columns else ""), y_format),
        ("y2", y2_columns[0] if y2_columns else "", y2_format),
        ("x2", x2_column, x2_format),
    ):
        fmt = explicit or _infer_value_format(column)
        if fmt:
            formats[key] = fmt
    if formats:
        options["formats"] = formats

    # Main x-axis label skip: the client shows the label only every Nth point
    # (mirror of x2_every_n). Only meaningful for category (non-scatter) axes.
    if chart_type in ("bar", "line", "area"):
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
        resolved_source_names = [
            _source_identity(prior_results[r]) or f"source {r}" for r in multi
        ]
    else:
        resolved_source_names = [source_identity or f"source {prior_index}"]

    return {
        "chart_type": chart_type,
        "title": title,
        "description": description,
        "labels": labels,
        "datasets": datasets,
        "axis_labels": axis_labels,
        "options": options,
        "resolved_source_index": prior_index,
        "resolved_source_indices": (multi if merge_out is not None else [prior_index]),
        "resolved_source_names": resolved_source_names,
    }
