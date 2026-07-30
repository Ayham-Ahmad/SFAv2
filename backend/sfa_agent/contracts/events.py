from pydantic import BaseModel


class SSEEvent(BaseModel):
    event: str
    data: dict


class SessionEvent(BaseModel):
    session_id: int
    query_echo: str


class StepEvent(BaseModel):
    stage: str
    label: str


class ThoughtEvent(BaseModel):
    iteration: int
    text: str


class ToolCallEvent(BaseModel):
    tool: str
    friendly: str
    detail: dict | None = None


class ToolResultEvent(BaseModel):
    tool: str
    row_count: int | None = None
    columns: list[str] | None = None
    fixes_applied: list[str] | None = None
    error: str | None = None


class GraphEvent(BaseModel):
    chart_config: dict


class AnswerEvent(BaseModel):
    text: str
    verified: bool
    citations: list[str] = []


class ErrorEvent(BaseModel):
    code: str
    message: str


class DoneEvent(BaseModel):
    pass
