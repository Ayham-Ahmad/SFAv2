import time
import json
import asyncio
import tracemalloc
from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session

from api.deps import get_db, get_current_active_user
from api.constants import AIModel
from api.database.models import User
from api.database.schemas import ChatRequest, InteractionCreate, Performance
from api.database.events import InteractionCRUD, SessionCRUD, CompanyCRUD, ModelConfigCRUD, NotificationCRUD, TentCRUD
from api.database.events.graphs_events import GraphsCRUD
from backend.utils.responses import create_response
from backend.agents.SFA import SFA
from backend.core.task import run_task
from backend.utils.logger import logging

logger = logging.getLogger("sfa.chat")

router = APIRouter(prefix="/api/chat", tags=["Chat"])
templates = Jinja2Templates(directory="frontend/templates")


@router.post("")
async def chat_endpoint(
    http_request: Request,
    payload: ChatRequest,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    tracemalloc.start()
    start_time = time.time()

    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")

    tents = TentCRUD.get_tents_by_company(db, current_user.company_id)
    connected = [t for t in tents if t.is_connected]
    if not connected:
        raise HTTPException(status_code=400, detail="No active databases found. Please add at least one database in admin settings before using the chat.")

    plan = company.plan or "free"
    active_models = ModelConfigCRUD.get_active_for_plan(db, plan)
    allowed_ids = [m.model_id for m in active_models]

    sorted_models = sorted(active_models, key=lambda m: m.context_window, reverse=True)
    fallback_model_ids = [m.model_id for m in sorted_models]

    selected_model = payload.model if payload.model in allowed_ids else None

    if not selected_model:
        selected_model = fallback_model_ids[0] if fallback_model_ids else AIModel.LLAMA_31_8B.value
        NotificationCRUD.create(
            db,
            message=f"Model '{payload.model}' not found in plan '{plan}'. Auto-selected '{selected_model}' instead.",
            level="warning",
        )

    local_llm_config = (company.settings or {}).get("local_llm_config") if company.settings else None

    session = SessionCRUD.get_active_by_user(db, current_user.user_id)
    if not session:
        session = SessionCRUD.create(db, current_user.user_id)
    else:
        SessionCRUD.check_and_clear_stop_signal(db, session.session_id)

    interaction = InteractionCRUD.create(
        db=db,
        interaction_data=InteractionCreate(session_id=session.session_id),
    )

    step_queue: asyncio.Queue = asyncio.Queue()
    event_log = []

    async def on_step(event_type: str, data: dict):
        event = {"type": event_type, **data}
        await step_queue.put(event)
        event_log.append(event)

    agent = SFA(
        user_query=payload.message,
        db=db,
        company_id=current_user.company_id,
        user_id=current_user.user_id,
        session_id=session.session_id,
        local_llm_config=local_llm_config,
        model=selected_model,
        fallback_models=fallback_model_ids,
        step_callback=on_step,
    )

    async def generate():
        agent_task = None
        try:
            event_log.append({"type": "user_message", "message": payload.message})
            agent_task = asyncio.create_task(run_task(agent, http_request))

            while not agent_task.done():
                try:
                    event = await asyncio.wait_for(step_queue.get(), timeout=0.5)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    pass

            answer_text, usage_metrics, graph_data = agent_task.result()

            response_time = round(time.time() - start_time, 2)
            _, peak_mem = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            memory_usage_mb = round(peak_mem / (1024 * 1024), 2)

            api_call_count = usage_metrics.get("api_call", 0)
            steps = usage_metrics.get("steps", {})
            model_tokens = usage_metrics.get("model_tokens", {})

            for graph_config in graph_data:
                GraphsCRUD.create(db, graph_config, current_user.user_id, session.session_id)

            InteractionCRUD.complete_interaction(
                db=db,
                interaction_id=interaction.interaction_id,
                content={"answer": answer_text, "event_log": event_log},
                steps=steps,
                model_used=model_tokens,
                performance_data=Performance(
                    response_time=response_time,
                    api_call_count=api_call_count,
                    memory_usage=memory_usage_mb,
                ).model_dump(),
            )

            for model_name, mt in model_tokens.items():
                total_t = (mt.get("p_tokens", 0) or 0) + (mt.get("c_tokens", 0) or 0)
                ModelConfigCRUD.increment_usage(db, model_name, tokens=total_t, calls=1)

            event_bus = http_request.app.state.event_bus
            await event_bus.publish("dashboard_update", {})

            meta = {
                "interaction_id": interaction.interaction_id,
                "agent_steps": steps,
                "model_used": model_tokens,
                "response_time": response_time,
                "api_call_count": api_call_count,
                "status": "completed" if "An error occurred" not in answer_text else "failed",
            }

            event_log.append({"type": "answer", "message": answer_text, "meta": meta, "graphs": graph_data if graph_data else None})

            yield f"data: {json.dumps({'type': 'answer', 'message': answer_text, 'meta': meta, 'graphs': graph_data if graph_data else None, 'success': 'An error occurred' not in answer_text})}\n\n"

        except GeneratorExit:
            if agent_task and not agent_task.done():
                agent_task.cancel()
                logger.info("Client disconnected — agent task cancelled for session %s", session.session_id)
            InteractionCRUD.complete_interaction(
                db=db,
                interaction_id=interaction.interaction_id,
                content={"answer": "(incomplete — client disconnected)"},
                steps={},
                model_used={},
                performance_data={},
            )
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e), 'success': False})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"})


@router.post("/stop")
async def stop_chat(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    session = SessionCRUD.get_active_by_user(db, current_user.user_id)
    if session:
        SessionCRUD.set_stop_signal(db, session.session_id)
    return {"success": True, "message": "Stop signal sent."}


@router.get("/history")
async def get_chat_history(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    session = SessionCRUD.get_active_by_user(db, current_user.user_id)
    if not session:
        return create_response(True, data={"history": []})

    interactions = InteractionCRUD.get_entire_session_history(db, session.session_id)
    history = [
        {
            "interaction_id": i.interaction_id,
            "answer":         (i.interaction_content or {}).get("answer", ""),
            "event_log":      (i.interaction_content or {}).get("event_log", []),
            "created_at":     i.created_at.isoformat(),
            "status":         i.status,
            "agent_steps":    i.agent_steps or {},
            "model_used":     i.model_used or {},
            "response_time":  i.response_time,
            "api_call_count": i.api_call_count,
            "user_feedback":  i.user_feedback,
        }
        for i in interactions
        if i.interaction_content
    ]
    return create_response(True, data={"history": history})


@router.post("/feedback/{interaction_id}")
async def submit_feedback(
    interaction_id: int,
    feedback: bool,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    result = InteractionCRUD.set_feedback(db, interaction_id, feedback)
    if not result:
        raise HTTPException(status_code=404, detail="Interaction not found.")
    return create_response(True, "Feedback recorded.")