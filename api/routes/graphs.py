import asyncio
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.utils.responses import create_response

from ..database.events import GraphsCRUD
from ..database.events.dashboard_events import Dashboard
from ..deps import CurrentUser, DbSession, RequiredCompany
from ..utils.json_coercion import _json_default

router = APIRouter(prefix="/api/graphs", tags=["Graphs"])


class LiveIntervalBody(BaseModel):
    seconds: int | None = Field(default=None, ge=1, le=3600)


@router.get("/session")    
async def get_session_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    graphs = await Dashboard.refresh_all_graphs(db, current_company, current_user.user_id)
    if graphs is None:
        raise HTTPException(status_code=404, detail="Graphs not found or access denied.")
    return create_response(True, data={"graphs": graphs})


@router.get("/session/live")
async def live_session_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    async def event_stream():
        try:
            async for frame in Dashboard.session_graphs_live(
                db, current_company, current_user.user_id,
            ):
                if frame is None:
                    yield ": ping\n\n"
                else:
                    yield f"data: {json.dumps(frame, default=_json_default)}\n\n"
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


@router.post("/session/{graph_id}/materialize")
async def materialize_session_graph(
    graph_id: int,
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    graphs = await Dashboard.refresh_all_graphs(
        db, current_company, current_user.user_id, graph_id=graph_id,
    )
    if not graphs:
        raise HTTPException(status_code=404, detail="Graph not found or access denied.")
    return create_response(True, data={"graph": graphs[0]})


@router.patch("/{graph_id}/live-interval")
async def set_graph_live_interval(
    graph_id: int,
    body: LiveIntervalBody,
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    graph = GraphsCRUD.update_live_interval(db, graph_id, current_user.user_id, body.seconds)
    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found or access denied.")
    return create_response(True, data={"live_poll_seconds": body.seconds})


@router.get("/pinned")
async def get_pinned_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    graphs = await Dashboard.pinned_graphs(db, current_company)
    if graphs is None:
        raise HTTPException(status_code=404, detail="Graphs not found or access denied.")
    return create_response(True, data={"graphs": graphs})


@router.get("/live")
async def live_pinned_graphs(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    async def event_stream():
        try:
            async for frame in Dashboard.pinned_graphs_live(db, current_company):
                if frame is None:
                    yield ": ping\n\n"
                else:
                    yield f"data: {json.dumps(frame, default=_json_default)}\n\n"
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


@router.delete("/delete_all_session")
async def delete_all_session_graphs(
    current_user: CurrentUser,
    db: DbSession,
):
    success = GraphsCRUD.delete_all_by_user(db, current_user.user_id)
    if not success:
        raise HTTPException(status_code=404, detail="Graph not found or access denied.")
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
