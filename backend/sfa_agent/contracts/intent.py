from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict


class Intent(str, Enum):
    FINANCIAL = "FINANCIAL"
    GREETING = "GREETING"
    IRRELEVANT = "IRRELEVANT"


class Complexity(str, Enum):
    NONE = "NONE"
    LOOKUP = "LOOKUP"
    COMPUTATION = "COMPUTATION"
    ANALYSIS = "ANALYSIS"


class Specialist(str, Enum):
    FUNDAMENTAL = "FUNDAMENTAL"
    MARKET = "MARKET"
    NEWS = "NEWS"
    RISK = "RISK"
    REPORTING = "REPORTING"


class IntentResult(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra=lambda schema: schema.update({
            "required": list(schema.get("properties", {}).keys())
        }),
    )

    intent: Intent
    complexity: Complexity = Complexity.NONE
    specialist: Optional[Specialist] = None
    confidence: float
    canned_response: str
