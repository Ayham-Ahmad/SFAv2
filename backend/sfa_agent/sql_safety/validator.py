from pydantic import BaseModel
import sqlglot
from sqlglot import exp

from ..exceptions import SQLRejectedError as SQLRejected
from .schema_expand import is_select_star, resolve_table, expand_star
from .tables import extract_tables

DEFAULT_LIMIT = 500


class SQLValidationResult(BaseModel):
    original_sql: str
    executed_sql: str
    fixes_applied: list[str]


def _outermost_select(tree: exp.Expression) -> exp.Select | exp.Union:
    if isinstance(tree, exp.Union):
        return tree
    if isinstance(tree, exp.Select) and isinstance(tree.args.get("with_"), exp.With):
        return tree
    return tree


def _has_limit(node: exp.Select | exp.Union) -> bool:
    return node.args.get("limit") is not None


_AGGREGATE_NODES = (
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Stddev,
    exp.Variance,
    exp.Median,
    exp.GroupConcat,
    exp.ArrayAgg,
)


def _is_aggregate(proj: exp.Expression) -> bool:
    node = proj.this if isinstance(proj, exp.Alias) else proj
    return isinstance(node, _AGGREGATE_NODES)


def _is_count_only(select_node: exp.Select) -> bool:
    projections = select_node.expressions
    if not projections:
        return False
    if not all(_is_aggregate(p) for p in projections):
        return False
    if select_node.args.get("group") is not None:
        return False
    return True


def validate_and_fix(
    sql: str,
    dialect: str = "sqlite",
    schema: dict | None = None,
    allowed_tables: list[str] | None = None,
) -> SQLValidationResult:
    if schema is None:
        schema = {}

    try:
        statements = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError as e:
        raise SQLRejected(f"Could not parse SQL: {e}")

    if not statements:
        raise SQLRejected("No SQL statement found.")
    if len(statements) > 1:
        raise SQLRejected(
            f"Multiple SQL statements are not allowed (got {len(statements)})."
        )

    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.With, exp.Union)):
        raise SQLRejected(f"Only SELECT/WITH statements are allowed, got {type(tree).__name__}.")

    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter, exp.Create)
    if any(tree.find(node_type) for node_type in forbidden):
        raise SQLRejected("Query contains a write/DDL operation. Only reads are allowed.")

    if allowed_tables is not None:
        allowed = set(allowed_tables)
        referenced = extract_tables(sql, dialect=dialect)
        if not referenced:
            raise SQLRejected("Could not identify any table in the query.")
        disallowed = []
        for ref in referenced:
            if ref in allowed:
                continue
            if "." not in ref and ref in allowed:
                continue
            disallowed.append(ref)
        if disallowed:
            raise SQLRejected(
                f"Query references table(s) outside the allowed schema: {', '.join(disallowed)}."
            )

    fixes = []

    for select in tree.find_all(exp.Select):
        if is_select_star(select):
            table = resolve_table(select, schema)
            if table and table in schema:
                col_names = [col.split(":")[0].strip() for col in schema[table].get("columns", [])]
                if col_names:
                    expand_star(select, col_names)
                    fixes.append(f"Expanded SELECT * to explicit columns for `{table}`.")

    outer = _outermost_select(tree)
    is_bounded = _has_limit(outer) or _is_count_only(outer) or isinstance(tree, exp.Show)
    if not is_bounded:
        outer.set("limit", exp.Limit(expression=exp.Literal.number(DEFAULT_LIMIT)))
        fixes.append(f"Added LIMIT {DEFAULT_LIMIT} (none was present).")

    return SQLValidationResult(
        original_sql=sql,
        executed_sql=tree.sql(dialect=dialect),
        fixes_applied=fixes,
    )
