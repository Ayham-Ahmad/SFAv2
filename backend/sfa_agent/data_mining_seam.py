from typing import Protocol
import pandas as pd


class DataMiningClient(Protocol):
    async def execute_sql(self, tent_id: int, sql: str) -> pd.DataFrame: ...
    async def get_schema(self, tent_id: int) -> dict:
        ...
