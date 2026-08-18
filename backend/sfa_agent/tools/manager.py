import asyncio
import json
import logging

from .registry import allowed_tool_names
from .retrieval import execute_retrieval
from .math import execute_math
from .graph import execute_graph
from .advisory import execute_advisory
from .ratios import execute_ratios
from .mongo import execute_mongo
from .market_data import (
    execute_fetch_market_data,
    execute_fetch_company_financials,
    execute_fetch_exchange_rates,
)
from ..sql_safety.tables import extract_tables
from ..sql_safety.validator import validate_and_fix
from ..exceptions import SQLRejectedError as SQLRejected
from ..contracts.intent import Complexity, Specialist
from ..contracts.tools import ToolCall, ToolResult
from ..agents.tents import run_tents
from ..agents.tables import run_tables
from ..schema_context import build_schema_context, tent_tables
from ..metrics import metrics
from api.config import settings

logger = logging.getLogger("sfa.tools")

_SELECTION_TOOLS = {"select_tents", "select_tables"}


class ToolsManager:
    def __init__(
        self,
        data_mining=None,
        vector_db=None,
        schema_cache: dict[int, dict] | None = None,
        allowed_tables: dict[int, list[str]] | None = None,
        client=None,
        connected_tents: list[dict] | None = None,
    ):
        self.data_mining = data_mining
        self.vector_db = vector_db
        self.schema_cache = schema_cache or {}
        self.allowed_tables = allowed_tables or {}
        self.client = client
        self.connected_tents = connected_tents or []
        # Per-run concurrency limit so a single pipeline never issues more than
        # settings.MAX_CONCURRENT_TOOLS SQL queries at once. Kept on the instance
        # (not module scope) so one slow tenant cannot throttle every other session.
        self._query_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_TOOLS)
        # Per-session cache of LLM selection results so a repeated select_tents /
        # select_tables call does not burn another LLM round-trip. Keys:
        #   ("tents", query)          -> TentsResult
        #   ("tables", tent_id, query) -> TablesResult
        self.selection_cache: dict[tuple, object] = {}
        # Telemetry counters (Phase 4): selection calls, schema expansions, and
        # recovery attempts made after a SQL failure.
        self.stats = {
            "select_tents_calls": 0,
            "select_tables_calls": 0,
            "schema_expansions": 0,
            "recoveries_after_sql_error": 0,
        }
        self._sql_error_seen = False
        # Per-run cache of full datasets re-fetched for charting, keyed by
        # (tent_id, sql) so repeated make_chart calls do not re-query the DB.
        self._chart_data_cache: dict[tuple, tuple[list[dict], list[str]]] = {}

    async def execute(
        self,
        call: ToolCall,
        prior_results: list[dict],
        complexity: Complexity,
        specialist: Specialist | None = None,
    ) -> ToolResult:
        metrics.inc("pipeline_loop_tool_calls", {"tool": call.name})
        # Defensive gate (B-L11): never run a tool the current complexity +
        # specialist is not allowed to advertise/use, even if the LLM emits it.
        allowed_names = allowed_tool_names(complexity, specialist)
        if call.name not in allowed_names:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name=call.name,
                content="",
                error=f"Tool '{call.name}' is not available for {complexity.value} queries.",
            )
        if call.name == "run_sql":
            return await self._run_sql(call, prior_results, complexity)
        elif call.name == "calculate":
            return self._calculate(call, prior_results)
        elif call.name == "make_chart":
            return await self._make_chart(call, prior_results)
        elif call.name == "financial_ratios":
            return self._financial_ratios(call, prior_results)
        elif call.name == "fetch_market_data":
            return await self._fetch_market_data(call)
        elif call.name == "fetch_company_financials":
            return await self._fetch_company_financials(call)
        elif call.name == "fetch_exchange_rates":
            return await self._fetch_exchange_rates(call)
        elif call.name == "search_knowledge":
            return await self._search_knowledge(call)
        elif call.name == "select_tents":
            return await self._select_tents(call)
        elif call.name == "select_tables":
            return await self._select_tables(call)
        else:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name=call.name,
                content="",
                error=f"Unknown tool: {call.name}",
            )

    async def _run_sql(self, call: ToolCall, prior_results: list[dict], complexity: Complexity) -> ToolResult:
        queries = call.arguments.get("queries", [])
        if not queries:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name="run_sql",
                content="",
                error="No queries provided.",
            )

        async with self._query_semaphore:
            results = await execute_retrieval(
                self.data_mining,
                queries,
                self.schema_cache,
                self.allowed_tables,
            )

        content_str = _format_results(results)
        errors = [r.get("error") for r in results if "error" in r]
        if errors:
            metrics.inc("pipeline_loop_sql_errors", amount=len(errors))
            self._sql_error_seen = True
        fixes = []
        for r in results:
            fixes.extend(r.get("fixes_applied", []))

        provenance = []
        for i, r in enumerate(results):
            if "error" in r:
                continue
            q = queries[i] if i < len(queries) else {}
            tent_id = q.get("tent_id") or r.get("tent_id")
            sql = q.get("sql", "")
            tent_schema = self.schema_cache.get(tent_id, {})
            dialect = tent_schema.get("dialect", "sqlite") if isinstance(tent_schema, dict) else "sqlite"
            entry = {
                "query_index": r.get("query_index", i),
                "tent_id": tent_id,
                "sql": sql,
                "columns": r.get("columns", []),
                "source_label": tent_schema.get("db_name") if isinstance(tent_schema, dict) else None,
            }
            if "collection" in r:
                # MongoDB result: provenance carries the collection instead of
                # extracting tables from a non-SQL query string.
                entry["collection"] = r["collection"]
            else:
                entry["tables"] = extract_tables(sql, dialect=dialect)
            provenance.append(entry)

        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="run_sql",
            content=content_str,
            error=errors[0] if errors else None,
            row_count=sum(r.get("row_count", 0) for r in results),
            columns=results[0].get("columns", []) if results else [],
            fixes_applied=fixes or None,
            raw_data=results,
            provenance=provenance or None,
        )

    def _calculate(self, call: ToolCall, prior_results: list[dict]) -> ToolResult:
        args = call.arguments
        result = execute_math(
            source_query_index=args.get("source_query_index", 0),
            columns=args.get("columns", []),
            expression=args.get("expression", ""),
            prior_results=prior_results,
        )
        provenance = None
        if result.get("error") is None:
            resolved = result.get("resolved_source_index")
            provenance = [{
                "resolved_source_index": resolved,
                "expression": args.get("expression", ""),
                "columns": args.get("columns", []),
                "source_provenance": prior_results[resolved].get("provenance") if resolved is not None and 0 <= resolved < len(prior_results) else None,
            }]
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="calculate",
            content=_dict_to_json(result),
            error=result.get("error"),
            row_count=result.get("row_count"),
            columns=result.get("columns"),
            raw_data=result.get("data"),
            provenance=provenance,
        )

    async def _make_chart(self, call: ToolCall, prior_results: list[dict]) -> ToolResult:
        args = dict(call.arguments)
        args.pop("source_query_index", None)
        # Decouple the chart payload from the LLM's capped preview: when the
        # source run_sql result was truncated, re-run the query in full so the
        # chart is built from EVERY row (e.g. a 54K-row dataset) while the model
        # still only ever saw the capped preview.
        enriched = await self._enrich_chart_priors(prior_results)
        result = execute_graph(prior_results=enriched, source_query_index=call.arguments.get("source_query_index", 0), **args)
        if result.get("error") is None:
            # Tell the model how many rows each charted source holds (after any
            # full-data re-fetch), so it can state exact totals instead of
            # exposing preview-cap internals or guessing.
            row_counts = {}
            for idx in result.get("resolved_source_indices") or [result.get("resolved_source_index", 0)]:
                if 0 <= idx < len(enriched):
                    data = enriched[idx].get("data") or []
                    row_counts[idx] = len(data)
            result["source_row_counts"] = row_counts
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="make_chart",
            content=_dict_to_json(result),
            error=result.get("error"),
        )

    def _is_refetchable_prior(self, prior: dict) -> bool:
        """True when a prior result is a raw query result (SQL or MongoDB) that
        can be re-fetched in full for charting — provenance carries the original
        tent_id + sql. Calculations, ratios, and live market series are not."""
        if not prior:
            return False
        prov = prior.get("provenance") or {}
        return bool(prov.get("tent_id") and prov.get("sql"))

    async def _enrich_chart_priors(self, prior_results: list[dict]) -> list[dict]:
        """Return a copy of prior_results in which truncated query results carry
        the FULL result set (bypassing the DB row limit and the validator's auto
        LIMIT) so charts reflect every row. Direct SQL/Mongo results are
        re-fetched; ``calculate``/``financial_ratios`` results whose source was
        truncated are recomputed over the full source. Non-truncated results are
        passed through untouched; failed/empty full-fetches fall back to the
        capped rows."""
        truncated_keys = {
            (p.get("provenance", {}).get("tent_id"), p.get("provenance", {}).get("sql"))
            for p in prior_results
            if p.get("truncated") and self._is_refetchable_prior(p)
        }
        if not truncated_keys:
            return prior_results

        enriched: list[dict] = []
        for p in prior_results:
            if p.get("truncated") and self._is_refetchable_prior(p):
                enriched.append(await self._enrich_direct(p))
            elif self._chained_source(p) in truncated_keys:
                enriched.append(await self._enrich_chained(p))
            else:
                enriched.append(p)
        return enriched

    def _chained_source(self, prior: dict) -> tuple:
        """(tent_id, sql) of the underlying query a calculate/ratios result was
        derived from, or an empty tuple when it has none."""
        sp = (prior.get("provenance") or {}).get("source_provenance") or {}
        if sp.get("tent_id") and sp.get("sql"):
            return (sp["tent_id"], sp["sql"])
        return ()

    async def _enrich_direct(self, p: dict) -> dict:
        prov = p["provenance"]
        tent_id = prov.get("tent_id")
        sql = prov.get("sql", "")
        rows, columns = await self._cached_full_data(tent_id, sql)
        return {
            **p,
            "data": rows or p.get("data", []),
            "columns": columns or p.get("columns", []),
            "truncated": False,
        }

    async def _enrich_chained(self, p: dict) -> dict:
        sp = (p.get("provenance") or {}).get("source_provenance") or {}
        rows, columns = await self._cached_full_data(sp.get("tent_id"), sp.get("sql", ""))
        if not rows:
            return p
        synthetic = {
            "data": rows,
            "columns": columns,
            "provenance": sp,
            "truncated": False,
        }
        prov = p.get("provenance") or {}
        if prov.get("expression") is not None:
            recomputed = execute_math(
                source_query_index=0,
                columns=prov.get("columns", []),
                expression=prov.get("expression", ""),
                prior_results=[synthetic],
            )
        elif prov.get("ratios") is not None:
            recomputed = execute_ratios(
                source_query_index=0,
                ratios=prov.get("ratios", []),
                prior_results=[synthetic],
            )
        else:
            return p
        if recomputed.get("error") or not recomputed.get("data"):
            return p
        return {
            **p,
            "data": recomputed["data"],
            "columns": recomputed.get("columns") or p.get("columns", []),
            "truncated": False,
        }

    async def _cached_full_data(self, tent_id, sql: str) -> tuple[list[dict], list[str]]:
        key = (tent_id, sql)
        if key not in self._chart_data_cache:
            rows, columns = [], []
            if self.data_mining is not None:
                try:
                    async with self._query_semaphore:
                        rows, columns = await self._fetch_full_query(tent_id, sql)
                except Exception:
                    logger.exception("tools.make_chart.full_fetch | tent=%s", tent_id)
            self._chart_data_cache[key] = (rows, columns)
        return self._chart_data_cache[key]

    async def _fetch_full_query(self, tent_id: int, sql: str) -> tuple[list[dict], list[str]]:
        """Run a query against a tent without the preview row cap, returning
        (rows, columns). No auto-LIMIT is added so the FULL dataset comes back;
        an explicit LIMIT the model wrote is still respected. Empty on failure."""
        tent_schema = self.schema_cache.get(tent_id, {})
        if isinstance(tent_schema, dict) and tent_schema.get("db_type") == "mongodb":
            return await self._fetch_full_mongo(tent_id, sql)
        dialect = tent_schema.get("dialect", "sqlite") if isinstance(tent_schema, dict) else "sqlite"
        try:
            validated = validate_and_fix(
                sql,
                dialect=dialect,
                schema=tent_schema,
                allowed_tables=self.allowed_tables.get(tent_id),
                default_limit=None,
            )
        except SQLRejected:
            return [], []
        df = await self.data_mining.execute_sql(
            tent_id, validated.executed_sql, row_limit=settings.CHART_ROW_LIMIT
        )
        if df is None or df.empty:
            return [], []
        return df.to_dict(orient="records"), [str(c) for c in df.columns]

    async def _fetch_full_mongo(self, tent_id: int, raw_sql: str) -> tuple[list[dict], list[str]]:
        """Re-run a MongoDB query JSON with the preview cap raised so charts get
        the FULL result set. Safety checks (filter/pipeline) are re-applied by
        execute_mongo."""
        try:
            query = json.loads(raw_sql)
        except (ValueError, TypeError):
            return [], []
        if not isinstance(query, dict):
            return [], []
        query = dict(query)
        query["tent_id"] = tent_id
        results = await execute_mongo(
            self.data_mining,
            [query],
            row_limit=settings.CHART_ROW_LIMIT,
        )
        r = results[0] if results else {}
        if "error" in r or not r.get("data"):
            return [], []
        return r["data"], r.get("columns", [])

    def _financial_ratios(self, call: ToolCall, prior_results: list[dict]) -> ToolResult:
        args = call.arguments
        result = execute_ratios(
            source_query_index=args.get("source_query_index", 0),
            ratios=args.get("ratios", []),
            prior_results=prior_results,
        )
        provenance = None
        if result.get("error") is None:
            resolved = result.get("resolved_source_index")
            provenance = [{
                "resolved_source_index": resolved,
                "ratios": args.get("ratios", []),
                "source_provenance": prior_results[resolved].get("provenance") if resolved is not None and 0 <= resolved < len(prior_results) else None,
            }]
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="financial_ratios",
            content=_dict_to_json(result),
            error=result.get("error"),
            row_count=result.get("row_count"),
            columns=result.get("columns"),
            raw_data=result.get("data"),
            provenance=provenance,
        )

    async def _fetch_market_data(self, call: ToolCall) -> ToolResult:
        args = call.arguments
        result = await execute_fetch_market_data(
            ticker=args.get("ticker", ""),
            field=args.get("field", "close"),
            period=args.get("period", "1y"),
            interval=args.get("interval", "1d"),
        )
        if result.get("error") is None:
            result["provenance"] = [{
                "source_type": "market_data",
                "ticker": result.get("ticker"),
                "columns": result.get("columns"),
            }]
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="fetch_market_data",
            content=_format_market_result(result),
            error=result.get("error"),
            row_count=result.get("row_count"),
            columns=result.get("columns"),
            raw_data=result.get("data"),
            provenance=result.get("provenance"),
        )

    async def _fetch_company_financials(self, call: ToolCall) -> ToolResult:
        args = call.arguments
        result = await execute_fetch_company_financials(
            ticker=args.get("ticker", ""),
            statement=args.get("statement", "income"),
            period=args.get("period", "annual"),
        )
        if result.get("error") is None:
            result["provenance"] = [{
                "source_type": "market_data",
                "ticker": result.get("ticker"),
                "columns": result.get("columns"),
            }]
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="fetch_company_financials",
            content=_format_financials_result(result),
            error=result.get("error"),
            row_count=result.get("row_count"),
            columns=result.get("columns"),
            raw_data=result.get("data"),
            provenance=result.get("provenance"),
        )

    async def _fetch_exchange_rates(self, call: ToolCall) -> ToolResult:
        args = call.arguments
        result = await execute_fetch_exchange_rates(
            base=args.get("base", "EUR"),
            symbols=args.get("symbols", "USD,EUR,GBP"),
        )
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="fetch_exchange_rates",
            content=_format_forex_result(result),
            error=result.get("error"),
            row_count=result.get("row_count"),
            columns=result.get("columns"),
            raw_data=result.get("data"),
        )

    async def _search_knowledge(self, call: ToolCall) -> ToolResult:
        args = call.arguments
        result = await execute_advisory(
            query=args.get("query", ""),
            category=args.get("category", "any"),
            vector_db=self.vector_db,
        )
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="search_knowledge",
            content=_dict_to_json(result),
        )

    async def _select_tents(self, call: ToolCall) -> ToolResult:
        self.stats["select_tents_calls"] += 1
        metrics.inc("pipeline_loop_selection_calls", {"tool": "select_tents"})
        if self._sql_error_seen:
            self.stats["recoveries_after_sql_error"] += 1
            metrics.inc("pipeline_loop_recoveries_after_sql_error")

        args = call.arguments
        query = args.get("query", "")
        cache_key = ("tents", query)

        if not self.client or not self.connected_tents:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name="select_tents",
                content="",
                error="select_tents unavailable: no LLM client or connected tents configured.",
            )

        reused = cache_key in self.selection_cache
        if reused:
            tents_result = self.selection_cache[cache_key]
        else:
            tents_result = await run_tents(self.client, query, self.connected_tents)
            self.selection_cache[cache_key] = tents_result

        selected_ids = tents_result.tent_ids

        # Hard tenant isolation: connected_tents is exactly THIS company's
        # database set. Whatever the tents agent emitted, only connected tents
        # may ever be referenced or added to the allowlist — a hallucinated
        # cross-company id is dropped here, before it can influence run_sql.
        connected_ids = {t.get("tent_id") for t in self.connected_tents}
        if not connected_ids:
            # Fall back to the schema cache, which is company-scoped too.
            connected_ids = set(self.schema_cache)
        dropped = [tid for tid in selected_ids if tid not in connected_ids]
        if dropped:
            logger.warning(
                "tools.select_tents | drop=%d ids not in company's connected tents | ids=%s | connected=%s",
                len(dropped), dropped, sorted(connected_ids),
            )
        selected_ids = [tid for tid in selected_ids if tid in connected_ids]

        # Atomically expand the allowlist for newly selected tents (build the
        # full new mapping first, then assign once — no partial state).
        new_allowed = dict(self.allowed_tables)
        added = 0
        for tent_id in selected_ids:
            if tent_id not in new_allowed:
                tables = list(tent_tables(self.schema_cache.get(tent_id, {})).keys())
                if tables:
                    new_allowed[tent_id] = tables
                    added += len(tables)
        if added:
            self.stats["schema_expansions"] += added
        self.allowed_tables = new_allowed

        selected_meta = [
            t for t in self.connected_tents if t.get("tent_id") in selected_ids
        ]
        if selected_meta:
            names = ", ".join(
                f"tent {t['tent_id']} ({t.get('tent_name', 'Unnamed')})" for t in selected_meta
            )
        else:
            names = ", ".join(str(i) for i in selected_ids) or "none"

        prefix = "Reused cached tent selection.\n" if reused else ""
        content = (
            f"{prefix}Most relevant tent(s): {names}. "
            "Run SQL against these tents with run_sql."
        )
        logger.info(
            "tools.select_tents | reused=%s | tents=%s | allowed_tents=%d",
            reused, selected_ids, len(self.allowed_tables),
        )
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="select_tents",
            content=content,
        )

    async def _select_tables(self, call: ToolCall) -> ToolResult:
        self.stats["select_tables_calls"] += 1
        metrics.inc("pipeline_loop_selection_calls", {"tool": "select_tables"})
        if self._sql_error_seen:
            self.stats["recoveries_after_sql_error"] += 1
            metrics.inc("pipeline_loop_recoveries_after_sql_error")

        args = call.arguments
        tent_id = args.get("tent_id")
        query = args.get("query", "")

        if not self.client:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name="select_tables",
                content="",
                error="select_tables unavailable: no LLM client configured.",
            )
        if tent_id not in self.schema_cache:
            return ToolResult(
                tool_call_id=call.tool_call_id or "",
                name="select_tables",
                content="",
                error=f"select_tables unavailable: tent {tent_id} is not in the schema cache.",
            )

        cache_key = ("tables", tent_id, query)
        reused = cache_key in self.selection_cache
        if reused:
            tables_result = self.selection_cache[cache_key]
        else:
            tent_schema = tent_tables(self.schema_cache.get(tent_id, {}))
            tables_result = await run_tables(self.client, query, {tent_id: tent_schema})
            self.selection_cache[cache_key] = tables_result

        selected = next(
            (s.tables for s in tables_result.tables if s.tent_id == tent_id),
            [],
        )

        # Atomic allowlist update: union with the previous selection, assigned
        # once so a failure can never leave a half-updated map.
        new_allowed = dict(self.allowed_tables)
        previous = set(new_allowed.get(tent_id, []))
        new_allowed[tent_id] = list(dict.fromkeys([*previous, *selected]))
        self.allowed_tables = new_allowed

        newly_added = [t for t in selected if t not in previous]
        self.stats["schema_expansions"] += len(newly_added)

        if newly_added:
            expanded = {
                tent_id: {
                    name: self.schema_cache[tent_id].get(name, {})
                    for name in newly_added
                }
            }
            prefix = "Reused cached table selection.\n" if reused else ""
            content = (
                f"{prefix}Selected {len(selected)} table(s) for tent {tent_id}. "
                f"Newly added: {', '.join(newly_added)}.\n"
                + build_schema_context(expanded, query)
            )
        else:
            content = (
                f"Schema unchanged: the {len(selected)} requested table(s) for tent "
                f"{tent_id} were already selected ({', '.join(selected) or 'none'}). "
                "Proceed with run_sql."
            )
        logger.info(
            "tools.select_tables | reused=%s | tent=%s | selected=%s | added=%d",
            reused, tent_id, selected, len(newly_added),
        )
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="select_tables",
            content=content,
        )


# Rows of query results rendered into the tool result text so the model can see
# actual values (e.g. exact price ranges for a chart's y-axis). The full rows
# are still stored in raw_data / prior_tool_results for charting.
_MAX_RESULT_TEXT_ROWS = 20


def _format_results(results: list[dict]) -> str:
    lines = []
    for r in results:
        if "error" in r:
            lines.append(f"[Query {r['query_index']}] ERROR: {r['error']}")
        else:
            lines.append(f"[Query {r['query_index']}] {r['row_count']} rows, columns: {r['columns']}")
            if r.get("summary"):
                lines.append(f"  Numeric summary: {r['summary']}")
            if r.get("truncated"):
                lines.append(
                    "  WARNING: the result was capped at the row limit — the data above is "
                    "partial. Re-query with a narrower filter, a $limit stage, or split by "
                    "group key to read the rest (charts built from this result still use "
                    "every row)."
                )
            data = r.get("data") or []
            if data:
                shown = data[:_MAX_RESULT_TEXT_ROWS]
                for row in shown:
                    lines.append(
                        "  " + " ".join(f"{k}={v}" for k, v in row.items())
                    )
                if len(data) > _MAX_RESULT_TEXT_ROWS:
                    lines.append(
                        f"  ... and {len(data) - _MAX_RESULT_TEXT_ROWS} more rows "
                        "(kept in full for charting)."
                    )
    return "\n".join(lines)


# Rows of market data rendered into the tool result text. The full series is
# still stored in raw_data / prior_tool_results for charting.
_MAX_MARKET_TEXT_ROWS = 120


def _format_market_result(result: dict) -> str:
    if "error" in result:
        return f"Error: {result['error']}"
    data = result.get("data") or []
    ticker = result.get("ticker", "")
    field = result.get("field", "close")
    lines = [
        f"[{ticker}] {result.get('row_count', len(data))} rows, "
        f"period={result.get('period', '')} interval={result.get('interval', '')}, source={result.get('source', '')}"
    ]
    for row in data[:_MAX_MARKET_TEXT_ROWS]:
        if "date" in row:
            lines.append(f"  {row['date']}: {row.get(field)}")
        else:
            lines.append(f"  {row}")
    if len(data) > _MAX_MARKET_TEXT_ROWS:
        lines.append(f"  ... and {len(data) - _MAX_MARKET_TEXT_ROWS} more rows (kept for charting).")
    return "\n".join(lines)


def _format_financials_result(result: dict) -> str:
    if "error" in result:
        return f"Error: {result['error']}"
    data = result.get("data") or []
    ticker = result.get("ticker", "")
    lines = [
        f"[{ticker}] {result.get('statement', '')} statement "
        f"({result.get('period', '')}), source={result.get('source', '')}"
    ]
    for row in data:
        parts = ", ".join(f"{k}={v}" for k, v in row.items() if v is not None)
        lines.append(f"  {parts}")
    return "\n".join(lines)


def _format_forex_result(result: dict) -> str:
    if "error" in result:
        return f"Error: {result['error']}"
    data = result.get("data") or []
    lines = [
        f"Exchange rates on {result.get('date', '')} per 1 {result.get('base', '')} "
        f"(source={result.get('source', '')}):"
    ]
    for row in data:
        lines.append(f"  {row.get('currency')}: {row.get('rate_per_base')}")
    return "\n".join(lines)


def _dict_to_json(d: dict) -> str:
    import json
    return json.dumps(d, default=str)


async def execute_tool_call(
    call: ToolCall,
    data_mining=None,
    vector_db=None,
    schema_cache: dict[int, dict] | None = None,
    prior_results: list[dict] | None = None,
    complexity: Complexity = Complexity.ANALYSIS,
    specialist: Specialist | None = None,
    allowed_tables: dict[int, list[str]] | None = None,
    client=None,
    connected_tents: list[dict] | None = None,
) -> ToolResult:
    manager = ToolsManager(
        data_mining=data_mining,
        vector_db=vector_db,
        schema_cache=schema_cache,
        allowed_tables=allowed_tables,
        client=client,
        connected_tents=connected_tents,
    )
    return await manager.execute(
        call=call,
        prior_results=prior_results or [],
        complexity=complexity,
        specialist=specialist,
    )
