import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..deps import get_db, get_current_active_user
from ..database.models import User
from ..database.events import CompanyCRUD
from ..database.events.graphs_events import GraphsCRUD
from ..config import settings
from backend.utils.responses import create_response
from backend.services.pinned_graphs import (
    materialize_pinned_graphs,
    graph_signature,
)

router = APIRouter(prefix="/api/graphs", tags=["Graphs"])


def _build_graph_payload(g) -> dict:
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
    }


@router.get("/session")
async def get_session_graphs(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    graphs = GraphsCRUD.get_graphs_by_user(db, current_user.user_id)
    flattened = [_build_graph_payload(g) for g in graphs]
    return create_response(True, data={"graphs": flattened})


@router.get("/pinned")
async def get_pinned_graphs(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Materialize the two admin-configured pinned graphs for this company.

    Every graph returns a stable "pinned-1"/"pinned-2" id plus a state of
    "ok" | "not configured" | "error" so the dashboard can always render the
    card shell and swap the body.
    """
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    graphs = await materialize_pinned_graphs(db, company)
    return create_response(True, data={"graphs": graphs})


@router.get("/live")
async def live_pinned_graphs(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """SSE feed of the pinned graphs, refreshed every N seconds.

    Pushes a `graph_update` frame only when a graph's rendered content changed
    (signature diff); heartbeats keep the connection alive otherwise. The
    generator is torn down when the client disconnects.
    """
    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    async def event_stream():
        last_signatures = {}
        try:
            while True:
                graphs = await materialize_pinned_graphs(db, company)
                for graph in graphs:
                    graph_id = graph.get("graph_id", "")
                    signature = graph_signature(graph)
                    if last_signatures.get(graph_id) != signature:
                        last_signatures[graph_id] = signature
                        yield f"data: {json.dumps({'type': 'graph_update', **graph})}\n\n"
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


@router.delete("/{graph_id}")
async def delete_graph(
    graph_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    success = GraphsCRUD.delete(db, graph_id, current_user.user_id)
    if not success:
        raise HTTPException(status_code=404, detail="Graph not found or access denied.")
    return create_response(True, "Graph deleted.")


@router.delete("/session/all")
async def delete_all_session_graphs(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    GraphsCRUD.delete_all_by_user(db, current_user.user_id)
    return create_response(True, "All graphs deleted.")
