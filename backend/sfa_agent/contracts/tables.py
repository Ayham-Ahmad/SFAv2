import re

from pydantic import BaseModel, ConfigDict, field_validator

_TENT_ID_LABEL = re.compile(r"^(?:tent\s*)?#?\s*(\d+)$", re.IGNORECASE)


def _coerce_tent_id(value) -> int:
    """Tolerate the model echoing the tent's display label instead of the bare
    integer id. The schema blocks are headed "Tent 6 tables:", and
    deepseek-v4-pro copied that into "tent_id": "Tent 6", burning a validation
    retry (attempt 1/5). Handles "6", "Tent 6", "Tent #6", "#6"."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return value
    if isinstance(value, int):
        return value
    match = _TENT_ID_LABEL.match(value.strip())
    if match:
        return int(match.group(1))
    return value


class TableSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_id: int
    tables: list[str]

    @field_validator("tent_id", mode="before")
    @classmethod
    def _normalize_tent_id(cls, value):
        return _coerce_tent_id(value)


class TablesResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tables: list[TableSelection]
