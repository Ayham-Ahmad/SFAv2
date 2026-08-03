_TRUE_STRINGS = {"true", "yes", "1", "y", "on"}
_FALSE_STRINGS = {"false", "no", "0", "n", "off"}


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

    if not prior_results or source_query_index >= len(prior_results):
        return {"error": f"source_query_index {source_query_index} has no prior result."}

    prior = prior_results[source_query_index]

    if "error" in prior:
        return {"error": f"Cannot chart: source query {source_query_index} failed: {prior['error']}"}

    raw = prior.get("data", [])
    if not raw:
        return {"error": "Prior query returned no data — nothing to chart."}

    if chart_type not in ("bar", "line", "pie", "area", "scatter", "radar"):
        return {"error": f"Unsupported chart type: {chart_type}"}

    if chart_type in ("bar", "line", "area", "scatter"):
        missing = _missing_columns(prior, [x_column, y_column])
        if missing:
            return {
                "error": (
                    "Cannot chart: column(s) not found in the source result — "
                    f"missing {', '.join(missing)}. "
                    f"Available columns: {', '.join(_available_columns(prior)) or 'none'}."
                )
            }
        axis_labels = {"x": x_label or x_column, "y": y_label or y_column}
        if chart_type == "scatter":
            labels = []
            datasets = [{"label": y_label or y_column, "values": [{"x": row.get(x_column, 0), "y": row.get(y_column, 0)} for row in raw]}]
        else:
            labels = [str(row.get(x_column, "")) for row in raw]
            datasets = [{"label": y_label or y_column, "values": [row.get(y_column, 0) for row in raw]}]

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

    return {
        "chart_type": chart_type,
        "title": title,
        "labels": labels,
        "datasets": datasets,
        "axis_labels": axis_labels,
        "options": options,
    }
