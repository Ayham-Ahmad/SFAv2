import json
import time
import asyncio
import math
import threading
import tracemalloc
from collections import Counter, deque
import sentry_sdk
from fastapi import APIRouter, Request, HTTPException
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session

from api.deps import CurrentUser, DbSession, RequiredCompany
from api.constants import UserRole, ModelRole
from api.database.database import session_scope
from api.database.schemas import ChatRequest, InteractionCreate, Performance
from api.database.events import InteractionCRUD, SessionCRUD, CompanyCRUD, ModelConfigCRUD, TentCRUD, SystemNotificationCRUD, UserCRUD, ModelUsageDailyCRUD
from api.database.events import GraphsCRUD
from backend.utils.responses import create_response
from backend.utils.logger import logging
from backend.agent_adapter import AgentDataMining, build_schema_cache
from backend.sfa_agent.llm_client import LLMClient
from backend.sfa_agent.llm_client.client import LOCAL_MODEL_ID
from backend.sfa_agent.llm_client.models import ModelTier
from backend.providers import DEEPSEEK_PROVIDER, ModelSpec
from backend.providers.groq import QWN_MODELS
from backend.providers.deepseek import DEFAULT_TIMEOUT as DEEPSEEK_TIMEOUT
from backend.sfa_agent.pipeline import run_pipeline
from backend.sfa_agent.schema_context import strip_sample_annotation
from backend.sfa_agent.constants import STOPPED_ANSWER, STOPPED_EVENT
from backend.sfa_agent.streaming import EventBus
from backend.utils.encryption import decrypt_local_llm_config
from api.config import settings
from api.plans import plan_status
from api.utils.rate_limit import rate_limit_exceeded

logger = logging.getLogger("sfa.chat")

router = APIRouter(prefix="/api/chat", tags=["Chat"])
templates = Jinja2Templates(directory="frontend/templates")

# Cap concurrent pipelines so a burst of chat requests cannot exhaust the LLM
# provider quota or the DB connection pool. The semaphore lives on the router
# so it is shared across requests.
CHAT_CONCURRENCY_LIMIT = 3
_chat_semaphore = asyncio.Semaphore(CHAT_CONCURRENCY_LIMIT)

# Terminal LLM-failure codes emitted by the pipeline. When one arrives the
# agent produced no answer, so the interaction is recorded as FAILED instead of
# COMPLETED. LOOKUP_FAILED is deliberately excluded — the agent self-corrects
# that mid-pipeline and keeps going.
_LLM_FAILURE_CODES = {"ALL_MODELS_EXHAUSTED", "LLM_FAILED"}

# B-L17: in-memory fallback for the stop signal. The DB flag is the source of
# truth, but if the stop-flag read ever fails (DB hiccup), this set still
# reflects a /stop the user sent — so a failing read can never silently mean
# "not stopped". Cleared at the same point the DB flag is cleared.
_stop_flags: set[int] = set()
_stop_flags_lock = threading.Lock()


def _remember_stop(session_id: int):
    with _stop_flags_lock:
        _stop_flags.add(session_id)


def _forget_stop(session_id: int):
    with _stop_flags_lock:
        _stop_flags.discard(session_id)


def _in_memory_stopped(session_id: int) -> bool:
    with _stop_flags_lock:
        return session_id in _stop_flags


def _build_tiers_from_db(db: Session, plan: str, local_llm_enabled: bool = False, candidate_models=None) -> tuple[ModelTier, ModelTier]:
    if local_llm_enabled:
        return ModelTier(primary=LOCAL_MODEL_ID), ModelTier(primary=LOCAL_MODEL_ID)

    active = candidate_models if candidate_models is not None else ModelConfigCRUD.get_active_for_plan(db, plan)
    sorted_models = sorted(active, key=lambda m: m.context_window, reverse=True)
    sorted_models = [m for m in sorted_models if m.model_id != LOCAL_MODEL_ID]

    if not sorted_models:
        raise RuntimeError(f"No active models found for plan '{plan}'. Seed model_configs first.")

    reasoning_ids = [m.model_id for m in sorted_models]
    reasoning_tier = ModelTier(primary=reasoning_ids[0], fallbacks=reasoning_ids[1:])

    intent_rec = ModelConfigCRUD.get_intent_model(db)
    if not intent_rec:
        raise RuntimeError("No intent model configured. Set one via admin settings.")
    # Classification runs structured output (response_format=json_schema).
    # qwen and local-llm do not support that, and the intent model itself is
    # the primary — so fallbacks are the other structured-capable active
    # models. Without fallbacks a single invalid JSON from the intent model
    # exhausted the whole classification tier.
    structured_fallbacks = [
        m for m in reasoning_ids
        if m != intent_rec.model_id
        and m not in QWN_MODELS
        and m != LOCAL_MODEL_ID
    ]
    class_tier = ModelTier(primary=intent_rec.model_id, fallbacks=structured_fallbacks)

    return reasoning_tier, class_tier


def _build_model_specs(records, user_id: str = "", thinking: bool = False) -> dict[str, ModelSpec]:
    """Map each model_configs row to its routing spec.

    ``provider`` comes from the new ModelConfig column (defaults to ``groq`` for
    rows created before the column existed). ``thinking`` is the AND of the
    super admin's per-model ``thinking_enabled`` toggle and the per-request
    user checkbox — the admin's Models-page toggle is the master switch for
    all users, the chat checkbox turns it on for that request only. ``user_id``
    is the company id sent to providers that support it (DeepSeek). DeepSeek
    specs get a longer timeout (thinking mode is slow); the per-spec timeout
    overrides the client default.
    """
    specs: dict[str, ModelSpec] = {}
    for rec in records:
        provider = getattr(rec, "provider", "groq") or "groq"
        specs[rec.model_id] = ModelSpec(
            model_id=rec.model_id,
            provider=provider,
            thinking=bool(getattr(rec, "thinking_enabled", False)) and thinking,
            user_id=user_id,
            timeout=DEEPSEEK_TIMEOUT if provider == DEEPSEEK_PROVIDER else None,
        )
    return specs


def _is_deepseek_model(record) -> bool:
    """True when a model_configs row routes to the DeepSeek provider."""
    return (getattr(record, "provider", "") or "") == DEEPSEEK_PROVIDER


def _build_full_flow_class_tier(sorted_models, selected_model: str):
    """Classification tier when the user explicitly picked a DeepSeek model.

    Super admin selects a DeepSeek model (flash or pro, testing or active) to
    try it out end-to-end, so intent/tents/tables/planner classification AND
    the reasoning loop must all go through that model. Groq selections keep
    the global intent model as classification primary — returns ``None``.

    Fallbacks are every other model except qwen/local-llm (not
    structured-output capable) and the selected model itself, so a DeepSeek
    error recovers through the Groq chain instead of dying.
    """
    selected_rec = next((m for m in sorted_models if m.model_id == selected_model), None)
    if not selected_rec or not _is_deepseek_model(selected_rec):
        return None
    structured_fallbacks = [
        m.model_id
        for m in sorted_models
        if m.model_id != selected_model
        and m.model_id not in QWN_MODELS
        and m.model_id != LOCAL_MODEL_ID
    ]
    return ModelTier(primary=selected_model, fallbacks=structured_fallbacks)


def _build_model_factory(local_llm_config: dict | None):
    from backend.sfa_agent.reasoning_loop.agent_loop import _build_chat_model

    def factory(model_id, *, api_key, reasoning_effort, max_tokens, model_specs=None):
        return _build_chat_model(
            model_id,
            api_key=api_key,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
            local_llm_config=local_llm_config,
            model_specs=model_specs,
        )

    return factory


def _build_graph_payload(chart_data: dict) -> dict:
    provenance = dict(chart_data.get("provenance") or {})
    provenance.pop("tent_id", None)
    return {
        "graph_id": chart_data.get("graph_id"),
        "chart_type": chart_data.get("chart_type", "bar"),
        "title": chart_data.get("title", ""),
        "description": chart_data.get("description", ""),
        "labels": chart_data.get("labels", []),
        "datasets": chart_data.get("datasets", []),
        "axis_labels": chart_data.get("axis_labels", {}),
        "options": chart_data.get("options", {}),
        "provenance": provenance,
    }


def _graph_signature(chart_data: dict) -> str:
    """Stable identity of a chart's visual content, used to drop duplicate
    graphs the agent emits in one interaction (B-L20)."""
    try:
        return json.dumps(
            {
                "chart_type": chart_data.get("chart_type", ""),
                "title": chart_data.get("title", ""),
                "labels": chart_data.get("labels", []),
                "datasets": chart_data.get("datasets", []),
            },
            sort_keys=True,
            default=str,
        )
    except (TypeError, ValueError):
        return str(chart_data)


def _graph_is_empty(chart_data: dict) -> bool:
    """A chart with no datasets renders as a blank card — drop it before it
    reaches the client or the saved-graphs table (B-L20)."""
    datasets = chart_data.get("datasets") or []
    if not datasets:
        return True
    return all(not (ds.get("values") or []) for ds in datasets)


def _sanitize_jsonable(value):
    """Replace non-finite floats (NaN/Infinity) with None so every SSE frame
    stays valid JSON — `JSON.parse` in the browser rejects a NaN token and
    silently drops the whole frame (charts, answers)."""
    if isinstance(value, float):
        return None if not math.isfinite(value) else value
    if isinstance(value, dict):
        return {k: _sanitize_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_jsonable(v) for v in value]
    return value


def _flatten_event(event_name: str, data: dict) -> dict:
    handler_map = {
        "session": {"type": "session", "session_id": data.get("session_id", ""), "query_echo": data.get("query_echo", "")},
        "step": {"type": "step", "name": data.get("stage", ""), "description": data.get("label", "")},
        "tents": {"type": "tents", **data},
        "tables": {"type": "tables", **data},
        "plan": {"type": "plan", **data},
        "tool_call": {"type": "tool_call", "tool": data.get("tool", ""), "friendly": data.get("friendly", ""), "detail": data.get("detail", {})},
        "tool_result": {"type": "tool_result", "tool": data.get("tool", ""), "row_count": data.get("row_count"), "columns": data.get("columns", []), "fixes_applied": data.get("fixes_applied", []), "error": data.get("error")},
        "graph": {"type": "graph", **_build_graph_payload(data)},
        "verifier": {"type": "verifier", **data},
        "answer": {"type": "answer", "success": True, "message": data.get("text", ""), "citations": data.get("citations", []), "degraded": data.get("degraded", False)},
        "error": {"type": "error", "code": data.get("code", ""), "message": data.get("message", "")},
        "done": {"type": "done"},
    }
    if event_name in handler_map:
        return handler_map[event_name]
    return {"type": event_name, **data}


def _build_tracking_tag(event_name: str, data: dict, flat: dict) -> dict | None:
    # Maps progress events to a single tracking tag shown live in the chat.
    # Returns None for events that are not progress (answer, done, error, ...).
    if event_name == "session":
        return {"name": "SESSION", "label": "Session started"}
    if event_name == "step":
        return {"name": str(data.get("stage", "")).upper(), "label": data.get("label", "")}
    if event_name == "tents":
        count = len(data.get("tent_ids", []))
        return {"name": "TENTS", "label": f"Selected {count} database{'s' if count != 1 else ''}"}
    if event_name == "tables":
        count = sum(len(s.get("tables", [])) for s in data.get("tables", []))
        return {"name": "TABLES", "label": f"Identified {count} table{'s' if count != 1 else ''}"}
    if event_name == "plan":
        return {"name": "PLAN", "label": "Creating analysis plan"}
    if event_name == "tool_call":
        name = str(data.get("tool", "")).upper()
        return {"name": name, "label": data.get("friendly", "") or name}
    if event_name == "tool_result":
        rc = data.get("row_count")
        label = f"{rc} row{'s' if rc != 1 else ''} returned" if rc is not None else "Query complete"
        return {"name": "RESULT", "label": label}
    if event_name == "graph":
        return {"name": "GRAPH", "label": data.get("title", "") or "Chart generated"}
    if event_name == "verifier":
        return {"name": "VERIFIER", "label": "Answer verified" if data.get("verified") else "Answer corrected"}
    return None


@router.get("/status")
async def chat_status(
    current_user: CurrentUser,
    db: DbSession,
):
    tents = TentCRUD.get_tents_by_company(db, current_user.company_id)
    total_count = len(tents)
    active_count = len([t for t in tents if t.is_active and t.is_connected])

    plan_state = {"blocked": False, "message": None, "over_limits": False}
    if current_user.company_id:
        company = CompanyCRUD.get_by_id(db, current_user.company_id)
        if company:
            CompanyCRUD.sync_plan_grace(db, company)
            SystemNotificationCRUD.notify_plan_grace_warning(
                db, company, CompanyCRUD.get_managers_ids(db, company.company_id)
            )
            plan_state = plan_status(company)

    return {
        "total_count": total_count,
        "active_count": active_count,
        "locked": total_count == 0 or active_count == 0,
        "plan_blocked": plan_state["blocked"],
        "plan_message": plan_state["message"],
        "plan_over_limits": plan_state["over_limits"],
    }


@router.get("/schema-tree")
async def chat_schema_tree(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    """Tents -> tables -> columns for the chat schema helper drawer.

    Mirrors exactly what the pipeline can see (active + connected tents, cached
    schemas) so the drawer never shows a tent/table the agent could not use.
    Column names are returned bare — the M14 `` (e.g., 'VALUE')`` sample
    annotation is stripped for display and for matching user selections against
    the cached schema.
    """
    tents = TentCRUD.get_tents_by_company(db, current_company.company_id)
    connected = [t for t in tents if t.is_active and t.is_connected]
    tree = []
    for tent in connected:
        raw = tent.cached_schema or {}
        data = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
        tables = data.get("tables", {}) if isinstance(data, dict) else {}
        table_list = []
        for name, info in tables.items():
            if isinstance(info, dict):
                columns = info.get("columns") or []
                row_count = info.get("row_count")
            elif isinstance(info, list):
                columns = info
                row_count = None
            else:
                columns = []
                row_count = None
            if isinstance(columns, list):
                columns = [
                    strip_sample_annotation(c) if isinstance(c, str) else c
                    for c in columns
                ]
            table_list.append({
                "name": name,
                "row_count": row_count,
                "columns": columns,
            })
        tree.append({
            "tent_id": tent.db_id,
            "tent_name": tent.db_name,
            "db_type": tent.db_type,
            "tables": table_list,
        })
    return {"tents": tree}


@router.post("")
async def chat_endpoint(
    http_request: Request,
    payload: ChatRequest,
    current_company: RequiredCompany,
    current_user: CurrentUser,
    db: DbSession,
):
    tracing = False
    try:
        tracemalloc.start()
        tracing = True
    except RuntimeError:
        logger.debug("chat.trace | tracemalloc already tracing; skipping per-request trace")
    start_time = time.time()

    if rate_limit_exceeded(
        f"chat:user:{current_user.user_id}",
        max_attempts=30,
        window_seconds=60,
    ):
        raise HTTPException(status_code=429, detail="Too many requests. Please slow down.")

    # Plan-limit enforcement. A downgrade that leaves the company over quota
    # starts a PLAN_GRACE_DAYS grace period; chat stays fully usable during it
    # (no bell, no overlay). Once it expires without the company fixing usage,
    # chat is blocked for the whole company until they upgrade or get within
    # limits. Same HTTP-400 shape as the no-databases guard below.
    CompanyCRUD.sync_plan_grace(db, current_company)
    SystemNotificationCRUD.notify_plan_grace_warning(
        db, current_company, CompanyCRUD.get_managers_ids(db, current_company.company_id)
    )
    plan_state = plan_status(current_company)
    if plan_state["blocked"]:
        SystemNotificationCRUD.notify_plan_over_limit(
            db, current_company, CompanyCRUD.get_managers_ids(db, current_company.company_id)
        )
        raise HTTPException(status_code=400, detail=plan_state["message"])

    tents = TentCRUD.get_tents_by_company(db, current_company.company_id)
    connected = [t for t in tents if t.is_active and t.is_connected]
    if not tents:
        raise HTTPException(status_code=400, detail="No databases found. Please add at least one database in admin settings before using the chat.")
    if not connected:
        raise HTTPException(status_code=400, detail="No active databases found. Check your database connections in admin settings.")

    plan = current_company.plan or "free"
    local_llm_config = decrypt_local_llm_config(
        (current_company.settings or {}).get("local_llm_config") if current_company.settings else None
    )
    local_llm_enabled = bool((local_llm_config or {}).get("enabled", False))
    is_super_admin = current_user.role == UserRole.SUPERADMIN

    if is_super_admin:
        cloud_models = [m for m in ModelConfigCRUD.get_superadmin_usable(db) if m.model_id != LOCAL_MODEL_ID]
    else:
        active_models = ModelConfigCRUD.get_active_for_plan(db, plan)
        cloud_models = [m for m in active_models if m.model_id != LOCAL_MODEL_ID]
    sorted_models = sorted(cloud_models, key=lambda m: m.context_window, reverse=True)
    # B-L6: testing-role models (e.g. whisper) may serve intent/classification
    # tiers but must never become the reasoning primary.
    reasoning_models = [m for m in sorted_models if m.role != ModelRole.TESTING]
    fallback_model_ids = [m.model_id for m in reasoning_models]

    allowed_ids = list(fallback_model_ids)
    # DeepSeek models are honor-selectable even when they are super-admin
    # testing rows (e.g. deepseek-v4-flash). They never enter the default
    # fallback chain, but an explicit pick must route to them. Groq testing
    # rows keep the existing exclusion.
    allowed_ids += [
        m.model_id
        for m in sorted_models
        if _is_deepseek_model(m) and m.model_id not in allowed_ids
    ]
    local_available = False
    if local_llm_enabled:
        local_row = ModelConfigCRUD.get_by_model_id(db, LOCAL_MODEL_ID)
        if is_super_admin:
            local_available = bool(local_row and (local_row.active or local_row.role == ModelRole.TESTING))
        else:
            local_available = bool(
                local_row and local_row.active and isinstance(local_row.plans, list) and plan in local_row.plans
            )
        if local_available:
            allowed_ids.append(LOCAL_MODEL_ID)

    selected_model = payload.model if payload.model in allowed_ids else None

    if not selected_model:
        # B-L5: no silent fallback to a deprecated model constant — surface a clear error.
        if not fallback_model_ids:
            raise HTTPException(
                status_code=400,
                detail="No reasoning-capable models are configured for your plan. Contact your administrator.",
            )
        selected_model = fallback_model_ids[0]

    use_local = local_available and selected_model == LOCAL_MODEL_ID

    session = SessionCRUD.get_active_by_user(db, current_user.user_id)
    if not session:
        session = SessionCRUD.create(db, current_user.user_id)
    else:
        SessionCRUD.check_and_clear_stop_signal(db, session.session_id)
        _forget_stop(session.session_id)

    interaction = InteractionCRUD.create(
        db=db,
        interaction_data=InteractionCreate(session_id=session.session_id),
    )

    event_bus = EventBus()
    event_log = []

    model_specs = _build_model_specs(sorted_models, user_id=str(current_company.company_id), thinking=payload.thinking)
    client = LLMClient(api_key=settings.GROQ_API_KEY, local_llm_config=local_llm_config, model_specs=model_specs)
    reasoning_tier, class_tier = _build_tiers_from_db(
        db, plan, local_llm_enabled=use_local, candidate_models=sorted_models
    )

    if not use_local:
        all_ids = [m.model_id for m in sorted_models]
        reordered = [selected_model] + [m for m in all_ids if m != selected_model]
        reasoning_tier = ModelTier(primary=selected_model, fallbacks=reordered[1:])
        full_flow = _build_full_flow_class_tier(sorted_models, selected_model)
        if full_flow is not None:
            class_tier = full_flow

    model_factory = _build_model_factory(local_llm_config)

    client.reasoning_tier = reasoning_tier
    client.classification_tier = class_tier
    tent_ids = [t.db_id for t in connected]
    schema_cache = build_schema_cache(db, current_company.company_id, tent_ids)
    data_mining = AgentDataMining(db, current_company.company_id)

    connected_tents = [
        {"tent_id": t.db_id, "tent_name": t.db_name}
        for t in connected
    ]

    async def generate():
        pipeline_task = None
        event_bus_sub = event_bus.subscribe()
        sentry_sdk.set_context("chat", {"session_id": session.session_id, "company_id": current_company.company_id})
        sentry_sdk.set_user({"id": str(current_user.user_id)})
        try:
            event_log.append({"type": "user_message", "message": payload.message})

            async def _check_stop():
                # B-L17: in-memory flag first (set by /stop, cheap, never
                # depends on the DB). Then a dedicated short-lived session reads
                # the DB flag FRESH every call: the request-scoped `db` caches
                # the Session row in its identity map, so it would never see the
                # flag the /stop endpoint's session commits. The sync DB read is
                # offloaded to a worker thread so the event loop is never
                # blocked. If the read fails, fall back to the in-memory flag
                # instead of silently reporting "not stopped".
                if _in_memory_stopped(session.session_id):
                    return True

                def _read_stop_flag():
                    with session_scope() as check_db:
                        return SessionCRUD.stop_requested(check_db, current_user.user_id)

                try:
                    return await asyncio.to_thread(_read_stop_flag)
                except Exception:
                    logger.exception("chat.stop_check | session=%s", session.session_id)
                    return _in_memory_stopped(session.session_id)

            last_stop_check = time.monotonic() - 10.0

            def _should_check_stop() -> bool:
                nonlocal last_stop_check
                now = time.monotonic()
                if now - last_stop_check < 1.0:
                    return False
                last_stop_check = now
                return True

            stopped = False

            yield "retry: 3000\n\n"

            async with _chat_semaphore:
                pipeline_task = asyncio.create_task(
                    run_pipeline(
                        client=client,
                        user_query=payload.message,
                        company_name=current_company.company_name,
                        connected_tents=connected_tents,
                        schema_cache=schema_cache,
                        data_mining=data_mining,
                        vector_db=getattr(http_request.app.state, "vector_db", None),
                        event_bus=event_bus,
                        session_id=str(session.session_id),
                        stop_check=_check_stop,
                        model_factory=model_factory,
                        selection=payload.selection,
                    )
                )

            PING_INTERVAL = 2
            live_step_counts: dict[str, int] = {}
            tag_queue: deque[dict] = deque()
            seen_graph_signatures: set[str] = set()
            answer_degraded = False
            llm_failed = False
            answer_sent = False

            def _handle_disconnect() -> None:
                # Client left the page / closed the stream: treat it like a
                # stop — cancel the pipeline so no further LLM tokens are spent
                # on an answer nobody will see. `answer_sent` flips only AFTER
                # the answer SSE frame is handed to the transport, so a
                # disconnect before the frame was delivered is recorded as
                # FAILED (the user never saw the answer); only an answer that
                # actually reached the client is persisted as completed.
                if pipeline_task and not pipeline_task.done():
                    pipeline_task.cancel()
                    logger.info("Client disconnected — pipeline cancelled for session %s", session.session_id)
                if answer_sent:
                    answer_event = next(
                        (e for e in event_log if e.get("type") == "answer"),
                        None,
                    )
                    if answer_event is not None:
                        InteractionCRUD.complete_interaction(
                            db=db,
                            interaction_id=interaction.interaction_id,
                            content={
                                "answer": answer_event.get("message", ""),
                                "event_log": event_log,
                                "degraded": answer_event.get("degraded", False),
                            },
                            steps={},
                            model_used={},
                            performance_data={},
                        )
                        return
                InteractionCRUD.mark_failed(db, interaction.interaction_id)

            while True:
                try:
                    msg = await asyncio.wait_for(event_bus_sub.get(), timeout=PING_INTERVAL)
                except asyncio.TimeoutError:
                    if _should_check_stop() and await _check_stop():
                        stopped = True
                        break
                    yield ": ping\n\n"
                    continue

                ev = msg["event"]
                data = msg.get("data", {})
                if ev == "graph":
                    if _graph_is_empty(data):
                        continue
                    signature = _graph_signature(data)
                    if signature in seen_graph_signatures:
                        continue
                    seen_graph_signatures.add(signature)
                    saved = GraphsCRUD.create(db, data, current_user.user_id)
                    if saved is not None:
                        data["graph_id"] = saved.graph_id
                flat = _flatten_event(ev, data)
                event_log.append(flat)

                if ev == "error" and data.get("code") in _LLM_FAILURE_CODES:
                    llm_failed = True

                tag = _build_tracking_tag(ev, data, flat)
                if tag:
                    tag_queue.append(tag)
                    yield f"data: {json.dumps(_sanitize_jsonable({'type': 'tracking', 'tag': tag}))}\n\n"

                if ev == "tool_call":
                    tool = data.get("tool", "")
                    if tool == "run_sql":
                        live_step_counts["retrieval"] = live_step_counts.get("retrieval", 0) + 1
                    elif tool == "search_knowledge":
                        live_step_counts["advisory"] = live_step_counts.get("advisory", 0) + 1
                    elif tool == "calculate":
                        live_step_counts["math"] = live_step_counts.get("math", 0) + 1
                    elif tool == "make_chart":
                        live_step_counts["graph"] = live_step_counts.get("graph", 0) + 1

                if ev == "done":
                    # B-L14: don't stream `done` here — the metadata event must
                    # precede it, so it is buffered and sent after metadata.
                    break
                elif ev == "answer":
                    flat["meta"] = {"interaction_id": interaction.interaction_id, "agent_steps": live_step_counts}
                    if "citations" in data:
                        flat["meta"]["citations"] = data["citations"]
                    if data.get("degraded"):
                        answer_degraded = True
                    yield f"data: {json.dumps(_sanitize_jsonable(flat))}\n\n"
                    answer_sent = True
                else:
                    yield f"data: {json.dumps(_sanitize_jsonable(flat))}\n\n"

                if _should_check_stop() and await _check_stop():
                    stopped = True
                    break

        except (GeneratorExit, asyncio.CancelledError) as disconnect_exc:
            # Client left the page / closed the stream (GeneratorExit from
            # aclose, or CancelledError when uvicorn cancels the request task
            # after a fetch abort).
            _handle_disconnect()
            event_bus.unsubscribe(event_bus_sub)
            if isinstance(disconnect_exc, asyncio.CancelledError):
                raise
            return
        except Exception as e:
            logger.exception("chat.error | session=%s", session.session_id)
            sentry_sdk.capture_exception(e)
            InteractionCRUD.mark_failed(db, interaction.interaction_id)
            yield f"data: {json.dumps({'type': 'error', 'code': 'pipeline_error', 'message': 'The pipeline failed. Please try again.'})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"
        finally:
            event_bus.unsubscribe(event_bus_sub)

        if pipeline_task is None:
            answer_text, graph_data = "", []
        elif stopped and not pipeline_task.done():
            pipeline_task.cancel()
            try:
                await pipeline_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.debug("chat.stop | pipeline cancellation error", exc_info=True)
            answer_text = STOPPED_ANSWER
            graph_data = []
            if tracing:
                tracemalloc.stop()
        else:
            try:
                answer_text, graph_data = await pipeline_task
            except asyncio.CancelledError:
                _handle_disconnect()
                raise
            except Exception as e:
                logger.exception("chat.pipeline | unexpected failure", exc_info=True)
                sentry_sdk.capture_exception(e)
                InteractionCRUD.mark_failed(db, interaction.interaction_id)
                yield f"data: {json.dumps({'type': 'error', 'code': 'pipeline_error', 'message': 'The pipeline failed. Please try again.'})}\n\n"
                yield f"data: {json.dumps({'type': 'done'})}\n\n"
                return
            if stopped:
                answer_text = STOPPED_ANSWER

        if stopped:
            event_log.append({"type": STOPPED_EVENT, "message": STOPPED_ANSWER})
            try:
                yield f"data: {json.dumps({'type': STOPPED_EVENT, 'message': STOPPED_ANSWER})}\n\n"
            except (GeneratorExit, asyncio.CancelledError) as disconnect_exc:
                _handle_disconnect()
                if isinstance(disconnect_exc, asyncio.CancelledError):
                    raise
                return

        model_used_dict, total_calls = client.get_usage_summary()

        step_counts: dict[str, int] = Counter()
        for entry in event_log:
            if entry.get("type") == "tool_call":
                tool = entry.get("tool", "")
                if tool == "run_sql":
                    step_counts["retrieval"] += 1
                elif tool == "search_knowledge":
                    step_counts["advisory"] += 1
                elif tool == "calculate":
                    step_counts["math"] += 1
                elif tool == "make_chart":
                    step_counts["graph"] += 1

        response_time = round(time.time() - start_time, 2)
        peak_mem = 0
        if tracing:
            _, peak_mem = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        memory_usage_mb = round(peak_mem / (1024 * 1024), 2)

        event_log.append({
            "type": "metadata",
            "interaction_id": interaction.interaction_id,
            "response_time": response_time,
            "api_call_count": total_calls,
            "model_used": model_used_dict,
            "memory_usage_mb": memory_usage_mb,
        })

        saved_graph_signatures: set[str] = set()
        for graph_config in (graph_data or []):
            if _graph_is_empty(graph_config):
                continue
            signature = _graph_signature(graph_config)
            if signature in seen_graph_signatures or signature in saved_graph_signatures:
                continue
            saved_graph_signatures.add(signature)
            GraphsCRUD.create(db, graph_config, current_user.user_id)

        InteractionCRUD.complete_interaction(
            db=db,
            interaction_id=interaction.interaction_id,
            content={"answer": answer_text, "event_log": event_log, "degraded": answer_degraded},
            steps=dict(step_counts),
            model_used=model_used_dict,
            performance_data=Performance(
                response_time=response_time,
                api_call_count=total_calls,
                memory_usage=memory_usage_mb,
            ),
        )

        ModelUsageDailyCRUD.record_usage(db, interaction)

        if llm_failed:
            InteractionCRUD.mark_failed(db, interaction.interaction_id)

        dashboard_bus = http_request.app.state.event_bus
        await dashboard_bus.publish("dashboard_update", {})

        # B-L14: metadata must reach the client BEFORE `done`, because clients
        # treat `done` as the terminal event and ignore anything after it.
        yield f"data: {json.dumps({'type': 'metadata', 'interaction_id': interaction.interaction_id, 'response_time': response_time, 'api_call_count': total_calls, 'model_used': model_used_dict, 'memory_usage_mb': memory_usage_mb})}\n\n"
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"})


@router.post("/stop")
async def stop_chat(
    current_user: CurrentUser,
    db: DbSession,
):
    session = SessionCRUD.get_active_by_user(db, current_user.user_id)
    if session:
        SessionCRUD.set_stop_signal(db, session.session_id)
        _remember_stop(session.session_id)
    return {"success": True, "message": "Stop signal sent."}


@router.get("/history")
async def get_chat_history(
    current_user: CurrentUser,
    db: DbSession,
):
    interactions = InteractionCRUD.get_entire_user_history(db, current_user.user_id, current_user.chat_cleared_at)
    history = [
        {
            "interaction_id": i.interaction_id,
            "answer":         (i.interaction_content or {}).get("answer", ""),
            "event_log":      (i.interaction_content or {}).get("event_log", []),
            "degraded":       (i.interaction_content or {}).get("degraded", False),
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


@router.post("/clear")
async def clear_chat(
    current_user: CurrentUser,
    db: DbSession,
):
    user = UserCRUD.mark_chat_cleared(db, current_user.user_id)
    cleared_at = user.chat_cleared_at.isoformat() if user and user.chat_cleared_at else None
    return create_response(True, data={"cleared_at": cleared_at})


@router.post("/feedback/{interaction_id}")
async def submit_feedback(
    interaction_id: int,
    feedback: bool,
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    result = InteractionCRUD.set_feedback(db, interaction_id, feedback, current_company.company_id)
    if not result:
        raise HTTPException(status_code=404, detail="Interaction not found.")
    return create_response(True, "Feedback recorded.")
