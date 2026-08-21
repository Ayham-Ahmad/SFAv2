"""The SFA reasoning loop, built on langchain.agents.create_agent.

This is the only reasoning-loop implementation. The old hand-rolled classic
loop (loop.py / state.py / budget.py / repetition_guard.py) was removed; the
budget helper and data-retrieval-tool set it used now live here.
"""

import asyncio
import hashlib
import inspect
import json
import logging
import re
import time

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from ..agents.verifier import _deterministic_numeric_check
from ..contracts import Complexity
from ..contracts.intent import Specialist
from ..contracts.tools import (
    RetrievalQuery,
    ToolCall,
    ToolResult,
)
from ..exceptions import (
    AgentError,
    BudgetExhaustedError,
    HardAccountError,
    HardModelError,
    LocalLLMError,
)
from ..llm_client.client import (
    LOCAL_MODEL_ID,
    REASONING_EFFORT_MAP,
    _classify_error,
)
from ..llm_client.ratelimit import (
    RATE_LIMIT_SKIP_RETRY_SECONDS,
    budget_error_message,
    budget_exhausted,
    is_rate_limited,
    mark_rate_limited,
    rate_limit_remaining,
)
from ..metrics import metrics
from ..prompts.reasoning_loop import build_dialect_notes, build_loop_system_prompt
from ..specialists import get_profile, specialist_ceiling
from ..tools import ToolsManager, allowed_tool_names
from ..constants import STOPPED_ANSWER

from api.config import settings
from ...providers import GROQ_PROVIDER, ModelSpec, get_provider

logger = logging.getLogger("sfa.loop")

# Iteration ceilings per complexity. The soft point is where the budget
# middlewares start nudging the model; the ceiling hard-stops the graph so it
# cannot loop forever.
CEILINGS = {
    Complexity.LOOKUP: 4,
    Complexity.COMPUTATION: 6,
    Complexity.ANALYSIS: 9,
}
SOFT_BUDGET_FRACTION = 0.7

# Tools that bring data into the conversation. When one of these fails, the
# answer may be missing real numbers and is reported as "degraded" so the UI
# can warn the user. run_sql covers every database: MongoDB tents are
# auto-dispatched through it, so a failed Mongo query surfaces as a run_sql
# error. The SFAv2 market tools are live data-retrieval too (SFAv2), so a
# failed fetch also flags the answer as degraded. Chart/calculation/advisory
# failures never set the flag.
DATA_RETRIEVAL_TOOLS = frozenset({
    "run_sql",
    "fetch_market_data",
    "fetch_company_financials",
    "fetch_exchange_rates",
})


def get_budget(complexity: Complexity) -> tuple[int, int]:
    ceiling = CEILINGS[complexity]
    soft_point = int(ceiling * SOFT_BUDGET_FRACTION)
    return soft_point, ceiling

MAX_CORRECTIONS = 3

# Injected after every content-only answer whose static numeric scan flags
# claims: the flags come from code (no LLM), so they may be false positives
# and the agent judges which to fix. No retry cap is applied — the static
# scan costs no tokens, and the iteration budget hard-stops the loop.
STATIC_VERIFY_FEEDBACK = (
    "A static code scan (no LLM) of your answer flagged these potential "
    "issues against the retrieved data: {issues}. These flags are produced "
    "by automated code checks, so a flag can be a false positive. Check each "
    "one against the retrieved data and fix your answer only where the "
    "issue is real; ignore invalid flags. This feedback is internal — never "
    "mention, explain, or discuss the scan, the flags, or this message "
    "anywhere in your answer text. Silently fix what is real and re-emit "
    "the complete final answer exactly as the user should see it."
)

# An empty completion that consumed at least this many completion tokens is
# treated as a wasted expensive generation: we advance to the next model
# instead of burning a correction round on it. Cheap empty completions (missing
# usage, sub-threshold tokens) stay correctable so Round 7's retry behavior is
# preserved for cheap glitches.
EMPTY_ADVANCE_COMPLETION_TOKENS = 1500

QUERY_NUDGE = (
    "You have not queried any data yet. Call run_sql to retrieve data, or if "
    "the schema does not cover your query use select_tables / select_tents to "
    "re-select the relevant tables or databases first."
)
BUDGET_NUDGE = "You are running out of iterations. Focus on what you know and conclude."
BUDGET_ANSWER_NUDGE = (
    "Iteration budget reached. State your best answer now, based only "
    "on data already retrieved, and note any limitation."
)
STRUCTURAL_BLOCK = (
    "No data was retrieved this conversation. You must call run_sql "
    "before providing a final answer."
)
EMPTY_ANSWER = (
    "You provided an empty or very short answer. You must provide a "
    "complete answer or call a tool to get more data."
)
CORRECTION_FEEDBACK = (
    "Your last response could not be processed: {error}. "
    "Correct the error and try again. If you were emitting a tool call, "
    "re-emit it as valid JSON that exactly matches the tool's input schema."
)
EMPTY_CORRECTION_FEEDBACK = (
    "Your last response could not be processed: it came back empty with no "
    "tool call and no text. Retry by emitting a valid tool call or a complete "
    "final answer."
)


class RunContext:
    """Per-run mutable state shared by the tools and middlewares.

    One instance is created per run_reasoning_agent() call and captured by the
    tool closures and middlewares so nothing leaks across runs.
    """

    def __init__(self, tools_manager, complexity, event_bus=None, stop_check=None, specialist=None):
        self.tools_manager = tools_manager
        self.complexity = complexity
        self.specialist = specialist
        self.event_bus = event_bus
        self.stop_check = stop_check
        self.prior_tool_results: list[dict] = []
        # Serializes tool execution so results append to prior_tool_results in
        # the order the model emitted the calls (langgraph dispatches multiple
        # tool calls from one message concurrently; without this, fast local SQL
        # finished before slow market fetches and source_query_index pointed at
        # the wrong result).
        self._tool_lock = asyncio.Lock()
        self.successful_retrieval = False
        self.sql_errored = False
        self.final_answer: str | None = None
        self.model_exhausted = False
        self.tool_errors: dict[str, int] = {}
        # Values the static numeric gate already flagged on an earlier pass.
        # After the model rebuts them they are skipped so the gate does not
        # re-flag the same numbers forever (rebuttal ping-pong); only NEW
        # flags keep the loop iterating.
        self.prior_verification_flags: set[float] = set()

    @property
    def any_successful_retrieval(self) -> bool:
        return self.successful_retrieval

    @property
    def degraded(self) -> bool:
        """True when a data-retrieval tool failed, so the answer may be partial."""
        return any(
            tool in DATA_RETRIEVAL_TOOLS and count > 0
            for tool, count in self.tool_errors.items()
        )


class BudgetMiddleware(AgentMiddleware):
    """Budget control as graph-routing nudges.

    Iteration is the number of AIMessages seen so far. Before each model call
    the hook nudges the model toward the expected behavior; when the ceiling is
    overshot it hard-stops with the fallback answer so the graph cannot loop
    forever.
    """

    def __init__(self, ctx: RunContext, soft_point: int, ceiling: int, complexity: Complexity):
        self.ctx = ctx
        self.soft_point = soft_point
        self.ceiling = ceiling
        self.complexity = complexity

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        ctx = self.ctx
        iteration = _count_ai_messages(state)
        metrics.inc("pipeline_loop_iteration")

        if ctx.stop_check is not None:
            try:
                result = ctx.stop_check()
                if inspect.isawaitable(result):
                    result = await result
                if result:
                    return {"jump_to": "end", "messages": [AIMessage(content=STOPPED_ANSWER)]}
            except Exception:
                logger.warning("agent_loop.stop_check | err", exc_info=True)

        if iteration >= self.ceiling + 2:
            if ctx.final_answer:
                return {"jump_to": "end", "messages": [AIMessage(content=ctx.final_answer)]}
            ctx.model_exhausted = True
            return {"jump_to": "end", "messages": [AIMessage(content=_fallback_answer(ctx))]}

        if iteration >= self.ceiling:
            return {"jump_to": None, "messages": [HumanMessage(content=BUDGET_ANSWER_NUDGE)]}

        if iteration >= self.ceiling - 1 and self.complexity != Complexity.LOOKUP:
            return {"jump_to": None, "messages": [HumanMessage(content=BUDGET_NUDGE)]}

        if iteration > self.soft_point and not ctx.any_successful_retrieval:
            return {"jump_to": None, "messages": [HumanMessage(content=QUERY_NUDGE)]}

        return {"jump_to": None}


class RepetitionGuardMiddleware(AgentMiddleware):
    """Exact duplicate tool calls are short-circuited with a real ToolMessage
    carrying the pending call's tool_call_id (never a fabricated message, so
    Error #4 stays fixed). The summary recorded is the first result's content.
    """

    def __init__(self, ctx: RunContext):
        self.ctx = ctx
        self._seen: dict[str, str] = {}

    @staticmethod
    def _signature(tool_name: str, arguments: dict) -> str:
        norm = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(f"{tool_name}::{norm}".encode()).hexdigest()

    async def awrap_tool_call(self, request, handler):
        name = request.tool_call["name"]
        args = request.tool_call["args"]
        sig = self._signature(name, args)
        if sig in self._seen:
            return ToolMessage(
                content=json.dumps({
                    "error": (
                        f"You already ran this exact call and got: {self._seen[sig]}. "
                        "Do not repeat it — use the data you already have, or try something different."
                    )
                }),
                tool_call_id=request.tool_call["id"],
            )
        result = await handler(request)
        if isinstance(result, ToolMessage):
            self._seen[sig] = result.content[:200]
        return result


class TieredModelMiddleware(AgentMiddleware):
    """Replaces the tier handling inside LLMClient.complete_with_tools.

    Each model in the reasoning tier chain gets its own ChatGroq instance.
    HARD_ACCOUNT aborts the chain, HARD_MODEL advances to the next model,
    AGENT_CORRECTABLE is fed back to the same model as a HumanMessage (bounded),
    and TRANSIENT errors retry the same model once before advancing.
    """

    def __init__(
        self,
        ctx: RunContext,
        tier,
        api_key: str,
        reasoning_effort: str,
        max_tokens: int = 0,
        model_factory=None,
        client=None,
        model_specs=None,
    ):
        self.ctx = ctx
        self.tier = tier
        self.api_key = api_key
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens or settings.AGENT_LOOP_MAX_TOKENS
        self._model_factory = model_factory or _build_chat_model
        self._model_specs = model_specs or {}
        self._models: dict[str, BaseChatModel] = {}
        self._corrections = 0
        self._client = client
        self._calls = 0
        self._budget_hit = False

    def _record(self, model_id: str, *, success: bool, prompt_tokens: int = 0,
                completion_tokens: int = 0, prompt_cache_hit_tokens: int = 0,
                prompt_cache_miss_tokens: int = 0, duration: float = 0.0,
                attempt: int = 1, error: str | None = None) -> None:
        record = getattr(self._client, "record_call", None)
        if record is None:
            return
        record(
            requested=self.tier.primary,
            actual=model_id,
            success=success,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            prompt_cache_hit_tokens=prompt_cache_hit_tokens,
            prompt_cache_miss_tokens=prompt_cache_miss_tokens,
            duration=duration,
            attempt=attempt,
            error=error,
        )

    def _model_for(self, model_id: str) -> BaseChatModel:
        if model_id not in self._models:
            self._models[model_id] = self._model_factory(
                model_id,
                api_key=self.api_key,
                reasoning_effort=self.reasoning_effort,
                max_tokens=self.max_tokens,
                model_specs=self._model_specs,
            )
        return self._models[model_id]

    async def awrap_model_call(self, request, handler):
        async def invoke(model_id: str, req) -> BaseMessage:
            start = time.time()
            self._calls += 1
            try:
                result = await handler(req)
                p_t, c_t, cache_hit, cache_miss = _message_tokens(_response_message(result))
                self._record(
                    model_id,
                    success=True,
                    prompt_tokens=p_t,
                    completion_tokens=c_t,
                    prompt_cache_hit_tokens=cache_hit,
                    prompt_cache_miss_tokens=cache_miss,
                    duration=time.time() - start,
                    attempt=self._calls,
                )
                return result
            except Exception as e:
                self._record(
                    model_id,
                    success=False,
                    duration=time.time() - start,
                    attempt=self._calls,
                    error=str(e),
                )
                raise

        for model_id in self.tier.chain:
            if is_rate_limited(model_id):
                logger.info(
                    "loop.agent.tier | model=%s | rate_limited_skip | remaining=%.0fs",
                    model_id, rate_limit_remaining(model_id),
                )
                continue
            request_ = request.override(model=self._model_for(model_id))
            messages = list(request.messages)
            while True:
                try:
                    result = await invoke(model_id, request_.override(messages=messages))
                except (HardAccountError, LocalLLMError):
                    raise
                except HardModelError:
                    logger.warning("loop.agent.tier | model=%s | advancing | err=HardModelError", model_id)
                    break
                except Exception as e:
                    if self.tier.primary == LOCAL_MODEL_ID:
                        raise LocalLLMError(str(e)) from e
                    if budget_exhausted(str(e)):
                        self._budget_hit = True
                        self.ctx.model_exhausted = True
                        logger.error(
                            "loop.agent.tier | model=%s | budget_exhausted | err=%s",
                            model_id, e,
                        )
                        raise BudgetExhaustedError(budget_error_message()) from e
                    category = _classify_error(e, origin="response")
                    if category == "HARD_ACCOUNT":
                        raise HardAccountError(str(e)) from e
                    if category == "TRANSIENT":
                        window = mark_rate_limited(model_id, str(e))
                        if window is not None and window > RATE_LIMIT_SKIP_RETRY_SECONDS:
                            logger.warning(
                                "loop.agent.tier | model=%s | rate_limit_cooldown=%.0fs | advancing | err=%s",
                                model_id, window, e,
                            )
                            break
                        await asyncio.sleep(0.5)
                        try:
                            result = await invoke(model_id, request_.override(messages=messages))
                        except (HardAccountError, LocalLLMError):
                            raise
                        except HardModelError:
                            break
                        except Exception as e2:
                            if self.tier.primary == LOCAL_MODEL_ID:
                                raise LocalLLMError(str(e2)) from e2
                            if _classify_error(e2, origin="response") == "HARD_ACCOUNT":
                                raise HardAccountError(str(e2)) from e2
                            logger.warning("loop.agent.tier | model=%s | advancing | err=%s", model_id, e2)
                            break
                    elif category == "AGENT_CORRECTABLE" and self._corrections < MAX_CORRECTIONS:
                        self._corrections += 1
                        logger.warning(
                            "loop.agent.correctable | model=%s | round=%d | err=%s",
                            model_id, self._corrections, e,
                        )
                        messages = [*messages, HumanMessage(content=CORRECTION_FEEDBACK.format(error=e))]
                        continue
                    else:
                        logger.warning("loop.agent.tier | model=%s | advancing | err=%s", model_id, e)
                        break
                # A "successful" but empty completion is also unusable: feed it
                # back as another correction round instead of silently ending.
                if not _message_has_usable_output(result) and self._corrections < MAX_CORRECTIONS:
                    _, completion_tokens, _, _ = _message_tokens(_response_message(result))
                    if completion_tokens >= EMPTY_ADVANCE_COMPLETION_TOKENS:
                        logger.warning(
                            "loop.agent.empty_advance | model=%s | completion_tokens=%d | advancing to next model",
                            model_id, completion_tokens,
                        )
                        break
                    self._corrections += 1
                    logger.warning(
                        "loop.agent.correctable | model=%s | round=%d | err=empty completion",
                        model_id, self._corrections,
                    )
                    messages = [*messages, HumanMessage(content=EMPTY_CORRECTION_FEEDBACK)]
                    continue
                return result

        self.ctx.model_exhausted = True
        raise AgentError(f"All models in tier exhausted (primary={self.tier.primary})")


class VerificationExitGateMiddleware(AgentMiddleware):
    """Inline loop-exit gates (Phase 1c carry-over).

    after_model runs on every content-only answer: structural block when no
    data was retrieved, the static deterministic numeric gate, and the
    empty-answer guard. On a gate hit it injects a HumanMessage and jumps back
    to the model node so the answer is re-produced. Always returns an explicit
    jump_to because the graph does not clear a stale jump_to on its own.

    The numeric gate is deliberately strict (it must not miss a real
    hallucination) and is pure code — no LLM, no tokens. Every content-only
    answer is scanned; any flags are fed back verbatim in a HumanMessage that
    tells the agent the flags came from static code, so it fixes only the real
    ones and may dismiss false positives. There is no feedback retry cap
    (scanning is free); the iteration budget in BudgetMiddleware hard-stops
    the loop, and ctx.final_answer is recorded on every content answer so the
    model's last answer ships even if the gate never clears.
    """

    def __init__(self, ctx: RunContext):
        self.ctx = ctx

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime):
        ctx = self.ctx
        messages = state["messages"]

        last_ai = _last_ai_message(messages)
        if last_ai is None or last_ai.tool_calls:
            return {"jump_to": None}

        text = _content_text(last_ai.content).strip()
        if not text:
            return {"jump_to": "model", "messages": [HumanMessage(content=EMPTY_ANSWER)]}

        if not ctx.any_successful_retrieval:
            return {"jump_to": "model", "messages": [HumanMessage(content=STRUCTURAL_BLOCK)]}

        ctx.final_answer = last_ai.content
        if len(text) > 10:
            issues = _deterministic_numeric_check(
                text, ctx.prior_tool_results, previously_flagged=ctx.prior_verification_flags
            )
            if issues:
                ctx.prior_verification_flags |= _flagged_values(issues)
                logger.info(
                    "loop.agent.verification_feedback | issues=%s", issues,
                )
                return {
                    "jump_to": "model",
                    "messages": [HumanMessage(content=STATIC_VERIFY_FEEDBACK.format(
                        issues="; ".join(issues),
                    ))],
                }
            return {"jump_to": None}

        return {"jump_to": "model", "messages": [HumanMessage(content=EMPTY_ANSWER)]}


async def _execute_tool(ctx: RunContext, name: str, arguments: dict) -> ToolResult:
    """Execute one tool call, converting a crash into a per-tool ToolResult error (M12).

    Serialized on ctx._tool_lock so tool calls the model emitted in one message
    execute — and append to prior_tool_results — in the model's order. Without
    this, parallel SQL/market fetches completed out of order and
    source_query_index could point at the wrong result (charts built from the
    wrong ticker).

    A crashing tool must not reach the run's broad exception handler, which would
    mislabel a data-source failure as model exhaustion. Model-tier errors
    (LocalLLMError, HardAccountError) still propagate so their own handlers run.
    """
    async with ctx._tool_lock:
        try:
            result = await ctx.tools_manager.execute(
                ToolCall(name=name, arguments=arguments),
                ctx.prior_tool_results,
                ctx.complexity,
                specialist=ctx.specialist,
            )
        except asyncio.CancelledError:
            raise
        except (LocalLLMError, HardAccountError):
            raise
        except Exception as e:
            logger.warning("loop.agent.tool_crash | tool=%s | err=%s", name, e, exc_info=True)
            result = ToolResult(
                tool_call_id="",
                name=name,
                content="",
                error=f"Tool {name} failed during execution.",
            )
        _append_prior_result(ctx, result)
        return result


def _make_tools(ctx: RunContext) -> list:
    """Build the @tool wrappers that delegate to ToolsManager.

    The wrappers are created per run so they close over the run's RunContext
    (prior_tool_results, successful_retrieval, event_bus, ...). Only the tools
    the current complexity + specialist is allowed to use are returned, so the
    model never sees (or calls) a tool outside its profile.
    """

    @tool
    async def run_sql(queries: list[RetrievalQuery]) -> str:
        """Execute one or more read-only queries against the company's connected database(s). Use this whenever you need actual data — never state a number you have not retrieved this way. Each query requires a tent_id (the connected database id) and the query text. ONE tent_id per query: every database has its own dialect and exact column names, so read the schema for that tent before writing columns (e.g. 'close' vs '4. close' differ between tables) — a failed query in one tent fails the whole call. To compare two DIFFERENT databases on one chart, run a SEPARATE run_sql call per tent, note each result's index, then overlay them with make_chart source_query_indices. On PostgreSQL, unquoted identifiers fold to lowercase, so double-quote mixed-case column names exactly as they appear in the schema (e.g. "Date", "Close") — the query is auto-fixed when you do not. Results are capped at 100 rows; if truncated, re-query with OFFSET to fetch the next page. IMPORTANT: the cap only limits the rows YOU see here — make_chart plots the FULL result set, so never add a LIMIT to shrink data for a chart. Write the exact WHERE filter for the requested window up front (e.g. last 4 years) — prefer a single query over repeated re-queries that narrow down. Any time-series or comparison you will chart MUST have a WHERE window, and the SAME window for every compared source: a capped result keeps only the first rows, so without a window it holds the OLDEST data (e.g. the 1980s), not the period you want to compare. If a result reports it was capped, re-query with a window or aggregate to the needed granularity. For a MongoDB tent (db_type: mongodb) MongoDB does not speak SQL: put a JSON Mongo query in 'sql' instead, e.g. {"collection": "...", "operation": "find|count|distinct|aggregate", "filter": {...}, "limit": 100}. Use operation "aggregate" with a "pipeline" list for grouping/time-series (e.g. monthly averages) — allowed stages: $match, $group, $sort, $project, $limit, $unwind — keep the $group "_id" a single scalar so labels stay readable (e.g. $project a scalar "year"/"month" field first, then group by that field). Use operation "distinct" with a "key" field for distinct values. Row values are shown in the results for small queries; read them (e.g. exact min/max) before charting instead of guessing. Aggregation results are capped at 500 rows — when a result reports WARNING truncation, narrow the query (extra $match or $limit) instead of charting partial data."""
        arguments = {"queries": [q.model_dump() for q in queries]}
        await _emit_tool_call(ctx, "run_sql", arguments)
        result = await _execute_tool(ctx, "run_sql", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def calculate(source_query_index: int, columns: list[str], expression: str) -> str:
        """Run a vectorized numeric expression (numexpr syntax) against columns from a previous run_sql result. To compare a row to the one before it (period-over-period), append `_prev` to the column name in both `columns` and `expression` — the `_prev` column is inferred automatically. Example: columns=["revenue"], expression="(revenue - revenue_prev) / revenue_prev * 100"."""
        arguments = {
            "source_query_index": source_query_index,
            "columns": columns,
            "expression": expression,
        }
        await _emit_tool_call(ctx, "calculate", arguments)
        result = await _execute_tool(ctx, "calculate", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def financial_ratios(source_query_index: int, ratios: list[str]) -> str:
        """Compute standard financial ratios (gross_margin, operating_margin, net_margin, current_ratio, quick_ratio, debt_to_equity, debt_ratio, return_on_assets, return_on_equity, asset_turnover, inventory_turnover) from a previous run_sql result. The tool finds the required columns by conventional names (revenue, cost, gross_profit, operating_income, net_income, total_assets, total_liabilities, total_equity, current_assets, current_liabilities, inventory, cost_of_goods_sold). Ratios whose input columns are missing are skipped and reported. Prefer this over hand-writing the same formulas in calculate."""
        arguments = {
            "source_query_index": source_query_index,
            "ratios": ratios,
        }
        await _emit_tool_call(ctx, "financial_ratios", arguments)
        result = await _execute_tool(ctx, "financial_ratios", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def make_chart(
        source_query_index: int,
        chart_type: str,
        title: str = "",
        source_query_indices: list[int] | None = None,
        x_column: str = "",
        y_column: str = "",
        x_columns: list[str] | None = None,
        x_label: str = "",
        y_label: str = "",
        label_column: str = "",
        value_column: str = "",
        value_columns: list[str] | None = None,
        y2_columns: list[str] | None = None,
        x2_column: str = "",
        x_format: str = "",
        y_format: str = "",
        y2_format: str = "",
        x2_format: str = "",
        ohlc_columns: list[str] | None = None,
        size_column: str = "",
        bins: int | None = None,
        signed: bool = False,
        currency_code: str = "",
        unit: str = "",
        description: str = "",
        show_points: bool = False,
        smooth: bool = False,
        fill_area: bool = False,
        stacked: bool = False,
        horizontal: bool = False,
        show_donut: bool = False,
    ) -> str:
        """Generate a chart from a previous run_sql result. Compute derived metrics (ratio, margin, %, YoY change) in the SQL query and chart that column — never chart a raw column (e.g. net_income) while the title/description claim a derived metric. No calculate for chart inputs. Charts are built from the FULL source result set even when the run_sql preview was capped at 100 rows — the preview cap never limits the chart. The tool result reports source_row_counts (source index -> number of rows the chart was built from) — use it to state exact totals in your answer. Supported chart_type values: bar, line, area, scatter, pie, doughnut, candlestick, bubble, histogram, box, heatmap, waterfall. IMPORTANT: pie/doughnut must only be used when there are 15 or fewer distinct categories in label_column — if there are more, use bar or horizontal bar instead; many-slice pie charts are unreadable and slow to render. Per-type required inputs: bar/line/area/scatter require x_column + y_column (use value_columns[] instead of y_column for multi-series); pie and doughnut require label_column + value_column; candlestick requires x_column + ohlc_columns=[open, high, low, close] (optional value_columns[0] plots as volume on a right y-axis); bubble requires x_column + y_column + size_column (size_column drives the bubble radius); histogram requires a numeric value_column (rows are grouped into numeric bins; optional bins overrides the count, default ~10); box requires label_column + value_column (one box plot per label group, outliers shown); heatmap requires x_column + value_columns (cell color intensity = value, rows = one per value column); waterfall requires x_column + value_column (a single cumulative increase/decrease/total series). All types require description: a 1-2 sentence non-technical caption (what the chart shows and the takeaway) shown under the title. All types accept title (chart heading), x_label, y_label. Line extras: show_points, smooth, fill_area. Area extras: stacked. Bar extras: horizontal. Pie extras: show_donut. Multi-axis: y2_columns[] lists columns to plot on a secondary right y-axis (bar/line/area/scatter); x2_column names a second x column plotted on a top twin x-axis (bar/line/area only). x_column must match the requested granularity — for "by quarter" use x_column="quarter", not the year. For multi-year periods pass x_columns=["year", "quarter"] (bar/line/area only) to get composite labels like "2022 / Q1". Money columns (revenue/profit/cost/sales/price/amount/...) are formatted as currency automatically — do NOT pass y_format for them; only pass y_format to deliberately override (percent, compact, number, date, text). FORMAT MODIFIERS: signed=True prefixes a "+" on positive values (e.g. change %); currency_code (ISO code like "EUR") and unit (e.g. "per share") refine the automatic currency formatting. COMPARISONS: to overlay two or more sources on ONE chart (e.g. AAPL vs GOOGL close), pass source_query_indices (a list of the source_query_index values to compare) INSTEAD of source_query_index. Each source needs the same x_column/x_columns and value_columns/y_columns; a line/bar/area chart is emitted with one series per source. Every number in source_query_indices is the position of a prior tool result in THIS conversation — ALL results count (failed ones and other tools too), in the order they were returned. Each index must point at a DISTINCT result that actually contains the x and y columns; two indices that hit the same result (or a result lacking those columns) cannot be charted. Confirm the indices against the tool results you actually received — count the positions yourself — before calling make_chart. Both compared sources MUST be restricted to the SAME date window (filter each query with the same WHERE range) so the overlay actually overlaps. When the two series' values differ by orders of magnitude (e.g. AAPL ~$250 vs GOOGL ~$3,000 pre-split, or adjusted vs unadjusted prices), do NOT mix them on one raw axis — index both to a common base (100 at window start) via calculate, or chart a percentage change; never plot split-adjusted against unadjusted prices together. Keep the raw-price caveat in the description if you show raw prices."""
        arguments = {
            "source_query_index": source_query_index,
            "source_query_indices": source_query_indices,
            "chart_type": chart_type,
            "title": title,
            "x_column": x_column,
            "y_column": y_column,
            "x_columns": x_columns or [],
            "x_label": x_label,
            "y_label": y_label,
            "label_column": label_column,
            "value_column": value_column,
            "value_columns": value_columns or [],
            "y2_columns": y2_columns or [],
            "x2_column": x2_column,
            "x_format": x_format,
            "y_format": y_format,
            "y2_format": y2_format,
            "x2_format": x2_format,
            "ohlc_columns": ohlc_columns or [],
            "size_column": size_column,
            "bins": bins,
            "signed": signed,
            "currency_code": currency_code,
            "unit": unit,
            "description": description,
            "show_points": show_points,
            "smooth": smooth,
            "fill_area": fill_area,
            "stacked": stacked,
            "horizontal": horizontal,
            "show_donut": show_donut,
        }
        await _emit_tool_call(ctx, "make_chart", arguments)
        result = await _execute_tool(ctx, "make_chart", arguments)
        await _after_tool(ctx, arguments, result)
        if result.error is None and ctx.event_bus is not None:
            try:
                payload = json.loads(result.content)
                if isinstance(payload, dict) and "error" not in payload:
                    # Provenance must point at the result the chart was ACTUALLY
                    # built from. execute_graph may fall back from the model's
                    # source_query_index to a later result whose columns match,
                    # so trust its resolved_source_index over the raw argument.
                    resolved = payload.get("resolved_source_indices")
                    if not isinstance(resolved, list) or not resolved:
                        single = payload.get("resolved_source_index")
                        resolved = [single] if isinstance(single, int) else [source_query_index]
                    payload["provenance"] = _graph_sources_provenance(
                        ctx.prior_tool_results, resolved
                    )
                    config, chart_source = _build_chart_template(
                        arguments, payload, ctx.prior_tool_results
                    )
                    if chart_source:
                        payload["config"] = config
                        payload["source"] = chart_source
                    await _emit(ctx.event_bus, "graph", payload)
            except (json.JSONDecodeError, TypeError):
                pass
        return _tool_result_content(result)

    @tool
    async def search_knowledge(query: str, category: str = "any") -> str:
        """Search institutional knowledge (macro outlook, compliance, strategy documents) via similarity search. Only call this when the question needs context beyond the company's own numbers — do not call for simple numeric lookups."""
        arguments = {"query": query, "category": category}
        await _emit_tool_call(ctx, "search_knowledge", arguments)
        result = await _execute_tool(ctx, "search_knowledge", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def select_tents(query: str) -> str:
        """Re-run the database (tent) selection stage for your query. Use this when the data you need is not in any tent you have already used, or when the first tent selection missed a relevant database. Returns the tent(s) most relevant to the query and makes their tables queryable."""
        arguments = {"query": query}
        await _emit_tool_call(ctx, "select_tents", arguments)
        result = await _execute_tool(ctx, "select_tents", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def select_tables(tent_id: int, query: str) -> str:
        """Re-run the table selection stage for a specific tent (database). Use this when run_sql reports that a table or column does not exist in the currently selected schema. Returns the tables most relevant to your query and expands the allowed schema so you can query them next."""
        arguments = {"tent_id": tent_id, "query": query}
        await _emit_tool_call(ctx, "select_tables", arguments)
        result = await _execute_tool(ctx, "select_tables", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def fetch_market_data(ticker: str, field: str = "close", period: str = "1y", interval: str = "1d") -> str:
        """Fetch live historical market data for a public stock ticker (e.g. AAPL, MSFT, TSLA) from Yahoo Finance. Returns daily rows of date/open/high/low/close/volume for the requested period. Use this only when the question needs real market data — never for questions about the company's own connected databases."""
        arguments = {"ticker": ticker, "field": field, "period": period, "interval": interval}
        await _emit_tool_call(ctx, "fetch_market_data", arguments)
        result = await _execute_tool(ctx, "fetch_market_data", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def fetch_company_financials(ticker: str, statement: str = "income", period: str = "annual") -> str:
        """Fetch summary financial statements for a public company ticker from Yahoo Finance. statement is one of income | balance | cashflow; period is annual | quarterly. Returns the key line items for the most recent periods. Use only when the question is about a public company's published statements."""
        arguments = {"ticker": ticker, "statement": statement, "period": period}
        await _emit_tool_call(ctx, "fetch_company_financials", arguments)
        result = await _execute_tool(ctx, "fetch_company_financials", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    @tool
    async def fetch_exchange_rates(base: str = "EUR", symbols: str = "USD,EUR,GBP") -> str:
        """Fetch current European Central Bank reference exchange rates from frankfurter.app (free, no API key). base is a 3-letter currency code (default EUR); symbols is a comma-separated list (default USD,EUR,GBP). Returns today's rate per unit of the base currency. Use only for real currency-conversion questions."""
        arguments = {"base": base, "symbols": symbols}
        await _emit_tool_call(ctx, "fetch_exchange_rates", arguments)
        result = await _execute_tool(ctx, "fetch_exchange_rates", arguments)
        await _after_tool(ctx, arguments, result)
        return _tool_result_content(result)

    all_wrappers = {
        "run_sql": run_sql,
        "calculate": calculate,
        "make_chart": make_chart,
        "financial_ratios": financial_ratios,
        "search_knowledge": search_knowledge,
        "select_tents": select_tents,
        "select_tables": select_tables,
        "fetch_market_data": fetch_market_data,
        "fetch_company_financials": fetch_company_financials,
        "fetch_exchange_rates": fetch_exchange_rates,
    }
    allowed_names = allowed_tool_names(ctx.complexity, ctx.specialist)
    return [all_wrappers[name] for name in all_wrappers if name in allowed_names]


async def _after_tool(ctx: RunContext, arguments: dict, result: ToolResult) -> None:
    """Mirror _process_tool_calls(): state flags and events. Prior results are
    appended in _append_prior_result (called from _execute_tool under the tool
    lock) so append order is deterministic when the model emits several tool
    calls in one message."""
    if result.error:
        ctx.tool_errors[result.name] = ctx.tool_errors.get(result.name, 0) + 1
    if result.name == "run_sql":
        if result.error:
            ctx.sql_errored = True
        elif result.row_count and result.row_count > 0:
            ctx.successful_retrieval = True

    if ctx.event_bus is not None:
        summary = {"tool": result.name}
        if result.error:
            summary["error"] = result.error
        if result.row_count is not None:
            summary["row_count"] = result.row_count
        if result.columns:
            summary["columns"] = result.columns
        if result.fixes_applied:
            summary["fixes_applied"] = result.fixes_applied
        await _emit(ctx.event_bus, "tool_result", summary)


def _append_prior_result(ctx: RunContext, result: ToolResult) -> None:
    """Store a successful tool result into ctx.prior_tool_results so later tool
    calls can reference it by source_query_index. Runs under the tool lock in
    _execute_tool to keep the index order identical to the model's call order."""
    if result.error is None:
        if result.name == "run_sql":
            prov_by_index = {p.get("query_index"): p for p in (result.provenance or [])}
            for qr in (result.raw_data or []):
                if "error" in qr:
                    continue
                ctx.prior_tool_results.append({
                    "data": qr.get("data", []),
                    "columns": qr.get("columns", []),
                    "provenance": prov_by_index.get(qr.get("query_index")),
                    "truncated": bool(qr.get("truncated", False)),
                })
        elif result.name == "calculate":
            ctx.prior_tool_results.append({
                "data": result.raw_data or [],
                "columns": result.columns or [],
                "provenance": (result.provenance or [{}])[0],
                "truncated": False,
            })
        elif result.name == "financial_ratios":
            ctx.prior_tool_results.append({
                "data": result.raw_data or [],
                "columns": result.columns or [],
                "provenance": (result.provenance or [{}])[0],
                "truncated": False,
            })
        elif result.name in ("fetch_market_data", "fetch_company_financials"):
            # Live market/financials results are chartable like a query result
            # (source_query_index in make_chart counts every stored result).
            ctx.prior_tool_results.append({
                "data": result.raw_data or [],
                "columns": result.columns or [],
                "provenance": (result.provenance or [{}])[0],
                "truncated": False,
            })


async def _emit_tool_call(ctx: RunContext, tool_name: str, arguments: dict) -> None:
    if ctx.event_bus is not None:
        await _emit(ctx.event_bus, "tool_call", {
            "tool": tool_name,
            "friendly": _tool_friendly_name(tool_name, arguments),
            "detail": arguments,
        })


def build_reasoning_agent(
    ctx: RunContext,
    tier,
    api_key: str,
    reasoning_effort: str,
    system_prompt: str,
    model_factory=None,
    client=None,
    model_specs=None,
    user_query: str = "",
):
    """Build the create_agent graph with the four middlewares and the tools."""
    _, ceiling = get_budget(ctx.complexity)
    ceiling = specialist_ceiling(ctx.specialist, ctx.complexity, ceiling)
    soft_point = int(ceiling * SOFT_BUDGET_FRACTION)
    primary = _primary_model(tier, api_key, reasoning_effort, model_factory, model_specs)
    return create_agent(
        model=primary,
        tools=_make_tools(ctx),
        system_prompt=system_prompt,
        middleware=[
            BudgetMiddleware(
                ctx=ctx, soft_point=soft_point, ceiling=ceiling, complexity=ctx.complexity
            ),
            RepetitionGuardMiddleware(ctx=ctx),
            TieredModelMiddleware(
                ctx=ctx, tier=tier, api_key=api_key, reasoning_effort=reasoning_effort,
                model_factory=model_factory, client=client, model_specs=model_specs,
            ),
            VerificationExitGateMiddleware(ctx=ctx),
        ],
    )


def _primary_model(tier, api_key: str, reasoning_effort: str, model_factory=None, model_specs=None) -> BaseChatModel:
    factory = model_factory or _build_chat_model
    return factory(
        tier.primary,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        max_tokens=settings.AGENT_LOOP_MAX_TOKENS,
        model_specs=model_specs,
    )


def _build_chat_model(
    model_id: str, *, api_key: str, reasoning_effort: str, max_tokens: int, local_llm_config: dict | None = None, model_specs: dict[str, ModelSpec] | None = None
) -> BaseChatModel:
    if model_id == LOCAL_MODEL_ID:
        config = local_llm_config or {}
        if not config.get("enabled") or not config.get("base_url"):
            raise LocalLLMError(
                "local-llm is not enabled; enable it via company settings to route to the local endpoint."
            )
        base_url = str(config.get("base_url", "http://localhost:11434")).rstrip("/") + "/v1"
        return ChatOpenAI(
            api_key=config.get("api_key") or "local",
            model=config.get("model_name") or "llama3",
            base_url=base_url,
            temperature=0.3,
            timeout=60.0,
            max_tokens=max_tokens,
        )
    spec = (model_specs or {}).get(model_id)
    if spec is None:
        spec = ModelSpec(model_id=model_id, provider=GROQ_PROVIDER, api_key=api_key)
    return get_provider(spec.provider).langchain_model(
        spec,
        model_id=model_id,
        reasoning_effort=reasoning_effort,
        max_tokens=max_tokens,
    )


async def run_reasoning_agent(
    client,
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
    model_factory=None,
    specialist: Specialist | None = None,
) -> tuple[str, list[dict], bool, bool]:
    """Run the reasoning loop for the pipeline's Stage 6.

    Returns (final_answer, prior_tool_results, model_exhausted, degraded).
    """
    profile = get_profile(specialist)
    logger.info(
        "loop.agent.start | complexity=%s | specialist=%s",
        complexity.value, profile.name.value,
    )

    tools_manager = ToolsManager(
        data_mining=data_mining,
        vector_db=vector_db,
        schema_cache=schema_cache or {},
        allowed_tables=allowed_tables,
        client=client,
        connected_tents=connected_tents,
    )
    ctx = RunContext(
        tools_manager=tools_manager,
        complexity=complexity,
        event_bus=event_bus,
        stop_check=stop_check,
        specialist=profile.name,
    )

    tier = client.reasoning_tier
    if tier is None:
        raise LocalLLMError("No reasoning tier configured on the client.")

    model_specs = getattr(client, "_model_specs", None)
    primary_spec = (model_specs or {}).get(tier.primary)
    primary_provider = primary_spec.provider if primary_spec else None

    system_prompt = build_loop_system_prompt(
        company_name=company_name,
        schema_context=schema_context,
        plan_steps=plan or "",
        complexity=complexity.value,
        dialect_notes=build_dialect_notes(schema_cache),
        available_tents=sorted((allowed_tables or {}).keys()),
        provider=primary_provider,
        specialist=profile.name,
    )

    base_effort = REASONING_EFFORT_MAP.get(complexity.value.lower(), "low")
    reasoning_effort = profile.reasoning_effort or base_effort
    api_key = getattr(client.client, "api_key", None)

    agent = build_reasoning_agent(
        ctx=ctx,
        tier=tier,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        system_prompt=system_prompt,
        model_factory=model_factory,
        client=client,
        model_specs=model_specs,
        user_query=user_query,
    )

    try:
        result = await agent.ainvoke({"messages": [HumanMessage(content=user_query)]})
    except (HardAccountError, LocalLLMError, BudgetExhaustedError):
        raise
    except (AgentError, HardModelError, Exception) as e:
        logger.error("loop.agent.fatal | err=%s", e)
        ctx.model_exhausted = True
        return _fallback_answer(ctx), ctx.prior_tool_results, True, ctx.degraded

    answer, exhausted = _extract_final_answer(result.get("messages", []), ctx)
    return answer, ctx.prior_tool_results, exhausted, ctx.degraded


def _extract_final_answer(messages: list, ctx: RunContext) -> tuple[str, bool]:
    for m in reversed(messages):
        if isinstance(m, AIMessage):
            text = _content_text(m.content).strip()
            if text and not m.tool_calls:
                return text, ctx.model_exhausted
    return _fallback_answer(ctx), True


def _fallback_answer(ctx: RunContext) -> str:
    if ctx.final_answer:
        return ctx.final_answer
    return (
        "I was unable to complete the analysis within the available iterations. "
        "Please try rephrasing your query or narrowing the scope."
    )


def _tool_result_content(result: ToolResult) -> str:
    if result.error:
        return json.dumps({"error": result.error})
    content_obj = {"content": result.content[:5000]}
    if result.fixes_applied:
        content_obj["fixes_applied"] = result.fixes_applied
    return json.dumps(content_obj, default=str)


def _count_ai_messages(state) -> int:
    return sum(1 for m in state.get("messages", []) if isinstance(m, AIMessage))


def _last_ai_message(messages: list):
    for m in reversed(messages):
        if isinstance(m, AIMessage):
            return m
    return None


def _message_tokens(message) -> tuple[int, int, int, int]:
    """Best-effort token usage from a langchain model response.

    Providers expose usage inconsistently in ``response_metadata``; when it is
    missing or non-numeric we fall back to 0 tokens. The call itself is always
    counted regardless of token availability. DeepSeek's prompt cache split
    (``prompt_cache_hit_tokens``/``prompt_cache_miss_tokens``) is read when
    present; other providers yield (0, 0).
    """
    if message is None:
        return 0, 0, 0, 0
    meta = getattr(message, "response_metadata", None) or {}
    usage = meta.get("token_usage") or meta.get("usage") or {}
    if isinstance(usage, dict):
        p = usage.get("prompt_tokens") or 0
        c = usage.get("completion_tokens") or 0
        hit = usage.get("prompt_cache_hit_tokens") or 0
        miss = usage.get("prompt_cache_miss_tokens") or 0
        if isinstance(p, int) and isinstance(c, int):
            return p, c, int(hit or 0), int(miss or 0)
    return 0, 0, 0, 0


def _response_message(result):
    """Unwrap a langchain ModelResponse wrapper into the underlying message.

    create_agent's model node returns a ModelResponse whose ``result`` holds the
    actual message (a single-element list), not a BaseMessage directly. Token
    usage and output checks must look inside it.
    """
    if not hasattr(result, "result"):
        return result
    inner = result.result
    if isinstance(inner, list):
        return inner[0] if inner else result
    return inner if inner is not None else result


def _message_has_usable_output(result) -> bool:
    """A model message is usable if it carries a tool call, any answer text,
    or a reasoning trace. A completely empty completion is not."""
    message = _response_message(result)
    if getattr(message, "tool_calls", None):
        return True
    content = getattr(message, "content", "")
    if _content_text(content).strip():
        return True
    return _extract_reasoning(content) is not None


def _content_text(content) -> str:
    """Flatten an AIMessage's content (string or list of parts) to plain text.

    Reasoning parts are excluded so the numeric gate and the final answer only
    see the model's actual answer text.
    """
    if isinstance(content, str):
        return content
    parts = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                ptype = part.get("type")
                text = part.get("text")
                if isinstance(text, str) and ptype in (None, "text"):
                    parts.append(text)
    return "".join(parts)


_FLAGGED_VALUE_RE = re.compile(r"\(=(-?\d+(?:\.\d+)?)\)")


def _flagged_values(issues: list[str]) -> set[float]:
    """The numeric values the static gate flagged in its issue strings.

    Issue strings embed the claimed value as "(=91.8)". Tracking these across
    loop passes lets the gate skip values the model has already rebutted
    instead of re-flagging them forever.
    """
    values: set[float] = set()
    for issue in issues:
        for m in _FLAGGED_VALUE_RE.finditer(issue):
            values.add(float(m.group(1)))
    return values


def _extract_reasoning(content):
    """Pull the reasoning trace out of an AIMessage for the thought event."""
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") in ("reasoning", "thinking"):
                text = part.get("text")
                if isinstance(text, str) and text:
                    return text
    return None


async def _emit(event_bus, event: str, data: dict) -> None:
    try:
        await event_bus.publish(event, data)
    except Exception:
        logger.warning("loop.emit | event=%s | err=emit failed", event, exc_info=True)


def _tool_friendly_name(tool_name: str, arguments: dict) -> str:
    friendly = {
        "run_sql": "Querying database",
        "calculate": "Computing values",
        "financial_ratios": "Computing financial ratios",
        "make_chart": "Generating chart",
        "search_knowledge": "Searching knowledge base",
        "select_tents": "Selecting relevant databases",
        "select_tables": "Selecting relevant tables",
        "fetch_market_data": "Fetching market data",
        "fetch_company_financials": "Fetching company financials",
        "fetch_exchange_rates": "Fetching exchange rates",
    }
    return friendly.get(tool_name, f"Running {tool_name}")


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

    # Charts drawn from live market/financials data (SFAv2 specialists) carry
    # their own source_type; there is no SQL behind them.
    if prov.get("source_type") == "market_data":
        return {
            "tent_id": None,
            "tables": [],
            "columns": prov.get("columns") or [],
            "source_type": "market_data",
            "source_query": prov.get("ticker"),
            "source_expression": None,
        }

    base = _deepest_sql(prov)
    expression = prov.get("expression")

    tables = prov.get("tables") or (base or {}).get("tables") or []
    if not tables and (base or {}).get("collection"):
        tables = [base["collection"]]

    if expression is not None and base is not None:
        source_type = "sql+math"
    elif expression is not None:
        source_type = "math"
    elif base is not None and "collection" in base:
        # MongoDB provenance: the "sql" field holds the JSON Mongo query and
        # the collection identifies the source collection instead of tables.
        source_type = "mongo"
    elif base is not None:
        source_type = "sql"
    else:
        source_type = None

    return {
        "tent_id": (prov.get("tent_id") or (base or {}).get("tent_id")),
        "tables": tables,
        "columns": prov.get("columns") or [],
        "source_type": source_type,
        "source_query": (base or {}).get("sql"),
        "source_expression": expression,
    }


def _graph_sources_provenance(prior_results: list[dict], indices: list[int]) -> dict | None:
    """Per-source provenance for a chart emitted to the frontend.

    One entry per resolved source: the connected tent's display name (label)
    and the tables/collection + columns the chart was built from. Always uses
    the ``sources`` shape so the frontend caption labels every source the same
    way (single- or multi-tent charts).
    """
    entries: list[dict] = []
    for idx in indices:
        prior = prior_results[idx] if 0 <= idx < len(prior_results) else None
        info = _graph_provenance(prior)
        if not info:
            continue
        prov = (prior or {}).get("provenance") or {}
        entries.append({
            "label": prov.get("source_label"),
            "tables": info.get("tables") or [],
            "columns": info.get("columns") or [],
        })
    if not entries:
        return None
    return {"sources": entries}


def _build_chart_template(arguments: dict, payload: dict, prior_results: list[dict]):
    """Build the re-materialization template for an emitted chart payload.

    Returns (config, source):
      config — the execute_graph kwargs used to build the chart (minus the
               source-index args, which are stored as ``source_indices`` relative
               to the flattened ``source``), plus the as-built axis_labels and
               options.
      source — order-preserving grouped list ``[{tent_id, queries: [...]}]`` of
                every source the chart was actually built from (resolved_source_*,
                NOT the model's raw index — execute_graph may fall back to a
                later columns-matching result). Empty when any source is not a
                re-runnable query result (derived/live data), in which case the
                chart is not persisted.

    On materialize, ``source`` is flattened group→query order and the queries
    re-run; ``source_indices`` stays valid because the flatten order is the
    same order the sources were resolved in here.
    """
    resolved = payload.get("resolved_source_indices")
    if not isinstance(resolved, list) or not resolved:
        single = payload.get("resolved_source_index")
        resolved = [single] if isinstance(single, int) else []

    entries: list[dict] = []
    for idx in resolved:
        prior = prior_results[idx] if 0 <= idx < len(prior_results) else None
        info = _graph_provenance(prior)
        if not info or info.get("source_type") not in ("sql", "mongo"):
            return None, []
        tent_id = info.get("tent_id")
        query = info.get("source_query")
        if tent_id is None or not query:
            return None, []
        entries.append({"tent_id": tent_id, "query": query})

    if not entries:
        return None, []

    grouped: list[dict] = []
    for entry in entries:
        if grouped and grouped[-1]["tent_id"] == entry["tent_id"]:
            grouped[-1]["queries"].append(entry["query"])
        else:
            grouped.append({"tent_id": entry["tent_id"], "queries": [entry["query"]]})

    config = {
        k: v
        for k, v in arguments.items()
        if k not in ("source_query_index", "source_query_indices")
    }
    config["source_indices"] = list(range(len(entries)))
    config["axis_labels"] = payload.get("axis_labels") or {}
    config["options"] = payload.get("options") or {}
    return config, grouped
