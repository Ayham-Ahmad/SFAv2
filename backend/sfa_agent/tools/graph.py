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
        axis_labels = {"x": x_label or x_column, "y": y_label or y_column}
        if chart_type == "scatter":
            labels = []
            datasets = [{"label": y_label or y_column, "values": [{"x": row.get(x_column, 0), "y": row.get(y_column, 0)} for row in raw]}]
        else:
            labels = [str(row.get(x_column, "")) for row in raw]
            datasets = [{"label": y_label or y_column, "values": [row.get(y_column, 0) for row in raw]}]

    elif chart_type == "pie":
        labels = [str(row.get(label_column, "")) for row in raw]
        datasets = [{"label": y_label or value_column, "values": [row.get(value_column, 0) for row in raw]}]
        axis_labels = {}

    elif chart_type == "radar":
        cols = value_columns or []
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
