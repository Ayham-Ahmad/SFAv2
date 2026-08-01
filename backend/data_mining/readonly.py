import sqlglot
from sqlglot import exp

_READ_NODES = (exp.Select, exp.With, exp.Union, exp.Show, exp.Pragma)
_WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter, exp.Create)


def is_read_only_sql(query: str, dialect: str = "sqlite") -> bool:
    """True only when `query` is a single read-only statement.

    Unlike a plain prefix check this accepts WITH/CTE, UNION, SHOW and PRAGMA
    while still rejecting any statement that contains a write or DDL node.
    """
    try:
        statements = sqlglot.parse(query, read=dialect)
    except sqlglot.errors.ParseError:
        return False

    if not statements or len(statements) > 1:
        return False

    tree = statements[0]
    if not isinstance(tree, _READ_NODES):
        return False
    if any(tree.find(node_type) for node_type in _WRITE_NODES):
        return False
    return True
