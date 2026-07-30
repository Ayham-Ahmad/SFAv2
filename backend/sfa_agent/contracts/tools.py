from pydantic import BaseModel, Field


class RetrievalQuery(BaseModel):
    tent_id: int
    sql: str


class RetrievalArgs(BaseModel):
    queries: list[RetrievalQuery]


class MathArgs(BaseModel):
    source_query_index: int
    columns: list[str]
    expression: str


class GraphArgs(BaseModel):
    source_query_index: int
    chart_type: str  # enum validated at tool definition level
    title: str
    x_column: str
    y_column: str


class AdvisoryArgs(BaseModel):
    query: str
    category: str  # "macro" | "compliance" | "strategy" | "any"


class ToolCall(BaseModel):
    name: str
    arguments: dict
    tool_call_id: str | None = None


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    content: str
    error: str | None = None
    row_count: int | None = None
    columns: list[str] | None = None
    fixes_applied: list[str] | None = None
    raw_data: list[dict] | None = None
