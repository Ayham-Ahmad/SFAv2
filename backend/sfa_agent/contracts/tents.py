from pydantic import BaseModel, ConfigDict, field_validator

from .tables import _coerce_tent_id


class TentsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_ids: list[int]

    @field_validator("tent_ids", mode="before")
    @classmethod
    def _normalize_tent_ids(cls, value):
        if not isinstance(value, list):
            return value
        return [_coerce_tent_id(v) for v in value]
