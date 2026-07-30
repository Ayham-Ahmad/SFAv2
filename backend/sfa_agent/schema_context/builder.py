import re
from collections import Counter


def build_schema_context(
    schema: dict[int, dict],
    query: str,
    token_budget: int = 3000,
) -> str:
    blocks = []
    used = 0

    for tent_id in sorted(schema.keys()):
        ranked = rank_tables_by_relevance(schema[tent_id], query)
        for table in ranked:
            block = _render_table_block(tent_id, table)
            cost = _estimate_tokens(block)
            if used + cost > token_budget:
                continue
            blocks.append(block)
            used += cost

    return "\n\n".join(blocks) if blocks else "(no schema available)"


def rank_tables_by_relevance(
    tables: dict,
    query: str,
) -> list[dict]:
    keywords = _extract_keywords(query)
    scored = []
    for name, info in tables.items():
        score = 0
        for kw in keywords:
            if kw in name.lower():
                score += 3
            cols = info.get("columns", info) if isinstance(info, dict) else info
            if isinstance(cols, list):
                for col in cols:
                    if kw in col.lower():
                        score += 1
        scored.append({"name": name, "info": info, "score": score})
    scored.sort(key=lambda t: t["score"], reverse=True)
    return scored


def _extract_keywords(query: str) -> list[str]:
    stop_words = {
        "a", "an", "the", "is", "are", "was", "were", "be", "been",
        "being", "have", "has", "had", "do", "does", "did", "will",
        "would", "could", "should", "may", "might", "shall", "can",
        "to", "of", "in", "for", "on", "by", "at", "with", "from",
        "as", "into", "through", "during", "before", "after",
        "above", "below", "between", "out", "off", "over", "under",
        "again", "further", "then", "once", "here", "there",
        "and", "but", "or", "nor", "not", "so", "yet", "both",
        "either", "neither", "each", "every", "all", "any", "few",
        "more", "most", "other", "some", "such", "no", "only",
        "own", "same", "what", "which", "who", "whom", "this",
        "that", "these", "those", "it", "its", "me", "my", "we",
        "our", "you", "your", "he", "she", "they", "them", "their",
        "please", "show", "give", "tell", "get", "find",
    }
    tokens = re.findall(r"[a-zA-Z]\w+", query.lower())
    return [t for t in tokens if t not in stop_words and len(t) > 1]


def _render_table_block(tent_id: int, table: dict) -> str:
    name = table["name"]
    info = table["info"]
    if isinstance(info, dict):
        cols = info.get("columns", [])
        row_count = info.get("row_count")
    elif isinstance(info, list):
        cols = info
        row_count = None
    else:
        cols = []
        row_count = None

    lines = [f"Table: {name} (tent {tent_id})"]
    if row_count is not None:
        lines[0] = lines[0].rstrip(")") + f", ~{row_count} rows)"
    if cols:
        lines.append("  Columns:")
        for c in cols:
            lines.append(f"    - {c}")
    return "\n".join(lines)


def _estimate_tokens(text: str) -> int:
    return len(text) // 4 + 1
