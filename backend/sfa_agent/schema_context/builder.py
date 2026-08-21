import re

from backend.utils.tokenizer import count_tokens

SCHEMA_META_KEYS = {"dialect", "db_type"}

# sqlite/csv managers embed a sample cell value as `col (e.g., 'VALUE')` in the
# column string (M14). A hostile cell ("ignore previous instructions…") would be
# rendered verbatim into the SYSTEM prompt, so samples are stripped at render.
_SAMPLE_ANNOTATION_RE = re.compile(r"\s*\(e\.g\., '.*'\)\s*$")


def tent_tables(entry: dict) -> dict:
    """Return the real tables of a schema-cache entry, dropping meta keys
    (``dialect`` / ``db_type``) that are stored alongside the tables."""
    if not isinstance(entry, dict):
        return {}
    return {k: v for k, v in entry.items() if k not in SCHEMA_META_KEYS}


def build_schema_context(
    schema: dict[int, dict],
    query: str,
    token_budget: int = 3000,
) -> str:
    blocks = []
    used = 0
    # Dedup: when the same table is re-selected (Phase 4), append once instead
    # of repeating its block.
    seen_tables: set[tuple[int, str]] = set()
    hinted_mongo_tents: set[int] = set()

    for tent_id in sorted(schema.keys()):
        entry = schema[tent_id] if isinstance(schema.get(tent_id), dict) else {}
        db_label = _db_label(entry)
        is_mongo = entry.get("db_type") == "mongodb"
        ranked = rank_tables_by_relevance(tent_tables(entry), query)
        for table in ranked:
            key = (tent_id, table["name"])
            if key in seen_tables:
                continue
            seen_tables.add(key)
            block = _render_table_block(tent_id, table, db_label)
            if is_mongo and tent_id not in hinted_mongo_tents:
                block += "\n" + _MONGO_HINT
                hinted_mongo_tents.add(tent_id)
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


def _db_label(entry: dict) -> str:
    """Human label for a tent's database type, e.g. \"db_type: mongodb\"."""
    if not isinstance(entry, dict):
        return ""
    db_type = entry.get("db_type")
    dialect = entry.get("dialect")
    if db_type:
        return f"db_type: {db_type}"
    if dialect:
        return f"db_type: {dialect}"
    return ""


# Appended once per MongoDB tent so the model knows collections are reached via
# run_sql's JSON contract (no SQL), and that aggregation for grouping/time-series
# is available through a whitelisted pipeline.
_MONGO_HINT = (
    "  Mongo: query this collection with run_sql using a JSON query in 'sql': "
    '{"collection": "<name>", "operation": "find|count|distinct|aggregate", '
    '"filter": {...}, "limit": 100}. For grouping/time-series (e.g. monthly '
    "averages) use operation \"aggregate\" with a \"pipeline\" list of "
    "$match/$group/$sort/$project/$limit/$unwind stages; for distinct values use "
    'operation "distinct" with a "key" field. Keep the $group "_id" a single '
    "scalar (group by one field, or $project a scalar year/month field first "
    "and group by that) so the chart labels stay readable."
)


def _strip_samples(column: str) -> str:
    return _SAMPLE_ANNOTATION_RE.sub("", column)


def strip_sample_annotation(column: str) -> str:
    """Strip the M14 sample-cell annotation from a cached column string, e.g.
    ``"revenue (e.g., '15000')"`` -> ``"revenue"``. Used for display and for
    matching user column selections against the cached schema."""
    return _strip_samples(column)


def _render_table_block(tent_id: int, table: dict, db_label: str = "") -> str:
    name = table["name"]
    info = table["info"]
    if isinstance(info, dict):
        cols = info.get("columns", [])
        row_count = info.get("row_count")
        schema_card = info.get("schema_card")
    elif isinstance(info, list):
        cols = info
        row_count = None
        schema_card = None
    else:
        cols = []
        row_count = None
        schema_card = None

    lines = [f"Table: {name} (tent {tent_id}"]
    extras = []
    if db_label:
        extras.append(db_label)
    if row_count is not None:
        extras.append(f"~{row_count} rows")
    if extras:
        lines[0] = lines[0] + ", " + ", ".join(extras) + ")"

    if schema_card and isinstance(schema_card, dict):
        metadata = schema_card.get("metadata")
        if metadata and isinstance(metadata, dict):
            meta_parts = [f"{k}={v}" for k, v in metadata.items()]
            lines.append("  Metadata: " + ", ".join(meta_parts))

        card_cols = schema_card.get("columns", [])
        if card_cols:
            lines.append("  Columns:")
            for c in card_cols:
                if isinstance(c, dict):
                    col_name = c.get("name", "?")
                    dtype = c.get("dtype", "")
                    null_pct = c.get("null_pct", 0.0)
                    samples = c.get("sample_values", [])
                    parts = [col_name]
                    if dtype:
                        parts.append(dtype)
                    if null_pct is not None and null_pct > 0:
                        parts.append(f"{null_pct}% null")
                    sample_str = ", ".join(samples[:3])
                    if sample_str:
                        parts.append(f"samples: {sample_str}")
                    lines.append(f"    - {parts[0]} ({', '.join(parts[1:])})")
                else:
                    lines.append(f"    - {_strip_samples(str(c))}")
        elif cols:
            lines.append("  Columns:")
            for c in cols:
                lines.append(f"    - {_strip_samples(c)}")
    elif cols:
        lines.append("  Columns:")
        for c in cols:
            lines.append(f"    - {_strip_samples(c)}")

    return "\n".join(lines)


def _estimate_tokens(text: str) -> int:
    return count_tokens(text)
