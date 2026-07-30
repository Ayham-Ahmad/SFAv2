from pydantic import BaseModel, ConfigDict


class TentsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_ids: list[int]
