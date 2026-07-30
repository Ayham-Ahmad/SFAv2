from pydantic import BaseModel, ConfigDict


class TablesResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tables: dict[int, list[str]]
