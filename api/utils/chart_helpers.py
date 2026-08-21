import json

from sqlalchemy.orm import Session

from backend.services.tenant_manager import MultiTenantDBManager
from backend.sfa_agent.sql_safety.tables import extract_tables
from backend.sfa_agent.tools.graph import execute_graph
from backend.utils.logger import logging

from ..database.events import TentCRUD
from ..database.models import Company, GeneratedGraphs, TentDatabase
from .json_coercion import _json_safe
from .live_refresh_interval import _generated_graphs_live_poll

logger = logging.getLogger("sfa.chart_helpers")


def graph_provenance(g: GeneratedGraphs) -> dict:
    return {
        "tables": g.tables or [],
        "columns": g.columns or [],
    }


def serialize_fresh(
    g: GeneratedGraphs,
    chart: dict,
    plan_notice: str | None = None,
    company: Company | None = None,
) -> dict:
    """it should a function to run the pinned graph, not sure"""
    override, default = _generated_graphs_live_poll(g, company) if company else (None, None)
    return _json_safe({
        "graph_id": g.graph_id,
        "state": chart.get("state", "ok"),
        "message": chart.get("message", ""),
        "chart_type": chart.get("chart_type", "bar"),
        "title": chart.get("title", ""),
        "description": chart.get("description", ""),
        "labels": chart.get("labels", []),
        "datasets": chart.get("datasets", []),
        "axis_labels": chart.get("axis_labels", {}),
        "options": chart.get("options", {}),
        "can_live": True,
        "live_poll_seconds": override,
        "live_poll_default": default,
        "provenance": chart.get("provenance") or graph_provenance(g),
        "plan_notice": plan_notice,
    })


def error_chart(g: GeneratedGraphs, message: str) -> dict:
    tpl = g.graph_config if isinstance(g.graph_config, dict) else {}
    return {
        "state": "error",
        "message": message,
        "chart_type": tpl.get("chart_type", "bar"),
        "title": tpl.get("title", ""),
        "description": "",
        "labels": [],
        "datasets": [],
        "axis_labels": {},
        "options": {},
    }


def source_tables(tent: TentDatabase, query: str) -> list[str]:
    """suppose to be a function to get Tables/collection from the queries"""
    if (tent.db_type or "").lower() == "mongodb":
        try:
            parsed = json.loads(query)
            if isinstance(parsed, dict) and parsed.get("collection"):
                return [parsed["collection"]]
        except (TypeError, ValueError):
            pass
        return []
    dialect = {
        "mysql": "mysql",
        "postgresql": "postgres",
        "sqlite": "sqlite",
    }.get((tent.db_type or "").lower())
    if dialect is None:
        return []
    return extract_tables(query, dialect=dialect)


def replayed_provenance(prior_results: list[dict]) -> dict:
    """suppose a function to get the graph title, tables, and columns"""
    entries: list[dict] = []
    for r in prior_results:
        prov = r.get("provenance") or {}
        entries.append({
            "label": prov.get("source_label"),
            "tables": prov.get("tables") or [],
            "columns": r.get("columns") or [],
        })
    if not entries:
        return {}
    return {"sources": entries}


async def replay_sources(
    db: Session, company: Company, source: list[dict]
) -> tuple[list[dict] | None, str | None]:
    try:
        prior_results: list[dict] = []
        for group in source:
            tent = TentCRUD.get_by_id_and_company(db, group["tent_id"], company.company_id)
            if tent is None:
                return None, f"Database {group['tent_id']} is no longer available for this company."
            for query in group.get("queries") or []:
                result = await MultiTenantDBManager.execute_query_for_tent(tent, query)
                if not result.get("success"):
                    return None, result.get("message") or "Source query failed to run."
                data = result.get("data") or {}
                prior_results.append({
                    "data": data.get("rows") or [],
                    "columns": data.get("columns") or [],
                    "provenance": {
                        "tent_id": group["tent_id"],
                        "sql": query,
                        "source_label": tent.db_name,
                        "tables": source_tables(tent, query),
                    },
                })
        return prior_results, None
    except Exception:
        logger.exception("chart_helpers.replay_sources | company=%s", company.company_id)
        return None, "An unexpected error occurred while loading source data."


async def materialize_graph(
    db: Session, company: Company, graph: GeneratedGraphs
) -> dict | None:
    try:
        if not graph.source or not isinstance(graph.graph_config, dict):
            return None
        template = graph.graph_config
        prior_results, error = await replay_sources(db, company, graph.source)
        if error:
            return error_chart(graph, error)
        indices = template.get("source_indices") or [0]
        kwargs = {
            k: v
            for k, v in template.items()
            if k not in ("source_indices", "axis_labels", "options", "live_poll_seconds")
        }
        if len(indices) > 1:
            kwargs["source_query_indices"] = list(range(len(indices)))
        else:
            kwargs["source_query_index"] = 0
        chart = execute_graph(prior_results=prior_results, **kwargs)
        if "error" in chart:
            return error_chart(graph, str(chart["error"]))
        chart["state"] = "ok"
        chart["message"] = ""
        chart["provenance"] = replayed_provenance(prior_results)
        return chart
    except Exception:
        logger.exception("chart_helpers.materialize_graph | graph=%s", graph.graph_id)
        return error_chart(graph, "An unexpected error occurred while generating the chart.")
