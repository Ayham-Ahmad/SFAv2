from enum import IntEnum
from pydantic import BaseModel, create_model

from ..llm_client import LLMClient
from ..contracts import TentsResult
from .base import run_structured

TENTS_PROMPT = (
    "You are a database selection agent. The user's query may require data from "
    "one or more connected databases (called 'tents'). Given the query and the "
    "list of available tents, return the IDs of the tent(s) most relevant to "
    "answering the question. Only include a tent if its likely to contain "
    "relevant financial or operational data for this specific query.\n\n"
    "Be economical: usually ONE tent answers a query. Only select more than one "
    "when the query genuinely needs data from several tents — every extra tent "
    "widens the schema and wastes tokens downstream.\n\n"
    "IMPORTANT — output rules:\n"
    "- Return each tent ID as its own separate element in the JSON array.\n"
    "- Never concatenate, merge, or combine multiple IDs into one number.\n"
    "  For example, for tents 7, 6 and 5 return [7, 6, 5] — never [765] or [76543].\n"
    "- Only use IDs that are listed below as available. Every value you emit must "
    "be exactly one of the available IDs, one digit per element.\n"
)


def _build_tent_schema(valid_ids: list[int]) -> dict:
    """Build a strict-mode JSON schema that constrains tent_ids to connected
    tent IDs, making structurally impossible to emit an invalid ID (§2.3)."""
    return {
        "name": "TentsResult",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "tent_ids": {
                    "type": "array",
                    "items": {
                        "type": "integer",
                        "enum": valid_ids,
                    },
                },
            },
            "required": ["tent_ids"],
            "additionalProperties": False,
        },
    }


async def run_tents(
    client: LLMClient,
    query: str,
    connected_tents: list[dict],
) -> TentsResult:
    if len(connected_tents) == 1:
        return TentsResult(tent_ids=[connected_tents[0]["tent_id"]])

    tent_list = "\n".join(
        f"- ID {t['tent_id']}: {t.get('tent_name', 'Unnamed')}"
        for t in connected_tents
    )
    valid_ids = [t["tent_id"] for t in connected_tents]
    json_schema = _build_tent_schema(valid_ids)

    result = await run_structured(
        client,
        system_prompt=TENTS_PROMPT,
        user_content=f"Query: {query}\n\nAvailable tents:\n{tent_list}",
        output_model=TentsResult,
        schema_override=json_schema,
    )
    if result is not None:
        return result

    return TentsResult(tent_ids=valid_ids)
