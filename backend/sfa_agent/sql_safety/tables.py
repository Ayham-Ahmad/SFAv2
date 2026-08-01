import sqlglot
from sqlglot import exp


def extract_tables(sql: str, dialect: str = "sqlite") -> list[str]:
    """Extract the real base table names referenced by a SELECT query.

    Skips common-table-expression names and subquery aliases so the result is
    the set of tables the data actually comes from.
    """
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except sqlglot.errors.ParseError:
        return []

    cte_names = {
        cte.alias_or_name
        for cte in tree.find_all(exp.CTE)
    }

    tables = []
    seen = set()
    for node in tree.find_all(exp.Table):
        name = node.name
        if not name or name in cte_names or name in seen:
            continue
        seen.add(name)
        tables.append(name)
    return tables
