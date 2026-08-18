from ..contracts.intent import Complexity, Specialist
from ..specialists import specialist_tool_names


RATIO_OPTIONS = [
    "gross_margin", "operating_margin", "net_margin",
    "current_ratio", "quick_ratio",
    "debt_to_equity", "debt_ratio",
    "return_on_assets", "return_on_equity",
    "asset_turnover", "inventory_turnover",
]

FINANCIAL_RATIOS_TOOL = {
    "type": "function",
    "function": {
        "name": "financial_ratios",
        "description": (
            "Compute standard financial ratios from a previous run_sql result. "
            "The tool finds the required columns by conventional names "
            "(revenue, cost, gross_profit, operating_income, net_income, "
            "total_assets, total_liabilities, total_equity, current_assets, "
            "current_liabilities, inventory, accounts_receivable, "
            "cost_of_goods_sold). Supported ratios: "
            + ", ".join(RATIO_OPTIONS)
            + ". Ratios whose input columns are missing are skipped and "
            "reported as such. Prefer this over hand-writing the same "
            "formulas in calculate."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "source_query_index": {
                    "type": "integer",
                    "description": "Index into prior run_sql results, 0-based",
                },
                "ratios": {
                    "type": "array",
                    "items": {"type": "string", "enum": RATIO_OPTIONS},
                },
            },
            "required": ["source_query_index", "ratios"],
            "additionalProperties": False,
        },
    },
}

FETCH_MARKET_DATA_TOOL = {
    "type": "function",
    "function": {
        "name": "fetch_market_data",
        "description": (
            "Fetch live historical market data for a public stock ticker (e.g. "
            "AAPL, MSFT, TSLA) from Yahoo Finance. Returns daily rows of "
            "date/open/high/low/close/volume for the requested period. "
            "Use this only when the question needs real market data — never for "
            "questions about the company's own connected databases."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Ticker symbol, e.g. AAPL"},
                "field": {
                    "type": "string",
                    "enum": ["open", "high", "low", "close", "volume"],
                    "description": "Price/volume column to report (default close)",
                },
                "period": {
                    "type": "string",
                    "enum": ["1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max"],
                    "description": "Look-back window (default 1y)",
                },
                "interval": {
                    "type": "string",
                    "enum": ["1d", "1wk", "1mo"],
                    "description": "Bar interval (default 1d)",
                },
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
}

FETCH_COMPANY_FINANCIALS_TOOL = {
    "type": "function",
    "function": {
        "name": "fetch_company_financials",
        "description": (
            "Fetch summary financial statements for a public company ticker "
            "from Yahoo Finance. statement is one of income | balance | "
            "cashflow; period is annual | quarterly. Returns the key line "
            "items for the most recent periods (e.g. revenue, net income, "
            "total assets, total equity, operating cash flow). Use only when "
            "the question is about a public company's published statements."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Ticker symbol, e.g. AAPL"},
                "statement": {
                    "type": "string",
                    "enum": ["income", "balance", "cashflow"],
                    "description": "Which statement to fetch (default income)",
                },
                "period": {
                    "type": "string",
                    "enum": ["annual", "quarterly"],
                    "description": "Frequency (default annual)",
                },
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
}

FETCH_EXCHANGE_RATES_TOOL = {
    "type": "function",
    "function": {
        "name": "fetch_exchange_rates",
        "description": (
            "Fetch current European Central Bank reference exchange rates from "
            "frankfurter.app (free, no API key). base is a 3-letter currency "
            "code (default EUR); symbols is a comma-separated list (default "
            "USD,EUR,GBP). Returns today's rate per unit of the base currency, "
            "e.g. base=USD&symbols=EUR gives EUR per USD. Use only for real "
            "currency-conversion questions."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "base": {"type": "string", "description": "3-letter base currency, e.g. EUR (default EUR)"},
                "symbols": {"type": "string", "description": "Comma-separated target currencies, e.g. USD,EUR,GBP"},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
}


RETRIEVAL_TOOL = {
    "type": "function",
    "function": {
        "name": "run_sql",
        "description": (
            "Execute one or more read-only queries against the company's "
            "connected database(s). Use this whenever you need actual data — "
            "never state a number you have not retrieved this way. Each query "
            "requires a tent_id. For a SQL database provide the read-only SQL "
            "text in 'sql'. For a MongoDB tent (db_type: mongodb) MongoDB does not "
            "speak SQL: put a JSON Mongo query in 'sql' instead, e.g. "
            '{"collection": "...", "operation": "find|count|distinct|aggregate", '
            '"filter": {...}, "limit": 20}. Use operation "aggregate" with a '
            '"pipeline" list for grouping/time-series (allowed stages: $match, '
            "$group, $sort, $project, $limit, $unwind); use \"distinct\" with a "
            '"key" field for distinct values.'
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
            "Derived metrics (ratio, margin, %, YoY change) must be computed in the "
            "SQL query and the derived column charted — never chart a raw column "
            "(e.g. net_income) while claiming a ratio/percentage. No calculate for "
            "chart inputs.\n"
            "Always include a `description`: a 1-2 sentence non-technical caption "
            "a reader without SQL knowledge can understand (e.g. what the chart "
            "shows and the takeaway).\n"
            "Parameter guide per chart_type:\n"
            "  bar, line, area, scatter → requires x_column + y_column "
            "(pass value_columns[] instead of y_column for multiple series). "
            "x_column must match the requested granularity (for 'by quarter' use "
            "x_column='quarter', not the year).\n"
            "  pie, doughnut → requires label_column + value_column\n"
            "  candlestick → requires x_column + ohlc_columns=[open, high, low, close]; "
            "optional value_columns[0] plots as volume on a right y-axis\n"
            "  bubble → requires x_column + y_column + size_column (size_column drives "
            "the bubble radius)\n"
            "  histogram → requires a numeric value_column (rows grouped into bins; "
            "optional bins overrides the count, default ~10)\n"
            "  box → requires label_column + value_column (one box plot per label group, "
            "outliers shown)\n"
            "  heatmap → requires x_column + value_columns (cell color intensity = value, "
            "one row per value column)\n"
            "  waterfall → requires x_column + value_column (a single cumulative "
            "increase/decrease/total series)\n"
            "All types accept optional: title, x_label, y_label.\n"
            "Line extras: show_points, smooth, fill_area.\n"
            "Area extras: stacked.\n"
            "Bar extras: horizontal.\n"
            "Pie extras: show_donut.\n"
            "Compound x labels (bar/line/area): pass x_columns=[\"year\", \"quarter\"] "
            "for composite labels like \"2022 / Q1\".\n"
            "Money columns (revenue/profit/cost/sales/...) are formatted as currency "
            "automatically — do not pass y_format for them; only pass y_format to "
            "deliberately override: currency (dollar amounts), percent (fractions "
            "like 0.64 → 64%), compact (1.2K), number, date, text.\n"
            "Format modifiers: signed (true → prefix \"+\" on positive values, e.g. "
            "change %), currency_code (ISO code like \"EUR\"), unit (suffix like "
            "\"per share\").\n"
            "COMPARISONS: to overlay two or more sources on ONE chart (e.g. AAPL vs "
            "GOOGL close), pass source_query_indices (a list of the source_query_index "
            "values to compare) INSTEAD of source_query_index. Each source needs the "
            "same x_column/x_columns and value_columns/y_columns; a line/bar/area "
            "chart is emitted with one series per source. Each number in "
            "source_query_indices is the position of a prior tool result in THIS "
            "conversation — ALL results count (failed ones and other tools too), in "
            "the order returned. Each index must point at a DISTINCT result that has "
            "the x and y columns; two indices hitting the same result (or a result "
            "without those columns) cannot be charted. Count the positions from the "
            "tool results you actually received before calling make_chart.",
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_query_index": {"type": "integer"},
                "source_query_indices": {
                    "type": "array",
                    "items": {"type": "integer"},
                },
                "chart_type": {
                    "type": "string",
                    "enum": [
                        "bar", "line", "pie", "doughnut", "area", "scatter",
                        "candlestick", "bubble", "histogram", "box", "heatmap",
                        "waterfall",
                    ],
                },
                "title": {"type": "string"},
                "description": {"type": "string"},
                "x_column": {"type": "string"},
                "x_columns": {"type": "array", "items": {"type": "string"}},
                "y_column": {"type": "string"},
                "x_label": {"type": "string"},
                "y_label": {"type": "string"},
                "label_column": {"type": "string"},
                "value_column": {"type": "string"},
                "value_columns": {"type": "array", "items": {"type": "string"}},
                "ohlc_columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "candlestick only: [open, high, low, close] column names.",
                },
                "size_column": {
                    "type": "string",
                    "description": "bubble only: column that drives the bubble radius.",
                },
                "bins": {
                    "type": "integer",
                    "description": "histogram only: number of bins (default ~10).",
                },
                "signed": {"type": ["boolean", "string"]},
                "currency_code": {
                    "type": "string",
                    "description": "ISO currency code (e.g. 'EUR') for y-axis money formatting.",
                },
                "unit": {
                    "type": "string",
                    "description": "Unit suffix appended to y-axis values (e.g. 'per share').",
                },
                # Qwen emits booleans as "true"/"false" strings; accept both and
                # coerce at the execute_graph boundary (Error #3).
                "show_points": {"type": ["boolean", "string"]},
                "smooth": {"type": ["boolean", "string"]},
                "fill_area": {"type": ["boolean", "string"]},
                "stacked": {"type": ["boolean", "string"]},
                "horizontal": {"type": ["boolean", "string"]},
                "show_donut": {"type": ["boolean", "string"]},
                "x_format": {
                    "type": "string",
                    "enum": ["number", "compact", "currency", "percent", "date", "text"],
                    "description": "How to format the x axis tick labels.",
                },
                "y_format": {
                    "type": "string",
                    "enum": ["number", "compact", "currency", "percent", "date", "text"],
                    "description": "How to format the y axis tick labels.",
                },
                "y2_format": {
                    "type": "string",
                    "enum": ["number", "compact", "currency", "percent", "date", "text"],
                    "description": "How to format the y2 (right axis) tick labels.",
                },
                "x2_format": {
                    "type": "string",
                    "enum": ["number", "compact", "currency", "percent", "date", "text"],
                    "description": "How to format the x2 (top axis) tick labels.",
                },
            },
            "required": ["source_query_index", "chart_type", "description"],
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
    FINANCIAL_RATIOS_TOOL,
    FETCH_MARKET_DATA_TOOL,
    FETCH_COMPANY_FINANCIALS_TOOL,
    FETCH_EXCHANGE_RATES_TOOL,
    SELECT_TENTS_TOOL,
    SELECT_TABLES_TOOL,
]

ALLOWED_BY_COMPLEXITY = {
    Complexity.LOOKUP: {"run_sql"},
    Complexity.COMPUTATION: {"run_sql", "calculate", "make_chart"},
    Complexity.ANALYSIS: {
        "run_sql", "calculate", "make_chart", "search_knowledge",
        "select_tents", "select_tables",
    },
}


def get_allowed_tools(
    complexity: Complexity,
    specialist: Specialist | None = None,
) -> list[dict]:
    """Tool schemas visible to the model for a complexity (and specialist).

    ``specialist`` defaults to ``None`` (base set only) so existing callers
    keep their behaviour; the pipeline passes the resolved specialist.
    """
    allowed_names = set(ALLOWED_BY_COMPLEXITY[complexity])
    allowed_names |= specialist_tool_names(specialist, complexity)
    return [t for t in ALL_TOOLS if t["function"]["name"] in allowed_names]


def allowed_tool_names(
    complexity: Complexity,
    specialist: Specialist | None = None,
) -> set[str]:
    """Names of the tools a complexity/specialist combination may use."""
    return {t["function"]["name"] for t in get_allowed_tools(complexity, specialist)}
