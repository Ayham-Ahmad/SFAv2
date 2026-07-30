import asyncio
from typing import Any, Protocol


class VectorDB(Protocol):
    async def similarity_search(self, query: str, k: int = 3) -> list[dict]: ...


async def execute_advisory(
    query: str,
    category: str,
    vector_db: Any | None = None,
) -> dict:
    if vector_db is None:
        return {
            "text": "No knowledge base is available. Answer from the data you have retrieved.",
            "sources": [],
        }

    try:
        if hasattr(vector_db, "asimilarity_search"):
            raw = await vector_db.asimilarity_search(
                query=f"[{category}] {query}",
                k=3,
            )
        else:
            loop = asyncio.get_running_loop()
            raw = await loop.run_in_executor(
                None,
                lambda: vector_db.similarity_search(
                    query=f"[{category}] {query}",
                    k=3,
                ),
            )
    except Exception as e:
        return {
            "text": f"Knowledge search failed: {e}",
            "sources": [],
        }

    if not raw:
        return {
            "text": "No relevant knowledge found for this query.",
            "sources": [],
        }

    combined = "\n\n".join(
        r.page_content if hasattr(r, "page_content") else
        r.get("content", "") if isinstance(r, dict) else
        str(r)
        for r in raw
    )

    sources = []
    for r in raw:
        if hasattr(r, "metadata") and "source" in r.metadata:
            sources.append(r.metadata["source"])
        elif isinstance(r, dict) and "source" in r:
            sources.append(r["source"])

    return {
        "text": combined,
        "sources": sources,
    }
