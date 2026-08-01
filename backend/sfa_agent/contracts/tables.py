from pydantic import BaseModel, ConfigDict


class TableSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_id: int
    tables: list[str]


class TablesResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tables: list[TableSelection]
