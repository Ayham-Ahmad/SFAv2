import time
import asyncio
import inspect
import logging

from .exceptions import (
    LocalLLMError,
    HardLLMError,
    AgentCorrectableError,
    AgentError,
    BudgetExhaustedError,
)
from .llm_client import LLMClient
from .agents import run_intent, run_tents, run_tables, run_planner, run_verifier, run_lookup, run_formatter
from .reasoning_loop import run_reasoning_agent
from .schema_context import (
    build_schema_context,
    strip_sample_annotation,
    tent_tables,
)
from .contracts import (
    Complexity,
    Intent,
    Specialist,
    SchemaSelection,
    TableSelection,
    TablesResult,
    TentsResult,
)
from .specialists import get_profile
from .streaming import EventBus
from .metrics import metrics
from .constants import PIPELINE_TIMEOUT_SECONDS, STOPPED_ANSWER

logger = logging.getLogger("sfa.pipeline")


def resolve_selection(
    selection: SchemaSelection | None,
    schema_cache: dict[int, dict],
) -> dict | None:
    """Validate a user's drawer selection against the live schema cache.

    Returns a dict with ``tents_result`` / ``tables_result`` / ``columns``, or
    None when the selection resolves to nothing usable (caller then runs the
    normal tents/tables stages). Tents the user checked but that are no longer
    active/connected are dropped; a checked tent without a table pick keeps its
    full schema (the user chose "use all its tables").
    """
    if selection is None:
        return None

    explicit: set[int] = set(selection.tent_ids or [])
    explicit.update((selection.tables or {}).keys())
    explicit.update((selection.columns or {}).keys())

    ordered = [tid for tid in (selection.tent_ids or []) if tid in schema_cache]
    ordered += [tid for tid in sorted(explicit) if tid in schema_cache and tid not in ordered]
    if not ordered:
        return None

    chosen_tables = selection.tables or {}
    tables_by_tent: dict[int, list[str]] = {}
    for tid in ordered:
        entry = schema_cache.get(tid)
        real = set(tent_tables(entry)) if isinstance(entry, dict) else set()
        picked = [t for t in (chosen_tables.get(tid) or []) if t in real]
        tables_by_tent[tid] = picked or sorted(real)

    columns = selection.columns or {}
    return {
        "tents_result": TentsResult(tent_ids=ordered),
        "tables_result": TablesResult(
            tables=[
                TableSelection(tent_id=tid, tables=tbls)
                for tid, tbls in tables_by_tent.items()
            ]
        ),
        "columns": columns,
    }


def _build_schema_selection(
    tents_result: TentsResult,
    tables_result: TablesResult,
    schema_cache: dict[int, dict],
) -> tuple[dict[int, list[str]], dict[int, dict]]:
    """Reconcile tables vs tents and filter the schema down to the selection.

    Shared by the normal (LLM) and user-selection paths so both produce the
    same selected_tables / filtered_schema shapes downstream.
    """
    selected_tables: dict[int, list[str]] = {}
    for sel in tables_result.tables:
        tent_id = sel.tent_id
        if tent_id not in tents_result.tent_ids:
            logger.warning(
                "pipeline.tables_reconcile | drop=selection for tent %s not selected by tents stage | tents=%s",
                tent_id, tents_result.tent_ids,
            )
            continue
        selected_tables[tent_id] = list(sel.tables)
    for tent_id in tents_result.tent_ids:
        if tent_id not in selected_tables:
            full = schema_cache.get(tent_id, {})
            if not isinstance(full, dict):
                full = {}
            tables = list(tent_tables(full).keys())
            logger.warning(
                "pipeline.tables_reconcile | fallback=all tables for tent %s (no tables selection)",
                tent_id,
            )
            selected_tables[tent_id] = tables

    # Filter schema down to selected tables, keeping each tent's db meta
    # (dialect / db_type) so the model knows what kind of database it is.
    filtered_schema: dict[int, dict] = {}
    for tent_id, table_names in selected_tables.items():
        full = schema_cache.get(tent_id, {})
        if not isinstance(full, dict):
            full = {}
        tables = {name: full[name] for name in table_names if name in full}
        entry = dict(tables)
        entry["dialect"] = full.get("dialect", "sqlite")
        entry["db_type"] = full.get("db_type")
        filtered_schema[tent_id] = entry
    return selected_tables, filtered_schema


def _apply_column_selection(
    filtered_schema: dict[int, dict],
    columns: dict[int, dict[str, list[str]]],
) -> dict[int, dict]:
    """Trim each table's schema-context columns to the user's checked columns.

    Cached column strings may carry an M14 sample annotation (``revenue (e.g.,
    '15000')``); the user selects the bare name, so matching strips the
    annotation. Unmatched cached columns are dropped so the loop cannot
    hallucinate columns outside the user's pick.
    """

    def _bare_name(col) -> str:
        return strip_sample_annotation(col) if isinstance(col, str) else col

    for tent_id, table_columns in columns.items():
        entry = filtered_schema.get(tent_id)
        if not isinstance(entry, dict):
            continue
        for table_name, wanted in table_columns.items():
            if table_name not in entry:
                continue
            wanted_set = set(wanted)
            info = entry[table_name]
            if isinstance(info, dict):
                existing = info.get("columns") or []
                if isinstance(existing, list):
                    info["columns"] = [
                        c for c in existing if _bare_name(c) in wanted_set
                    ]
            elif isinstance(info, list):
                entry[table_name] = [
                    c for c in info if _bare_name(c) in wanted_set
                ]
    return filtered_schema


async def run_pipeline(
    client: LLMClient,
    user_query: str,
    company_name: str,
    connected_tents: list[dict],
    schema_cache: dict[int, dict],
    data_mining,
    vector_db=None,
    event_bus: EventBus | None = None,
    session_id: str | None = None,
    stop_check=None,
    model_factory=None,
    selection: SchemaSelection | None = None,
) -> tuple[str, list[dict]]:
    """Run the pipeline under a total deadline (M13).

    Only per-call timeouts existed before; a runaway ANALYSIS run could hold the
    SSE stream for 30+ minutes. `_run_pipeline` does the real work and emits
    events; this wrapper enforces `PIPELINE_TIMEOUT_SECONDS` and turns a timeout
    into a graceful error event + answer.
    """
    if event_bus is None:
        event_bus = EventBus()

    start = time.monotonic()
    try:
        return await asyncio.wait_for(
            _run_pipeline(
                client, user_query, company_name, connected_tents, schema_cache,
                data_mining, vector_db, event_bus, session_id, stop_check, model_factory,
                selection,
            ),
            timeout=PIPELINE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.error(
            "pipeline.timeout | duration=%.1fs | limit=%ss",
            time.monotonic() - start, PIPELINE_TIMEOUT_SECONDS,
        )
        metrics.inc("pipeline_timeout")
        await _emit(event_bus, "error", {
            "code": "PIPELINE_TIMEOUT",
            "message": "The request took too long and was stopped.",
        })
        await _emit(event_bus, "done", {})
        return "The request took too long and was stopped.", []


async def _run_pipeline(
    client: LLMClient,
    user_query: str,
    company_name: str,
    connected_tents: list[dict],
    schema_cache: dict[int, dict],
    data_mining,
    vector_db=None,
    event_bus: EventBus | None = None,
    session_id: str | None = None,
    stop_check=None,
    model_factory=None,
    selection: SchemaSelection | None = None,
) -> tuple[str, list[dict]]:
    if event_bus is None:
        event_bus = EventBus()

    start = time.monotonic()
    metrics.inc("pipeline_request_total")

    await _emit(event_bus, "session", {
        "session_id": session_id or "",
        "query_echo": user_query,
    })

    async def stopped():
        if stop_check is None:
            return False
        try:
            result = stop_check()
            if inspect.isawaitable(result):
                result = await result
            return bool(result)
        except Exception:
            logger.warning("pipeline.stop_check | err", exc_info=True)
            return False

    try:
        if await stopped():
            logger.info("pipeline.stopped | duration=%.1fs | stage=start", time.monotonic() - start)
            return STOPPED_ANSWER, []

        # ── Stage 1: Intent ────────────────────────────────────────────────
        intent_result = await run_intent(client, user_query)
        metrics.inc("pipeline_stage_intent", {"intent": intent_result.intent.value})

        if intent_result.intent != Intent.FINANCIAL:
            answer = intent_result.canned_response or "I'm here to help you explore the data in your connected business databases."
            await _emit(event_bus, "answer", {"text": answer, "verified": True})
            await _emit(event_bus, "done", {})
            return answer, []

        if await stopped():
            logger.info("pipeline.stopped | duration=%.1fs | stage=intent", time.monotonic() - start)
            return STOPPED_ANSWER, []

        # NONE never reaches the pipeline (intent agent always returns a real
        # complexity); LOOKUP is the safe fallback for anything unexpected.
        complexity = intent_result.complexity if intent_result.complexity != Complexity.NONE else Complexity.LOOKUP
        if complexity == Complexity.LOOKUP:
            logger.info("pipeline.complexity_fallback | NONE->LOOKUP")
        metrics.inc("pipeline_complexity", {"complexity": complexity.value})

        # SFAv2: the orchestrator routes the query to a specialist agent. The
        # specialist selects the tool set, budget, and prompt addendum for the
        # reasoning loop.
        specialist = intent_result.specialist or Specialist.FUNDAMENTAL
        profile = get_profile(specialist)
        metrics.inc("pipeline_specialist", {"specialist": profile.name.value})
        logger.info("pipeline.specialist | specialist=%s", profile.name.value)
        await _emit(event_bus, "specialist", {
            "specialist": profile.name.value,
            "label": profile.label,
        })

        # ── Stage 3: Tents ──────────────────────────────────────────────────
        # SFAv2 schema helper: when the user pre-selected tents/tables/columns
        # in the drawer, the selection replaces the tents + tables LLM stages
        # (token savings). resolve_selection validates it against the live
        # schema cache; when nothing valid remains the normal agents run.
        resolved = resolve_selection(selection, schema_cache)
        if resolved is not None:
            tents_result = resolved["tents_result"]
            tables_result = resolved["tables_result"]
            await _emit(event_bus, "step", {"stage": "tents", "label": "Using your selected databases"})
            metrics.inc("pipeline_stage_tents_selected", amount=len(tents_result.tent_ids))
            metrics.inc("pipeline_stage_skipped", {"stage": "tents"})
            await _emit(event_bus, "tents", tents_result.model_dump())
            await _emit(event_bus, "step", {"stage": "tables", "label": "Using your selected tables"})
            metrics.inc("pipeline_stage_skipped", {"stage": "tables"})
            await _emit(event_bus, "tables", tables_result.model_dump())
            logger.info(
                "pipeline.selection | used | tents=%s | tables=%s | columns=%s",
                tents_result.tent_ids,
                {s.tent_id: s.tables for s in tables_result.tables},
                bool(resolved["columns"]),
            )
        else:
            await _emit(event_bus, "step", {"stage": "tents", "label": "Selecting relevant databases"})
            tents_result = await run_tents(client, user_query, connected_tents)
            metrics.inc("pipeline_stage_tents_selected", amount=len(tents_result.tent_ids))
            await _emit(event_bus, "tents", tents_result.model_dump())

            # ── Stage 4: Tables ─────────────────────────────────────────────
            await _emit(event_bus, "step", {"stage": "tables", "label": "Identifying relevant tables"})
            selected_schema = {
                tid: tent_tables(schema_cache.get(tid, {}))
                for tid in tents_result.tent_ids
            }
            tables_result = await run_tables(client, user_query, selected_schema)
            await _emit(event_bus, "tables", tables_result.model_dump())

        # Reconcile the Tables result with the Tents result. The Tables stage
        # may return selections for a tent the Tents stage did not pick, or
        # omit a tent the Tents stage did pick — trusting that result verbatim
        # left the selected tent with an empty schema, so the model
        # hallucinated table names ("relation data does not exist"). Only keep
        # selections for tents the Tents stage selected, and for any selected
        # tent without a table selection fall back to its full schema. This
        # runs identically for the LLM path and the user-selection path.
        selected_tables, filtered_schema = _build_schema_selection(
            tents_result, tables_result, schema_cache
        )
        if resolved is not None:
            filtered_schema = _apply_column_selection(
                filtered_schema, resolved["columns"]
            )
        metrics.inc(
            "pipeline_stage_tables_selected",
            amount=sum(len(v) for v in selected_tables.values()),
        )

        # Per-tent table allowlist threaded into the loop's run_sql boundary so
        # the model can only query tables the schema stages selected.
        allowed_tables = selected_tables

        schema_context = build_schema_context(filtered_schema, user_query)

        if await stopped():
            logger.info("pipeline.stopped | duration=%.1fs | stage=tables", time.monotonic() - start)
            return STOPPED_ANSWER, []

        # ── Stage 5a: LOOKUP shortcut ──────────────────────────────────────
        if complexity == Complexity.LOOKUP:
            # Nothing to query — no tables were selected for any tent. Short
            # circuit before any LLM call so the model can never hallucinate
            # table names against an empty schema.
            if not any(tables for tables in filtered_schema.values()):
                logger.info("pipeline.lookup_skip | reason=no tables selected")
                await _emit(event_bus, "step", {"stage": "lookup", "label": "Checking database contents"})
                empty_answer = (
                    "The selected database has no tables to query. "
                    "Add data and refresh the schema before asking questions."
                )
                await _emit(event_bus, "answer", {"text": empty_answer, "verified": False})
                await _emit(event_bus, "done", {})
                return empty_answer, []

            metrics.inc("pipeline_stage_lookup")
            await _emit(event_bus, "step", {"stage": "lookup", "label": "Answering lookup query"})
            try:
                lookup_result = await run_lookup(
                    client, user_query, schema_context, data_mining,
                    tent_ids=tents_result.tent_ids,
                    tier=client.reasoning_tier,
                    schema_cache=filtered_schema,
                    allowed_tables=allowed_tables,
                    event_bus=event_bus,
                )
            except LocalLLMError:
                raise
            except Exception as e:
                logger.exception("pipeline.lookup | err=%s", e)
                await _emit(event_bus, "error", {"code": "LOOKUP_FAILED", "message": str(e)})
                await _emit(event_bus, "done", {})
                return f"Lookup query failed: {e}", []
            final_answer = _clean_text(lookup_result.answer)
            # B-L13: never claim verified=True without checking the retrieved
            # data. run_verifier with LOOKUP complexity runs only the
            # deterministic numeric gate (no extra LLM call).
            tool_outputs = [lookup_result.tool_output] if lookup_result.tool_output else []
            generated_graphs = []
            final_answer = await _format_final(client, final_answer)
            verifier_result = await run_verifier(
                client=client,
                query=user_query,
                proposed_answer=final_answer,
                tool_outputs=tool_outputs,
                complexity=Complexity.LOOKUP,
                charts=[],
            )
            if not verifier_result.verified and verifier_result.issues:
                corrected = await _format_final(
                    client,
                    final_answer,
                    corrective=verifier_result.issues,
                    context=_build_verify_context(tool_outputs, []),
                )
                if isinstance(corrected, str) and corrected and corrected != final_answer:
                    re_result = await run_verifier(
                        client=client,
                        query=user_query,
                        proposed_answer=corrected,
                        tool_outputs=tool_outputs,
                        complexity=Complexity.LOOKUP,
                        charts=[],
                    )
                    if re_result.verified:
                        final_answer = corrected
                        verifier_result = re_result
            await _emit(event_bus, "verifier", verifier_result.model_dump())
            await _emit(event_bus, "answer", {
                "text": final_answer,
                "verified": verifier_result.verified,
                "degraded": False,
            })
            await _emit(event_bus, "done", {})
            total_time = time.monotonic() - start
            logger.info("pipeline.done | duration=%.1fs | complexity=LOOKUP (shortcut) | verified=%s", total_time, verifier_result.verified)
            return final_answer, generated_graphs

        # ── Stage 5: Planner ────────────────────────────────────────────────
        plan_steps = ""
        if complexity in (Complexity.COMPUTATION, Complexity.ANALYSIS):
            await _emit(event_bus, "step", {"stage": "planner", "label": "Creating analysis plan"})
            plan_result = await run_planner(client, user_query, complexity, schema_context)
            if plan_result is not None:
                plan_steps = "\n".join(
                    f"Step {s.step_number}: [{s.tool.value}] {s.goal}"
                    for s in plan_result.steps
                )
                await _emit(event_bus, "plan", {"steps": plan_steps})

        # ── Stage 6: Reasoning Loop ─────────────────────────────────────────
        await _emit(event_bus, "step", {"stage": "loop", "label": "Analyzing data"})
        loop_start = time.monotonic()
        graph_queue = event_bus.subscribe()
        final_answer, prior_tool_results, model_exhausted, degraded = await run_reasoning_agent(
            client=client,
            user_query=user_query,
            complexity=complexity,
            company_name=company_name,
            schema_context=schema_context,
            plan=plan_steps,
            data_mining=data_mining,
            vector_db=vector_db,
            schema_cache=schema_cache,
            allowed_tables=allowed_tables,
            event_bus=event_bus,
            stop_check=stop_check,
            connected_tents=connected_tents,
            model_factory=model_factory,
            specialist=specialist,
        )
        generated_graphs = _drain_graphs(graph_queue)
        metrics.observe("pipeline_loop_duration_seconds", time.monotonic() - loop_start)

        if model_exhausted:
            metrics.inc("pipeline_loop_model_exhausted")
            total_time = time.monotonic() - start
            logger.error("pipeline.model_exhausted | duration=%.1fs | complexity=%s", total_time, complexity.value)
            await _emit(event_bus, "error", {
                "code": "ALL_MODELS_EXHAUSTED",
                "message": "All AI models are currently unavailable. Please try again in a moment.",
            })
            await _emit(event_bus, "done", {})
            return final_answer, generated_graphs

        if await stopped():
            logger.info("pipeline.stopped | duration=%.1fs | stage=post-loop", time.monotonic() - start)
            return STOPPED_ANSWER, generated_graphs

        # ── Stage 7: Final answer + Verifier ────────────────────────────────
        final_answer = _strip_json_blocks(final_answer)
        final_answer = _clean_text(final_answer)

        # The verifier agent judges the loop's draft before any formatting: it
        # runs on the CLEANED text, not the formatted text, so a wrong figure
        # in the draft is caught before the formatter re-emits it. If the
        # verifier flags claims, one corrective format pass is fed the flagged
        # claims and the retrieved data; the corrected text is adopted only
        # when the verifier then approves it. The verifier itself never
        # rewrites. The presentation formatter runs LAST so the final window
        # sees exactly what ships.
        await _emit(event_bus, "step", {"stage": "verifier", "label": "Verifying answer"})
        verifier_result = await run_verifier(
            client=client,
            query=user_query,
            proposed_answer=final_answer,
            tool_outputs=prior_tool_results,
            complexity=complexity,
            charts=generated_graphs,
        )
        if not verifier_result.verified and verifier_result.issues:
            corrected = await _format_final(
                client,
                final_answer,
                corrective=verifier_result.issues,
                context=_build_verify_context(prior_tool_results, generated_graphs),
            )
            if isinstance(corrected, str) and corrected and corrected != final_answer:
                re_result = await run_verifier(
                    client=client,
                    query=user_query,
                    proposed_answer=corrected,
                    tool_outputs=prior_tool_results,
                    complexity=complexity,
                    charts=generated_graphs,
                )
                if re_result.verified:
                    final_answer = corrected
                    verifier_result = re_result
        await _emit(event_bus, "verifier", verifier_result.model_dump())
        final_answer = await _format_final(client, final_answer)

        citations = []

        total_time = time.monotonic() - start
        logger.info("pipeline.done | duration=%.1fs | complexity=%s", total_time, complexity.value)

        await _emit(event_bus, "answer", {
            "text": final_answer,
            "verified": verifier_result.verified,
            "citations": citations,
            "degraded": degraded,
        })
        await _emit(event_bus, "done", {})

        return final_answer, generated_graphs

    except LocalLLMError as e:
        await _emit(event_bus, "error", {"code": e.code, "message": str(e)})
        await _emit(event_bus, "done", {})
        return str(e), []
    except BudgetExhaustedError as e:
        logger.error("pipeline.budget_exhausted | err=%s", e)
        await _emit(event_bus, "error", {
            "code": "BUDGET_EXHAUSTED",
            "message": str(e),
        })
        await _emit(event_bus, "done", {})
        return str(e), []
    except (HardLLMError, AgentCorrectableError, AgentError) as e:
        logger.error("pipeline.llm_failed | err=%s", e)
        await _emit(event_bus, "error", {
            "code": "LLM_FAILED",
            "message": "The system encountered an error processing your request. Please try again.",
        })
        await _emit(event_bus, "done", {})
        return "The system encountered an error processing your request. Please try again.", []


async def _emit(event_bus: EventBus, event: str, data: dict) -> None:
    try:
        await event_bus.publish(event, data)
    except Exception:
        logger.warning("pipeline.emit | event=%s | err=emit failed", event, exc_info=True)


def _drain_graphs(queue: asyncio.Queue) -> list[dict]:
    graphs = []
    while not queue.empty():
        try:
            msg = queue.get_nowait()
            if msg.get("event") == "graph":
                data = msg.get("data", {})
                if isinstance(data, dict) and "chart_type" in data:
                    graphs.append(data)
        except asyncio.QueueEmpty:
            break
    return graphs


_INVISIBLE_CHARS = str.maketrans({
    0x202f: " ",  # NARROW NO-BREAK SPACE
    0x200b: "",   # ZERO WIDTH SPACE
    0x200c: "",   # ZERO WIDTH NON-JOINER
    0x200d: "",   # ZERO WIDTH JOINER
    0xfeff: "",   # ZERO WIDTH NO-BREAK SPACE (BOM)
    0x00a0: " ",  # NO-BREAK SPACE
})


async def _format_final(
    client,
    text: str,
    corrective: list[str] | None = None,
    context: str | None = None,
) -> str:
    """Post-process a final answer through the formatting agent.

    ``corrective`` + ``context`` forward verifier-flagged claims and the
    retrieved data so a re-format pass can fix wrong figures.

    Formatting is a presentation step only: if the formatter model is
    unavailable or returns nothing usable, the original text is kept so the
    user always gets an answer.
    """
    try:
        formatted = await run_formatter(client, text, corrective=corrective, context=context)
        return formatted if isinstance(formatted, str) else text
    except Exception:
        logger.warning("pipeline.formatter | fallback=original text", exc_info=True)
        return text


def _build_verify_context(tool_outputs: list[dict], charts: list[dict]) -> str:
    """Compact view of the retrieved data for the corrective format pass —
    mirrors what the verifier's adjudication/LLM passes see."""
    try:
        from .agents.verifier import _build_adjudication_context

        return _build_adjudication_context(tool_outputs, charts)
    except Exception:
        logger.warning("pipeline.verify_context | context unavailable", exc_info=True)
        return ""


def _clean_text(text: str) -> str:
    return text.translate(_INVISIBLE_CHARS)


def _strip_json_blocks(text: str) -> str:
    lines = text.split("\n")
    result = []
    depth = 0
    in_block = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.lower().startswith("```json"):
            body = []
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                body.append(lines[j])
                j += 1
            first_content = next((b.strip() for b in body if b.strip()), "")
            if not first_content or first_content.startswith(("{", "[")):
                # The fence held JSON (a chart spec or similar) or was already
                # empty. Strip the whole block INCLUDING the fence markers, so
                # the answer never shows an empty ```json code block.
                i = j + 1 if j < len(lines) else len(lines)
                continue
            result.append(line)
            i += 1
            continue

        if not in_block and stripped.startswith("{"):
            depth = 0
            for ch in stripped:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            if depth <= 0:
                i += 1
                continue
            in_block = True
            i += 1
            continue
        if in_block:
            for ch in stripped:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            if depth <= 0:
                in_block = False
            i += 1
            continue
        result.append(line)
        i += 1
    return "\n".join(result)
