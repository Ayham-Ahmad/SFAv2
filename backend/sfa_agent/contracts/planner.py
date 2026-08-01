from enum import Enum
from pydantic import BaseModel, ConfigDict, Field


class ToolName(str, Enum):
    RUN_SQL = "run_sql"
    CALCULATE = "calculate"
    MAKE_CHART = "make_chart"
    SEARCH_KNOWLEDGE = "search_knowledge"


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_number: int
    tool: ToolName
    goal: str
    sql_hint: str | None = None


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[PlanStep] = Field(max_length=5)
