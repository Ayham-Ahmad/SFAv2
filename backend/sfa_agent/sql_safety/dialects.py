DIALECT_NOTES = {
    "sqlite": "Use double quotes for identifiers, single quotes for strings.",
    "postgres": 'Use double quotes for identifiers. Use EXTRACT(YEAR FROM date) for date parts.',
    "mysql": "Use backticks for identifiers, single quotes for strings. Use YEAR(date) for date parts.",
}


def get_dialect_notes(dialect: str) -> str:
    return DIALECT_NOTES.get(dialect, "")
