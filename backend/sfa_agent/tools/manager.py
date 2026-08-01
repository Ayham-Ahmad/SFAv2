import asyncio
import logging

from .registry import ALL_TOOLS
from .retrieval import execute_retrieval
from .math import execute_math
from .graph import execute_graph
from .advisory import execute_advisory
from ..sql_safety.tables import extract_tables
from ..contracts.intent import Complexity
from ..contracts.tools import ToolCall, ToolResult

logger = logging.getLogger("sfa.tools")

PHASE_1_INDEPENDENT = {"run_sql", "search_knowledge"}
PHASE_2_DEPENDENT = {"calculate", "make_chart"}

_MAX_CONCURRENT_QUERIES = 4
_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_QUERIES)


class ToolsManager:
    def __init__(
        self,
        data_mining=None,
        vector_db=None,
        schema_cache: dict[int, dict] | None = None,
        allowed_tables: dict[int, list[str]] | None = None,
    ):
        self.data_mining = data_mining
        self.vector_db = vector_db
        self.schema_cache = schema_cache or {}
        self.allowed_tables = allowed_tables or {}

    async def execute(
        self,
        call: ToolCall,
        prior_results: list[dict],
        complexity: Complexity,
    ) -> ToolResult:
        if call.name == "run_sql":
            return await self._run_sql(call, prior_results, complexity)
        elif call.name == "calculate":
            return self._calculate(call, prior_results)
        elif call.name == "make_chart":
            return self._make_chart(call, prior_results)
        elif call.name == "search_knowledge":
            return await self._search_knowledge(call)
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

        async with _semaphore:
            results = await execute_retrieval(
                self.data_mining,
                queries,
                self.schema_cache,
                self.allowed_tables,
            )

        content_str = _format_results(results)
        errors = [r.get("error") for r in results if "error" in r]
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
            provenance.append({
                "query_index": r.get("query_index", i),
                "tent_id": tent_id,
                "sql": sql,
                "tables": extract_tables(sql, dialect=dialect),
                "columns": r.get("columns", []),
            })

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

    def _make_chart(self, call: ToolCall, prior_results: list[dict]) -> ToolResult:
        args = dict(call.arguments)
        args.pop("source_query_index", None)
        result = execute_graph(prior_results=prior_results, source_query_index=call.arguments.get("source_query_index", 0), **args)
        return ToolResult(
            tool_call_id=call.tool_call_id or "",
            name="make_chart",
            content=_dict_to_json(result),
            error=result.get("error"),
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


def _format_results(results: list[dict]) -> str:
    lines = []
    for r in results:
        if "error" in r:
            lines.append(f"[Query {r['query_index']}] ERROR: {r['error']}")
        else:
            lines.append(f"[Query {r['query_index']}] {r['row_count']} rows, columns: {r['columns']}")
            if r.get("summary"):
                lines.append(f"  Numeric summary: {r['summary']}")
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
    allowed_tables: dict[int, list[str]] | None = None,
) -> ToolResult:
    manager = ToolsManager(
        data_mining=data_mining,
        vector_db=vector_db,
        schema_cache=schema_cache,
        allowed_tables=allowed_tables,
    )
    return await manager.execute(
        call=call,
        prior_results=prior_results or [],
        complexity=complexity,
    )
