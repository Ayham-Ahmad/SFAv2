def execute_graph(
    source_query_index: int,
    chart_type: str,
    title: str,
    x_column: str,
    y_column: str,
    prior_results: list[dict],
) -> dict:
    if not prior_results or source_query_index >= len(prior_results):
        return {"error": f"source_query_index {source_query_index} has no prior result."}

    prior = prior_results[source_query_index]

    if "error" in prior:
        return {"error": f"Cannot chart: source query {source_query_index} failed: {prior['error']}"}

    data = prior.get("data", [])
    if not data:
        return {"error": "Prior query returned no data — nothing to chart."}

    if chart_type not in ("bar", "line", "pie", "area"):
        return {"error": f"Unsupported chart type: {chart_type}"}

    config = {
        "type": chart_type,
        "data": {
            "datasets": [
                {
                    "label": y_column,
                    "data": [
                        {"x": row.get(x_column), "y": row.get(y_column)}
                        for row in data
                    ],
                }
            ]
        },
        "options": {
            "responsive": True,
            "plugins": {
                "title": {"display": True, "text": title},
            },
            "scales": {
                "x": {"title": {"display": True, "text": x_column}},
                "y": {"title": {"display": True, "text": y_column}},
            },
        },
    }

    return {"chart_config": config}
