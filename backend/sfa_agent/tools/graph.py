_TRUE_STRINGS = {"true", "yes", "1", "y", "on"}
_FALSE_STRINGS = {"false", "no", "0", "n", "off"}

from .math import _resolve_prior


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
) -> list[str]:
    """Columns the chart needs from its source result, per chart type."""
    if chart_type in ("bar", "line", "area", "scatter"):
        cols = [c for c in (value_columns or []) if c]
        if not cols:
            cols = [y_column] if y_column else []
        return [c for c in [x_column] + cols if c]
    if chart_type == "pie":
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
    x_label: str = "",
    y_label: str = "",
    label_column: str = "",
    value_column: str = "",
    value_columns: list[str] | None = None,
    y2_columns: list[str] | None = None,
    x2_column: str = "",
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
        chart_type, x_column, y_column, label_column, value_column, value_columns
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

    if chart_type not in ("bar", "line", "pie", "area", "scatter", "radar"):
        return {"error": f"Unsupported chart type: {chart_type}"}

    if chart_type in ("bar", "line", "area", "scatter"):
        if not x_column:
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
        missing = _missing_columns(prior, [x_column] + cols)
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
        axis_labels = {"x": x_label or x_column, "y": y_axis}
        if y2_in_cols:
            axis_labels["y2"] = " | ".join(sorted(y2_in_cols))
        if x2:
            axis_labels["x2"] = x_label or x2
        if chart_type == "scatter":
            labels = []
            datasets = [
                {"label": col, "axis": "y2" if col in y2_set else "y",
                 "values": [{"x": row.get(x_column, 0), "y": row.get(col, 0)} for row in raw]}
                for col in cols
            ]
        else:
            labels = []
            series_values = [[] for _ in cols]
            for row in raw:
                lbl = str(row.get(x_column, ""))
                vals = [row.get(col, 0) for col in cols]
                if labels and lbl == labels[-1] and vals == [sv[-1] for sv in series_values]:
                    continue
                labels.append(lbl)
                for i, v in enumerate(vals):
                    series_values[i].append(v)
            if x2:
                labels2 = [str(row.get(x2, "")) for row in raw]
                if len(labels2) != len(labels):
                    labels2 = labels2[:len(labels)]
                axis_labels["x2_labels"] = labels2
            datasets = [
                {"label": col, "axis": "y2" if col in y2_set else "y",
                 "values": series_values[i]}
                for i, col in enumerate(cols)
            ]

    elif chart_type == "pie":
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
        datasets = [{"label": y_label or value_column, "values": [row.get(value_column, 0) for row in raw]}]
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
        datasets = [{"label": col, "values": [row.get(col, 0) for row in raw]} for col in cols]
        axis_labels = {}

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

    if chart_type == "pie":
        options["show_donut"] = show_donut

    if not description:
        # Fallback caption so the chart card never renders blank, even if the
        # model did not supply one (the registry marks it required, but a
        # strict tool can still return an empty string). Only explicit title /
        # axis labels are used — never raw column names.
        caption_parts = [part for part in (title, x_label, y_label) if part]
        description = " · ".join(caption_parts) or f"{chart_type} chart"

    return {
        "chart_type": chart_type,
        "title": title,
        "description": description,
        "labels": labels,
        "datasets": datasets,
        "axis_labels": axis_labels,
        "options": options,
        "resolved_source_index": prior_index,
    }
