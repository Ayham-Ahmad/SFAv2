import asyncio
import inspect
import json
import logging

from pydantic import ValidationError

from ..exceptions import (
    LocalLLMError,
    AgentCorrectableError,
    HardLLMError,
    HardAccountError,
    BudgetExhaustedError,
)
from ..llm_client import LLMClient
from ..llm_client.client import REASONING_EFFORT_MAP
from ..tools import ToolsManager, get_allowed_tools
from ..tools.manager import ToolCall, ToolResult
from ..contracts import (
    Complexity,
    RetrievalArgs,
    MathArgs,
    GraphArgs,
    AdvisoryArgs,
    SelectTentsArgs,
    SelectTablesArgs,
)
from ..prompts.reasoning_loop import build_loop_system_prompt, build_dialect_notes
from ..agents.verifier import _deterministic_numeric_check
from ..metrics import metrics
from ..constants import STOPPED_ANSWER
from .state import LoopState
from .budget import should_continue, get_budget
from .repetition_guard import RepetitionGuard

logger = logging.getLogger("sfa.loop")

MAX_VERIFICATION_RETRIES = 2

VALIDATION_MODELS = {
    "run_sql": RetrievalArgs,
    "calculate": MathArgs,
    "make_chart": GraphArgs,
    "search_knowledge": AdvisoryArgs,
    "select_tents": SelectTentsArgs,
    "select_tables": SelectTablesArgs,
}

QUERY_NUDGE = (
    "You have not queried any data yet. Call run_sql to retrieve data, or if "
    "the schema does not cover your query use select_tables / select_tents to "
    "re-select the relevant tables or databases first."
)

SQL_ERROR_NUDGE = (
    "Your last SQL query failed — the requested table or column is not in the "
    "currently selected schema. Do not conclude the data does not exist yet: "
    "call select_tables (for that tent) or select_tents (to widen the database "
    "selection) to expand the schema, then retry with corrected SQL."
)


def _deepest_sql(prov: dict | None) -> dict | None:
    """Walk a provenance chain to the underlying run_sql provenance entry."""
    seen = 0
    while prov and seen < 10:
        if prov.get("sql") is not None:
            return prov
        prov = prov.get("source_provenance")
        seen += 1
    return None


def _graph_provenance(source: dict | None) -> dict | None:
    """Resolve the provenance dict for a chart's source prior result."""
    if not source:
        return None
    prov = source.get("provenance") or {}

    base = _deepest_sql(prov)
    expression = prov.get("expression")

    if expression is not None and base is not None:
        source_type = "sql+math"
    elif expression is not None:
        source_type = "math"
    elif base is not None:
        source_type = "sql"
    else:
        source_type = None

    return {
        "tent_id": (prov.get("tent_id") or (base or {}).get("tent_id")),
        "tables": (prov.get("tables") or (base or {}).get("tables") or []),
        "columns": prov.get("columns") or [],
        "source_type": source_type,
        "source_query": (base or {}).get("sql"),
        "source_expression": expression,
    }


def _extract_reasoning(choice) -> str | None:
    try:
        return getattr(choice, "reasoning", None)
    except Exception:
        return None


async def run_loop(
    client: LLMClient,
    user_query: str,
    complexity: Complexity,
    company_name: str,
    schema_context: str,
    plan: str,
    data_mining,
    vector_db=None,
    schema_cache: dict[int, dict] | None = None,
    allowed_tables: dict[int, list[str]] | None = None,
    event_bus=None,
    stop_check=None,
    connected_tents: list[dict] | None = None,
) -> tuple[str, list[dict], bool, bool]:
    logger.info("loop.start | complexity=%s", complexity.value)

    system_prompt = build_loop_system_prompt(
        company_name=company_name,
        schema_context=schema_context,
        plan_steps=plan or "",
        complexity=complexity.value,
        dialect_notes=build_dialect_notes(schema_cache),
        available_tents=sorted((allowed_tables or {}).keys()),
    )

    tools_manager = ToolsManager(
        data_mining=data_mining,
        vector_db=vector_db,
        schema_cache=schema_cache or {},
        allowed_tables=allowed_tables,
        client=client,
        connected_tents=connected_tents,
    )

    state = LoopState(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_query},
        ]
    )

    guard = RepetitionGuard()
    soft_point, ceiling = get_budget(complexity)
    reasoning_effort = REASONING_EFFORT_MAP.get(complexity.value.lower(), "low")

    while should_continue(state, complexity):
        if stop_check is not None:
            try:
                result = stop_check()
                if inspect.isawaitable(result):
                    result = await result
                if result:
                    state.stop_requested = True
            except Exception:
                logger.warning("loop.stop_check | err", exc_info=True)

        if state.stop_requested:
            logger.info("loop.stop_requested | iter=%d", state.iteration)
            return STOPPED_ANSWER, state.prior_tool_results, False, state.degraded

        state.iteration += 1
        logger.info("loop.iter | %d/%d", state.iteration, ceiling)
        metrics.inc("pipeline_loop_iteration")

        allowed_tools = get_allowed_tools(complexity)

        try:
            if state.iteration > soft_point and not state.any_successful_retrieval:
                response = await _force_tool_call(
                    client, state.messages, reasoning_effort, complexity,
                    QUERY_NUDGE,
                )
            elif state.iteration >= ceiling and complexity != Complexity.LOOKUP:
                response = await _force_tool_call(
                    client, state.messages, reasoning_effort, complexity,
                    "You are running out of iterations. Focus on what you know and conclude.",
                )
            else:
                response = await client.complete_with_tools(
                    tier=client.reasoning_tier,
                    messages=state.messages,
                    tools=allowed_tools,
                    reasoning_effort=reasoning_effort,
                    include_reasoning=True,
                )
        except LocalLLMError:
            raise
        except HardAccountError:
            raise
        except BudgetExhaustedError:
            raise
        except AgentCorrectableError as e:
            logger.warning("loop.llm_error | iter=%d | err=%s", state.iteration, e)
            state.messages.append({
                "role": "user",
                "content": (
                    "Your last tool call could not be processed: "
                    f"{e}. Correct the error and try again."
                ),
            })
            if state.llm_error_count >= 3:
                logger.error("loop.too_many_llm_errors | iter=%d | count=%d", state.iteration, state.llm_error_count)
                return _fallback_answer(state), state.prior_tool_results, True, state.degraded
            state.llm_error_count += 1
            continue
        except (HardLLMError, Exception) as e:
            logger.error("loop.fatal | iter=%d | err=%s", state.iteration, e)
            return _fallback_answer(state), state.prior_tool_results, True, state.degraded

        choice = response.choices[0].message if response.choices else None
        if choice is None:
            logger.warning("loop.empty_response | iter=%d", state.iteration)
            continue

        assistant_msg = {"role": "assistant"}
        if choice.content:
            assistant_msg["content"] = choice.content
        if choice.tool_calls:
            assistant_msg["tool_calls"] = [
                _serialize_tool_call(tc) for tc in choice.tool_calls
            ]
        state.messages.append(assistant_msg)

        if choice.tool_calls:
            await _process_tool_calls(
                choice.tool_calls, tools_manager, state, guard, complexity, event_bus=event_bus,
            )

            if state.sql_errored and not state.successful_retrieval:
                # Phase 4: no longer a hard stop. The model may still recover by
                # calling select_tables / select_tents to widen the schema and
                # retrying; the budget + repetition guard + structural gate still
                # bound the loop.
                logger.info("loop.sql_errored | iter=%d | advising schema expansion", state.iteration)
                if not any(
                    isinstance(m, dict) and m.get("role") == "user"
                    and m.get("content", "").startswith("Your last SQL query failed")
                    for m in state.messages
                ):
                    state.messages.append({
                        "role": "user",
                        "content": SQL_ERROR_NUDGE,
                    })
                continue
        else:
            if not state.any_successful_retrieval:
                logger.info("loop.structural_block | iter=%d | model answered without any data", state.iteration)
                state.messages.append({
                    "role": "user",
                    "content": (
                        "No data was retrieved this conversation. You must call run_sql "
                        "before providing a final answer."
                    ),
                })
                continue

            if choice.content and len(choice.content.strip()) > 10:
                # Deterministic numeric check as an inline loop-exit gate
                # (Phase 1c): catch hallucinated numbers before the answer
                # leaves the loop, bounded so a stubborn model can't burn the
                # whole budget on feedback rounds.
                if isinstance(choice.content, str) and state.verification_feedback_count < MAX_VERIFICATION_RETRIES:
                    issues = _deterministic_numeric_check(choice.content, state.prior_tool_results)
                    if issues:
                        state.verification_feedback_count += 1
                        logger.info(
                            "loop.verification_feedback | iter=%d | round=%d | issues=%s",
                            state.iteration, state.verification_feedback_count, issues,
                        )
                        state.messages.append({
                            "role": "user",
                            "content": (
                                "Your answer could not be verified against the retrieved data: "
                                + "; ".join(issues)
                                + " Re-check the retrieved data and correct your answer."
                            ),
                        })
                        continue

                state.final_answer = choice.content
                logger.info("loop.answer | iter=%d | len=%d", state.iteration, len(state.final_answer))
                return state.final_answer, state.prior_tool_results, False, state.degraded

            state.messages.append({
                "role": "user",
                "content": (
                    "You provided an empty or very short answer. You must provide a "
                    "complete answer or call a tool to get more data."
                ),
            })
            continue

    logger.info("loop.budget_exhausted | iter=%d/%d", state.iteration, ceiling)

    answer = await _force_final_answer(client, state, reasoning_effort)
    exhausted = answer == _fallback_answer(state) and not state.final_answer
    return answer, state.prior_tool_results, exhausted, state.degraded


def _validate_tool_arguments(tool_name: str, arguments: dict) -> str | None:
    """Validate tool arguments against the contract before execution.

    Mirrors the create_agent @tool wrapper behavior: malformed JSON from the
    model becomes a clean tool error the model can correct, instead of a crash
    or a confusing downstream exception inside ToolsManager.
    """
    model = VALIDATION_MODELS.get(tool_name)
    if model is None:
        return None
    try:
        model.model_validate(arguments)
    except ValidationError as e:
        return f"Invalid arguments for {tool_name}: {e}"
    return None


async def _process_tool_calls(
    tool_calls,
    tools_manager: ToolsManager,
    state: LoopState,
    guard: RepetitionGuard,
    complexity: Complexity,
    event_bus=None,
) -> None:
    for tc in tool_calls:
        tool_name = tc.function.name
        try:
            arguments = json.loads(tc.function.arguments)
        except json.JSONDecodeError:
            arguments = {}

        repeat_error = guard.check(tool_name, arguments)
        if repeat_error:
            result = ToolResult(
                tool_call_id=tc.id,
                name=tool_name,
                content="",
                error=repeat_error,
            )
        else:
            call = ToolCall(name=tool_name, arguments=arguments, tool_call_id=tc.id)

            if event_bus is not None:
                friendly = _tool_friendly_name(tool_name, arguments)
                await _emit(event_bus, "tool_call", {
                    "tool": tool_name,
                    "friendly": friendly,
                    "detail": arguments,
                })

            validation_error = _validate_tool_arguments(tool_name, arguments)
            if validation_error is not None:
                logger.warning("loop.invalid_args | tool=%s | err=%s", tool_name, validation_error)
                result = ToolResult(
                    tool_call_id=tc.id,
                    name=tool_name,
                    content="",
                    error=validation_error,
                )
            else:
                try:
                    result = await tools_manager.execute(call, state.prior_tool_results, complexity)
                except asyncio.CancelledError:
                    raise
                except (LocalLLMError, HardAccountError):
                    raise
                except Exception as e:
                    logger.warning("loop.tool_crash | tool=%s | err=%s", tool_name, e, exc_info=True)
                    result = ToolResult(
                        tool_call_id=tc.id,
                        name=tool_name,
                        content="",
                        error=f"Tool {tool_name} failed during execution.",
                    )

            if event_bus is not None:
                summary = {"tool": tool_name}
                if result.error:
                    summary["error"] = result.error
                if result.row_count is not None:
                    summary["row_count"] = result.row_count
                if result.columns:
                    summary["columns"] = result.columns
                if result.fixes_applied:
                    summary["fixes_applied"] = result.fixes_applied
                await _emit(event_bus, "tool_result", summary)

            guard.record(tool_name, arguments, result.content[:200])

            if result.error:
                state.tool_errors[result.name] = state.tool_errors.get(result.name, 0) + 1

            if result.name == "run_sql":
                if result.error:
                    state.sql_errored = True
                elif result.row_count and result.row_count > 0:
                    state.successful_retrieval = True
                    if state.soft_point_passed:
                        state.retrieval_after_soft_point = True

            if result.name == "make_chart" and result.error is None and event_bus is not None:
                try:
                    payload = json.loads(result.content)
                    if isinstance(payload, dict) and "error" not in payload:
                        source_index = arguments.get("source_query_index", 0)
                        source = state.prior_tool_results[source_index] if 0 <= source_index < len(state.prior_tool_results) else None
                        payload["provenance"] = _graph_provenance(source)
                        await _emit(event_bus, "graph", payload)
                except (json.JSONDecodeError, TypeError):
                    pass

        state.messages.append({
            "role": "tool",
            "tool_call_id": tc.id,
            "content": _tool_result_content(result),
        })

        if result.error is None:
            if result.name == "run_sql":
                prov_by_index = {p.get("query_index"): p for p in (result.provenance or [])}
                for qr in (result.raw_data or []):
                    if "error" in qr:
                        continue
                    state.prior_tool_results.append({
                        "data": qr.get("data", []),
                        "columns": qr.get("columns", []),
                        "provenance": prov_by_index.get(qr.get("query_index")),
                        "truncated": bool(qr.get("truncated", False)),
                    })
            elif result.name == "calculate":
                state.prior_tool_results.append({
                    "data": result.raw_data or [],
                    "columns": result.columns or [],
                    "provenance": (result.provenance or [{}])[0],
                    "truncated": False,
                })


async def _force_tool_call(
    client: LLMClient,
    messages: list[dict],
    reasoning_effort: str,
    complexity: Complexity,
    instruction: str,
):
    # Advertise only the tools the current complexity is allowed to use (B-L11).
    return await client.complete_with_tools(
        tier=client.reasoning_tier,
        messages=messages + [{"role": "user", "content": instruction}],
        tools=get_allowed_tools(complexity),
        reasoning_effort=reasoning_effort,
        include_reasoning=True,
    )


async def _force_final_answer(
    client: LLMClient,
    state: LoopState,
    reasoning_effort: str,
) -> str:
    try:
        nudge = (
            "Iteration budget reached. State your best answer now, based only "
            "on data already retrieved, and note any limitation."
        )
        messages = list(state.messages) + [{"role": "user", "content": nudge}]
        response = await client.complete_with_tools(
            tier=client.reasoning_tier,
            messages=messages,
            tools=[],
            tool_choice="none",
            reasoning_effort=reasoning_effort,
            include_reasoning=True,
        )
        choice = response.choices[0].message if response.choices else None
        if choice and choice.content:
            return choice.content
    except BudgetExhaustedError:
        raise
    except Exception as e:
        logger.error("loop.force_answer | err=%s", e)

    return _fallback_answer(state)


def _fallback_answer(state: LoopState) -> str:
    if state.final_answer:
        return state.final_answer
    return (
        "I was unable to complete the analysis within the available iterations. "
        "Please try rephrasing your query or narrowing the scope."
    )


def _tool_result_content(result: ToolResult) -> str:
    if result.error:
        return json.dumps({"error": result.error})
    content_obj = {
        "content": result.content[:5000],
    }
    if result.fixes_applied:
        content_obj["fixes_applied"] = result.fixes_applied
    return json.dumps(content_obj, default=str)


async def _emit(event_bus, event: str, data: dict) -> None:
    try:
        await event_bus.publish(event, data)
    except Exception:
        logger.warning("loop.emit | event=%s | err=emit failed", event, exc_info=True)


def _serialize_tool_call(tc) -> dict:
    return {
        "id": tc.id,
        "type": "function",
        "function": {
            "name": tc.function.name,
            "arguments": tc.function.arguments,
        },
    }


def _tool_friendly_name(tool_name: str, arguments: dict) -> str:
    friendly = {
        "run_sql": "Querying database",
        "calculate": "Computing values",
        "make_chart": "Generating chart",
        "search_knowledge": "Searching knowledge base",
        "select_tents": "Selecting relevant databases",
        "select_tables": "Selecting relevant tables",
    }
    return friendly.get(tool_name, f"Running {tool_name}")
