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
    chart_type: str
    title: str = ""
    x_column: str = ""
    y_column: str = ""
    x_label: str = ""
    y_label: str = ""
    label_column: str = ""
    value_column: str = ""
    value_columns: list[str] = []
    show_points: bool = False
    smooth: bool = False
    fill_area: bool = False
    stacked: bool = False
    horizontal: bool = False
    show_donut: bool = False


class AdvisoryArgs(BaseModel):
    query: str
    category: str  # "macro" | "compliance" | "strategy" | "any"


class MongoArgs(BaseModel):
    tent_id: int
    collection: str
    operation: str = "find"  # "find" | "count"
    filter: dict = Field(default_factory=dict)
    limit: int | None = None


class SelectTentsArgs(BaseModel):
    query: str


class SelectTablesArgs(BaseModel):
    tent_id: int
    query: str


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
    provenance: list[dict] | None = None
