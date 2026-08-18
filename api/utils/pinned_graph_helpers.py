import json

from sqlalchemy.orm import Session

from backend.services.tenant_manager import MultiTenantDBManager
from backend.sfa_agent.tools.graph import execute_graph
from backend.utils.logger import logging

from ..config import settings
from ..constants import DatabaseType
from ..database.models import Company, TentDatabase

logger = logging.getLogger("sfa.pinned_graph_helpers")

PINNED_CONFIG_KEYS = ("graph_config_1", "graph_config_2")


def quote_ident(db_type: str, ident: str) -> str:
    """Quote an identifier for its dialect. Backticks/double-quotes inside the
    identifier are stripped so a crafted column name cannot break the query."""
    if not ident:
        return ident
    if (db_type or "").lower() == DatabaseType.MYSQL.value:
        return f"`{ident.replace('`', '')}`"
    return f'"{ident.replace(chr(34), "")}"'


def real_column_name(display_name: object) -> str:
    """Return the actual DB column name for a schema display name.

    Schema UIs expose columns as ``name: TYPE`` (e.g. ``net_income: REAL``);
    the type hint is only for display and is not part of the real column.
    This mirrors the SQL validator's ``col.split(":")[0].strip()`` convention
    (sql_safety/validator.py) so the same name works in SQL identifiers and in
    result-column matching. Names without a type hint are returned unchanged.
    """
    name = (display_name or "").strip()
    if not name:
        return name
    return name.split(":")[0].strip()


def normalize_list(value: object) -> list[str]:
    """Accept either a list (new saves) or a comma-separated string (legacy)."""
    if not value:
        return []
    if isinstance(value, list):
        return [str(c).strip() for c in value if str(c).strip()]
    if isinstance(value, str):
        return [c.strip() for c in value.split(",") if c.strip()]
    return []


def dedupe(values: list[str]) -> list[str]:
    seen = set()
    out = []
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def base_payload(graph_id: str, state: str, title: str, message: str = "") -> dict:
    return {
        "graph_id": graph_id,
        "state": state,
        "message": message,
        "chart_type": "bar",
        "title": title,
        "description": "",
        "labels": [],
        "datasets": [],
        "axis_labels": {},
        "options": {},
        "provenance": {},
    }


def build_pinned_query(
    db_type: str,
    table: str,
    columns: list[str],
    x_column: str,
    limit: int | None,
    x2_column: str = "",
) -> str:
    """Build a read-only query for the pinned graph.

    SQL dialects: SELECT columns FROM table ORDER BY x ASC [LIMIT n]. Mongo gets
    a find-document JSON (no sort — MongoManager.find has no order_by support).

    When a secondary x column (x2) is set it is the slower-varying dimension
    (e.g. year over quarter), so the sort is ``x2 ASC, x ASC`` — otherwise a
    repeating sub-period like quarter would group all Q1 rows together and the
    x axis would read "1,1,1,...".

    A LIMIT means "the newest N points": the query first takes the last N rows in
    descending order, then re-sorts them ascending so the chart still reads
    oldest → newest left-to-right.
    """
    columns = [c for c in columns if c]
    if not columns or not table:
        raise ValueError("pinned graph needs a table and at least one column")

    if (db_type or "").lower() == DatabaseType.MONGODB.value:
        query: dict[str, object] = {
            "collection": table,
            "operation": "find",
            "filter": {},
        }
        if limit is not None:
            query["limit"] = max(1, int(limit))
        else:
            query["limit"] = settings.ROW_LIMIT
        return json.dumps(query)

    quoted_cols = ", ".join(quote_ident(db_type, c) for c in columns)
    quoted_table = quote_ident(db_type, table)
    order_cols = [x2_column, x_column] if x2_column else [x_column]
    quoted_order_asc = ", ".join(f"{quote_ident(db_type, c)} ASC" for c in order_cols)
    if limit is not None:
        n = max(1, int(limit))
        quoted_order_desc = ", ".join(f"{quote_ident(db_type, c)} DESC" for c in order_cols)
        sql = (
            f"SELECT {quoted_cols} FROM ("
            f"SELECT {quoted_cols} FROM {quoted_table} "
            f"ORDER BY {quoted_order_desc} LIMIT {n}"
            f") AS _t ORDER BY {quoted_order_asc}"
        )
    else:
        sql = f"SELECT {quoted_cols} FROM {quoted_table} ORDER BY {quoted_order_asc}"
    return sql


async def materialize_pinned_graph(
    tent: TentDatabase, config: dict, graph_id: str, title: str
) -> dict:
    """Run the query for one graph config and shape it into a chart payload."""
    graph_type = config.get("graph_type") or "bar"

    # Resolve real column names (schema UIs expose "name: TYPE").
    x_column = real_column_name(config.get("x_column"))
    y_column = real_column_name(config.get("y_column"))
    label_column = real_column_name(config.get("label_column"))
    size_column = real_column_name(config.get("size_column"))
    y2_columns = [real_column_name(c) for c in normalize_list(config.get("y2_columns"))]
    value_columns = [real_column_name(c) for c in normalize_list(config.get("value_columns"))]
    ohlc_columns = [real_column_name(c) for c in normalize_list(config.get("ohlc_columns"))]
    x2_column = real_column_name(config.get("x2_column"))

    # Chart-type families drive which columns a config may use and how the
    # chart is built (see backend/sfa_agent/tools/graph.py execute_graph).
    pie_like = graph_type in ("pie", "doughnut")
    supports_x2 = graph_type in ("bar", "line", "area")

    box_label = label_column or x_column
    volume_col = (value_columns[0] if value_columns else y2_columns[0] if y2_columns else "")

    # Which columns must be selected + a column to order the rows by.
    if pie_like:
        needed = dedupe([x_column, y_column])
        sort_col = x_column
        x2_column = ""
    elif graph_type == "candlestick":
        needed = dedupe([x_column] + ohlc_columns + ([volume_col] if volume_col else []))
        sort_col = x_column
        x2_column = ""
    elif graph_type == "bubble":
        needed = dedupe([x_column, y_column, size_column])
        sort_col = x_column
        x2_column = ""
    elif graph_type == "histogram":
        needed = dedupe([y_column])
        sort_col = y_column
        x2_column = ""
    elif graph_type == "box":
        needed = dedupe([box_label, y_column])
        sort_col = box_label
        x2_column = ""
    elif graph_type == "heatmap":
        needed = dedupe([x_column] + value_columns)
        sort_col = x_column
        x2_column = ""
    elif graph_type == "waterfall":
        needed = dedupe([x_column, y_column])
        sort_col = x_column
        x2_column = ""
    else:
        cols = [x_column, y_column] + y2_columns
        if supports_x2 and x2_column:
            cols.append(x2_column)
        needed = dedupe(cols)
        sort_col = x_column

    # Per-type completeness check → "not configured" until the admin fills it in.
    if pie_like:
        complete = bool(x_column and y_column)
    elif graph_type == "candlestick":
        complete = bool(x_column and len(ohlc_columns) >= 4)
    elif graph_type == "bubble":
        complete = bool(x_column and y_column and size_column)
    elif graph_type == "histogram":
        complete = bool(y_column)
    elif graph_type == "box":
        complete = bool(box_label and y_column)
    elif graph_type == "heatmap":
        complete = bool(x_column and value_columns)
    elif graph_type == "waterfall":
        complete = bool(x_column and y_column)
    else:
        complete = bool(x_column and y_column)

    if not complete or not sort_col or not (config.get("table") or "").strip():
        return base_payload(
            graph_id, "not configured", title,
            "Not configured — set it up in Admin Settings.",
        )

    limit = None
    if (config.get("data_range_mode") or "all") == "limit":
        try:
            limit = max(1, int(config.get("data_range_limit") or 12))
        except (TypeError, ValueError):
            limit = None

    table = (config.get("table") or "").strip()

    query = build_pinned_query(
        tent.db_type, table, needed, sort_col, limit,
        x2_column=(x2_column if supports_x2 else ""),
    )
    result = await MultiTenantDBManager.execute_query_for_tent(tent, query)
    if not result.get("success"):
        return base_payload(
            graph_id, "error", title,
            result.get("message") or "Could not load this graph.",
        )

    data = result.get("data") or {}
    rows = data.get("rows") or []
    if not rows:
        return base_payload(
            graph_id, "error", title, "No data returned for this graph.",
        )

    prior = [{"data": rows, "columns": data.get("columns") or []}]
    shared = {
        "prior_results": prior,
        "source_query_index": 0,
        "chart_type": graph_type,
        "title": title,
        "description": title or "",
        "x_format": (config.get("x_format") or ""),
        "y_format": (config.get("y_format") or ""),
        "y2_format": (config.get("y2_format") or ""),
        "x2_format": (config.get("x2_format") or ""),
        "x2_every_n": config.get("x2_every_n") or 0,
        "x_every_n": config.get("x_every_n") or 0,
        "horizontal": bool(config.get("horizontal")),
        "stacked": bool(config.get("stacked")),
    }
    if pie_like:
        chart = execute_graph(
            **shared, label_column=x_column, value_column=y_column
        )
    elif graph_type == "candlestick":
        chart = execute_graph(
            **shared,
            x_column=x_column,
            ohlc_columns=ohlc_columns,
            value_columns=[volume_col] if volume_col else [],
        )
    elif graph_type == "bubble":
        chart = execute_graph(
            **shared, x_column=x_column, y_column=y_column, size_column=size_column
        )
    elif graph_type == "histogram":
        chart = execute_graph(
            **shared, value_column=y_column, bins=config.get("bins") or None
        )
    elif graph_type == "box":
        chart = execute_graph(
            **shared, label_column=box_label, value_column=y_column
        )
    elif graph_type == "heatmap":
        chart = execute_graph(
            **shared, x_column=x_column, value_columns=value_columns
        )
    elif graph_type == "waterfall":
        chart = execute_graph(
            **shared, x_column=x_column, value_column=y_column
        )
    else:
        chart = execute_graph(
            **shared,
            x_column=x_column, y_column=y_column,
            value_columns=[y_column] + y2_columns,
            y2_columns=y2_columns,
            x2_column=x2_column,
        )

    if "error" in chart:
        return base_payload(
            graph_id, "error", title, str(chart["error"]),
        )

    return {
        "graph_id": graph_id,
        "state": "ok",
        "message": "",
        "chart_type": chart.get("chart_type", "bar"),
        "title": chart.get("title", title),
        "description": chart.get("description", ""),
        "labels": chart.get("labels", []),
        "datasets": chart.get("datasets", []),
        "axis_labels": chart.get("axis_labels", {}),
        "options": chart.get("options", {}),
        "provenance": {
            "tables": [table],
            "columns": needed,
            "sources": [{"label": tent.db_name, "tables": [table], "columns": needed}],
        },
    }


async def materialize_pinned_graphs(db: Session, company: Company) -> list[dict]:
    """Materialize both pinned graph configs for a company, in stable order."""
    raw = company.settings if isinstance(company.settings, dict) else {}
    results: list[dict] = []

    for idx, key in enumerate(PINNED_CONFIG_KEYS, start=1):
        graph_id = f"pinned-{idx}"
        config = raw.get(key)
        if not isinstance(config, dict):
            results.append(base_payload(
                graph_id, "not configured", f"Graph {idx}",
                "Not configured — set it up in Admin Settings.",
            ))
            continue

        title = (config.get("title") or "").strip() or f"Graph {idx}"
        tent_id = config.get("tent_id")
        table = (config.get("table") or "").strip()

        if not tent_id or not table:
            results.append(base_payload(
                graph_id, "not configured", title,
                "Not configured — set it up in Admin Settings.",
            ))
            continue

        tent = (
            db.query(TentDatabase)
            .filter(
                TentDatabase.db_id == tent_id,
                TentDatabase.company_id == company.company_id,
            )
            .first()
        )
        if tent is None:
            results.append(base_payload(
                graph_id, "error", title,
                "Configured database is no longer available.",
            ))
            continue

        try:
            payload = await materialize_pinned_graph(tent, config, graph_id, title)
        except Exception as e:
            logger.exception("pinned_graph.materialize | %s", graph_id)
            results.append(base_payload(
                graph_id, "error", title,
                f"Could not load this graph: {e}",
            ))
            continue

        results.append(payload)

    return results
