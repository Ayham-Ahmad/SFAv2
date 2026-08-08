from pydantic import BaseModel, ConfigDict


class SchemaSelection(BaseModel):
    """User-provided schema selection for the chat request.

    When ``tent_ids`` is present and non-empty the pipeline skips the tents
    agent and uses exactly those tents. ``tables`` maps tent_id to the tables
    to use (a selected tent without an entry keeps its full schema). ``columns``
    maps tent_id -> {table -> columns} to narrow each table's schema context;
    only present for tables the user explicitly checked at the column level.
    """

    model_config = ConfigDict(extra="forbid")

    tent_ids: list[int] | None = None
    tables: dict[int, list[str]] | None = None
    columns: dict[int, dict[str, list[str]]] | None = None
