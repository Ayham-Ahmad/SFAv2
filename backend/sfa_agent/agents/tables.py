from ..llm_client import LLMClient
from ..contracts import TableSelection, TablesResult
from .base import run_structured

TABLES_PROMPT = (
    "You are a schema selection agent. Given a user query and a list of database "
    "tables (with columns and types), return only the tables that contain data "
    "relevant to answering the query. Be precise — include a table only if at "
    "least one of its columns is likely needed."
)


async def run_tables(
    client: LLMClient,
    query: str,
    schema_by_tent: dict[int, dict],
) -> TablesResult:
    if len(schema_by_tent) == 1:
        tent_id = next(iter(schema_by_tent))
        tables = list(schema_by_tent[tent_id].keys())
        if len(tables) == 1:
            return TablesResult(tables=[TableSelection(tent_id=tent_id, tables=tables)])

    schema_blocks = []
    for tent_id, schema in schema_by_tent.items():
        block = [f"Tent {tent_id} tables:"]
        for table_name, info in schema.items():
            cols = info.get("columns", info) if isinstance(info, dict) else []
            col_list = ", ".join(cols) if isinstance(cols, list) else str(cols)
            block.append(f"  - {table_name}: {col_list}")
        schema_blocks.append("\n".join(block))

    result = await run_structured(
        client,
        system_prompt=TABLES_PROMPT,
        user_content=(
            f"Query: {query}\n\n"
            f"Schema:\n{chr(10).join(schema_blocks)}"
        ),
        output_model=TablesResult,
    )

    if result is not None and result.tables:
        return result

    fallback = [
        TableSelection(tent_id=tent_id, tables=list(schema.keys()))
        for tent_id, schema in schema_by_tent.items()
    ]
    return TablesResult(tables=fallback)
