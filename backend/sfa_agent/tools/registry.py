from ..contracts.intent import Complexity


RETRIEVAL_TOOL = {
    "type": "function",
    "function": {
        "name": "run_sql",
        "description": (
            "Execute one or more read-only SELECT queries against the company's "
            "connected database(s). Use this whenever you need actual data — "
            "never state a number you have not retrieved this way."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tent_id": {"type": "integer"},
                            "sql": {"type": "string"},
                        },
                        "required": ["tent_id", "sql"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["queries"],
            "additionalProperties": False,
        },
    },
}

MATH_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate",
        "description": (
            "Run a vectorized numeric expression (numexpr syntax) against columns "
            "from a previous run_sql result. "
            "To compare a row to the one before it (period-over-period), append `_prev` "
            "to the column name in both `columns` and `expression`. "
            "The system auto-detects `_prev` columns so you only need the base column "
            "in `columns` — `_prev` is inferred automatically. "
            "Example: columns=[\"revenue\"], "
            "expression=\"(revenue - revenue_prev) / revenue_prev * 100\" "
            "computes the growth rate between consecutive rows."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "source_query_index": {
                    "type": "integer",
                    "description": "Index into prior run_sql results, 0-based",
                },
                "columns": {"type": "array", "items": {"type": "string"}},
                "expression": {"type": "string"},
            },
            "required": ["source_query_index", "columns", "expression"],
            "additionalProperties": False,
        },
    },
}

GRAPH_TOOL = {
    "type": "function",
    "function": {
        "name": "make_chart",
        "description": (
            "Generate a chart from a previous run_sql result. "
            "Parameter guide per chart_type:\n"
            "  bar, line, area, scatter → requires x_column + y_column\n"
            "  pie → requires label_column + value_column\n"
            "  radar → requires label_column + value_columns[]\n"
            "All types accept optional: title, x_label, y_label.\n"
            "Line extras: show_points, smooth, fill_area.\n"
            "Area extras: stacked.\n"
            "Bar extras: horizontal.\n"
            "Pie extras: show_donut."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_query_index": {"type": "integer"},
                "chart_type": {
                    "type": "string",
                    "enum": ["bar", "line", "pie", "area", "scatter", "radar"],
                },
                "title": {"type": "string"},
                "x_column": {"type": "string"},
                "y_column": {"type": "string"},
                "x_label": {"type": "string"},
                "y_label": {"type": "string"},
                "label_column": {"type": "string"},
                "value_column": {"type": "string"},
                "value_columns": {"type": "array", "items": {"type": "string"}},
                # Qwen emits booleans as "true"/"false" strings; accept both and
                # coerce at the execute_graph boundary (Error #3).
                "show_points": {"type": ["boolean", "string"]},
                "smooth": {"type": ["boolean", "string"]},
                "fill_area": {"type": ["boolean", "string"]},
                "stacked": {"type": ["boolean", "string"]},
                "horizontal": {"type": ["boolean", "string"]},
                "show_donut": {"type": ["boolean", "string"]},
            },
            "required": ["source_query_index", "chart_type"],
            "additionalProperties": False,
        },
    },
}

ADVISORY_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "Search institutional knowledge (macro outlook, compliance, strategy documents) "
            "via similarity search. Only call this when the question needs context beyond "
            "the company's own numbers — do not call for simple numeric lookups."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {
                    "type": "string",
                    "enum": ["macro", "compliance", "strategy", "any"],
                },
            },
            "required": ["query", "category"],
            "additionalProperties": False,
        },
    },
}

MONGO_TOOL = {
    "type": "function",
    "function": {
        "name": "run_mongo",
        "description": (
            "Query a MongoDB collection on a MongoDB tent. MongoDB does not speak SQL, so "
            "this tool is the ONLY way to read data from a MongoDB source (never use run_sql "
            "for it). Specify the collection, an operation ('find' returns matching documents, "
            "'count' returns a single row with a 'total' column), and an optional filter as a "
            "JSON object. Only call this when the target tent is a MongoDB database."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "tent_id": {"type": "integer"},
                "collection": {"type": "string"},
                "operation": {"type": "string", "enum": ["find", "count"]},
                "filter": {"type": "object", "additionalProperties": True},
                "limit": {"type": "integer"},
            },
            "required": ["tent_id", "collection"],
            "additionalProperties": False,
        },
    },
}

SELECT_TENTS_TOOL = {
    "type": "function",
    "function": {
        "name": "select_tents",
        "description": (
            "Re-run the database (tent) selection stage for your query. Use this "
            "when the data you need is not in any tent you have already used, or "
            "when the first tent selection missed a relevant database. Returns the "
            "tent(s) most relevant to the query and makes their tables queryable."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}

SELECT_TABLES_TOOL = {
    "type": "function",
    "function": {
        "name": "select_tables",
        "description": (
            "Re-run the table selection stage for a specific tent (database). Use "
            "this when run_sql reports that a table or column does not exist in the "
            "currently selected schema. Returns the tables most relevant to your "
            "query and expands the allowed schema so you can query them next."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "tent_id": {"type": "integer"},
                "query": {"type": "string"},
            },
            "required": ["tent_id", "query"],
            "additionalProperties": False,
        },
    },
}

ALL_TOOLS = [
    RETRIEVAL_TOOL,
    MATH_TOOL,
    GRAPH_TOOL,
    ADVISORY_TOOL,
    MONGO_TOOL,
    SELECT_TENTS_TOOL,
    SELECT_TABLES_TOOL,
]

ALLOWED_BY_COMPLEXITY = {
    Complexity.LOOKUP: {"run_sql"},
    Complexity.COMPUTATION: {"run_sql", "calculate"},
    Complexity.ANALYSIS: {
        "run_sql", "calculate", "make_chart", "search_knowledge", "run_mongo",
        "select_tents", "select_tables",
    },
}


def get_allowed_tools(complexity: Complexity) -> list[dict]:
    allowed_names = ALLOWED_BY_COMPLEXITY[complexity]
    return [t for t in ALL_TOOLS if t["function"]["name"] in allowed_names]
