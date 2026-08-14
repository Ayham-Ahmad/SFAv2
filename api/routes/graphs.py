import asyncio
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ..deps import CurrentUser, DbSession, RequiredCompany
from ..database.events import CompanyCRUD, GraphsCRUD, SystemNotificationCRUD
from ..config import settings
from ..plans import plan_status
from backend.utils.responses import create_response
from backend.services.pinned_graphs import (
    materialize_pinned_graphs,
    graph_signature,
)

router = APIRouter(prefix="/api/graphs", tags=["Graphs"])


def _company_plan_notice(db, company) -> str | None:
    """The chat-block message for a company once its plan-limit grace period
    has expired, or None otherwise (within limits, or still inside the
    PLAN_GRACE_DAYS window). Refreshes the counters and the grace clock so the
    overlay is always current."""
    CompanyCRUD.sync_plan_grace(db, company)
    SystemNotificationCRUD.notify_plan_grace_warning(
        db, company, CompanyCRUD.get_managers_ids(db, company.company_id)
    )
    state = plan_status(company)
    return state["message"] if state["blocked"] else None


def _build_graph_payload(g, plan_notice: str | None = None) -> dict:
    return {
        "graph_id": g.graph_id,
        "chart_type": (g.graph_config or {}).get("chart_type", "bar"),
        "title": (g.graph_config or {}).get("title", ""),
        "description": (g.graph_config or {}).get("description", ""),
        "labels": (g.graph_config or {}).get("labels", []),
        "datasets": (g.graph_config or {}).get("datasets", []),
        "axis_labels": (g.graph_config or {}).get("axis_labels", {}),
        "options": (g.graph_config or {}).get("options", {}),
        "provenance": {
            "tables": g.tables or [],
            "columns": g.columns or [],
            "source_type": g.source_type,
            "source_query": g.source_query,
            "source_expression": g.source_expression,
        },
        "plan_notice": plan_notice,
    }


@router.get("/session")
async def get_session_graphs(
    current_user: CurrentUser,
    db: DbSession,
):
    graphs = GraphsCRUD.get_graphs_by_user(db, current_user.user_id)
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    notice = _company_plan_notice(db, company) if company else None
    flattened = [_build_graph_payload(g, plan_notice=notice) for g in graphs]
    return create_response(True, data={"graphs": flattened})


@router.get("/pinned")
async def get_pinned_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    """Materialize the two admin-configured pinned graphs for this company.

    Every graph returns a stable "pinned-1"/"pinned-2" id plus a state of
    "ok" | "not configured" | "error" so the dashboard can always render the
    card shell and swap the body.
    """
    graphs = await materialize_pinned_graphs(db, current_company)
    notice = _company_plan_notice(db, current_company)
    for g in graphs:
        g["plan_notice"] = notice
    return create_response(True, data={"graphs": graphs})


@router.get("/live")
async def live_pinned_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    """SSE feed of the pinned graphs, refreshed every N seconds.

    Pushes a `graph_update` frame only when a graph's rendered content changed
    (signature diff); heartbeats keep the connection alive otherwise. The
    generator is torn down when the client disconnects.
    """
    async def event_stream():
        last_signatures = {}
        last_plan_notice = None
        try:
            while True:
                notice = _company_plan_notice(db, current_company)
                if notice != last_plan_notice:
                    # The plan-limit overlay changed (grace started/ended,
                    # limits fixed) — push every graph again so the overlay on
                    # the dashboard updates even though the chart content didn't.
                    last_plan_notice = notice
                    last_signatures = {}
                graphs = await materialize_pinned_graphs(db, current_company)
                for graph in graphs:
                    graph_id = graph.get("graph_id", "")
                    signature = graph_signature(graph)
                    if last_signatures.get(graph_id) != signature:
                        last_signatures[graph_id] = signature
                        yield f"data: {json.dumps({'type': 'graph_update', **graph, 'plan_notice': notice})}\n\n"
                yield ": ping\n\n"
                await asyncio.sleep(settings.PINNED_GRAPH_POLL_SECONDS)
        except (asyncio.CancelledError, GeneratorExit):
            pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/session")
@router.delete("/session/all")
async def delete_all_session_graphs(
    current_user: CurrentUser,
    db: DbSession,
):
    GraphsCRUD.delete_all_by_user(db, current_user.user_id)
    return create_response(True, "All graphs deleted.")


@router.delete("/{graph_id}")
async def delete_graph(
    graph_id: int,
    current_user: CurrentUser,
    db: DbSession,
):
    success = GraphsCRUD.delete(db, graph_id, current_user.user_id)
    if not success:
        raise HTTPException(status_code=404, detail="Graph not found or access denied.")
    return create_response(True, "Graph deleted.")
