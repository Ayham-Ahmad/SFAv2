import sqlglot
from sqlglot import exp

_READ_NODES = (exp.Select, exp.With, exp.Union, exp.Show)
_WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter, exp.Create)

# Dangerous functions that are syntactically read-only but read arbitrary
# files, block/DoS, or mutate server state. ``LOAD_FILE`` reads server files
# (MySQL FILE privilege); ``BENCHMARK``/``GET_LOCK``/``SLEEP``/``MASTER_POS_WAIT``
# are DoS/blocking primitives; ``SYS_*`` are MySQL UDF backdoors.
_FUNCTION_DENYLIST = {
    "LOAD_FILE",
    "BENCHMARK",
    "GET_LOCK",
    "RELEASE_LOCK",
    "IS_FREE_LOCK",
    "IS_USED_LOCK",
    "SLEEP",
    "MASTER_POS_WAIT",
}


def _denylisted_function(name: str) -> bool:
    upper = name.upper()
    if upper in _FUNCTION_DENYLIST:
        return True
    if upper.startswith("SYS_"):
        return True
    return False


def is_read_only_sql(query: str, dialect: str = "sqlite") -> bool:
    """True only when `query` is a single safe read-only statement.

    Accepts SELECT/WITH/UNION/SHOW, rejects multi-statement input, any
    write/DDL node, lock clauses (``FOR UPDATE``), PRAGMA statements, and
    denylisted read-only-but-abusive functions.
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
    if tree.find(exp.Lock):
        return False
    if tree.find(exp.Pragma):
        return False
    for node in tree.find_all(exp.Anonymous):
        if _denylisted_function(node.name):
            return False
    for node in tree.find_all(exp.Func):
        if _denylisted_function(node.sql_name() or node.name):
            return False
    return True
