import re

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


# Strips the sample-cell annotation sqlite attaches to cached columns
# ("revenue (e.g., '15000')" -> "revenue"). Parsed only to recover the exact
# stored column name for quoting; never rendered into any prompt here.
_SAMPLE_ANNOTATION_RE = re.compile(r"\s*\(e\.g\., '.*'\)\s*$")


def _parse_column_name(column: str) -> str:
    """Recover the bare column name from a schema entry ("Date: date",
    "revenue (e.g., '15000')", "`Close`")."""
    name = _SAMPLE_ANNOTATION_RE.sub("", column)
    name = name.split(":", 1)[0].strip()
    for ch in '"`[]':
        name = name.strip(ch)
    return name


def _schema_columns(schema: dict) -> dict[str, list[str]]:
    """Table name -> exact column names, parsed from the cached schema."""
    result: dict[str, list[str]] = {}
    for table, info in schema.items():
        if not isinstance(info, dict):
            continue
        parsed = [_parse_column_name(c) for c in info.get("columns", []) if isinstance(c, str)]
        parsed = [p for p in parsed if p]
        if parsed:
            result[table] = parsed
    return result


def _contains_aggregate(node: exp.Expression) -> bool:
    return any(node.find(t) for t in _AGGREGATE_NODES)


def _fix_identifier_case(tree, schema: dict, dialect: str, fixes: list[str]) -> None:
    """Quote mixed-case column references for PostgreSQL.

    PostgreSQL folds unquoted identifiers to lowercase, so a mixed-case column
    like ``"Date"`` written unquoted (``Date``) dies with `column "date" does
    not exist`. Every column reference that matches a schema column
    case-insensitively is rewritten to the exact stored name and quoted.
    Ambiguous matches (same name with differing case in several tables) are
    left untouched, as are columns whose stored name is already lowercase.
    """
    if dialect != "postgres":
        return
    schema_columns = _schema_columns(schema)
    if not schema_columns:
        return
    all_columns = [c for cols in schema_columns.values() for c in cols]
    for col in tree.find_all(exp.Column):
        id_node = col.this
        written = id_node.name
        if not written:
            continue
        table = (col.table or "").strip('"`[]')
        matches = [
            c for c in schema_columns.get(table, []) if c.lower() == written.lower()
        ]
        if not matches:
            if not table:
                global_matches = [c for c in all_columns if c.lower() == written.lower()]
                if len(global_matches) == 1:
                    matches = global_matches
            if not matches:
                continue
        exact = matches[0]
        if exact == exact.lower():
            continue
        if exact == written and id_node.quoted:
            continue
        id_node.set("this", exact)
        id_node.set("quoted", True)
        fixes.append(f"Quoted mixed-case column `{written}` as `\"{exact}\"`.")


def _fix_group_by(tree, dialect: str, fixes: list[str]) -> None:
    """Add non-aggregate projections to GROUP BY when a query mixes aggregates
    with bare columns (the `column "t.x" must appear in the GROUP BY clause`
    failure). Constants and aggregate-derived expressions are skipped; columns
    already grouped (by expression or by alias) are not duplicated."""
    for select in tree.find_all(exp.Select):
        projections = select.expressions
        if not projections:
            continue
        if not any(_is_aggregate(p) for p in projections):
            continue
        group = select.args.get("group")
        existing = list(group.expressions) if group is not None else []
        group_sql = {g.sql(dialect=dialect) for g in existing}
        added = []
        for proj in projections:
            if _is_aggregate(proj):
                continue
            node = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(node, (exp.Literal, exp.Null, exp.Boolean, exp.Star)):
                continue
            if _contains_aggregate(node):
                continue
            alias = proj.alias if isinstance(proj, exp.Alias) else None
            if alias and alias in group_sql:
                continue
            key = node.sql(dialect=dialect)
            if key in group_sql:
                continue
            added.append(node.copy())
            group_sql.add(key)
        if added:
            select.set("group", exp.Group(expressions=existing + added))
            fixes.append(
                "Added missing non-aggregate column(s) to GROUP BY: "
                + ", ".join(a.sql(dialect=dialect) for a in added)
                + "."
            )


def validate_and_fix(
    sql: str,
    dialect: str = "sqlite",
    schema: dict | None = None,
    allowed_tables: list[str] | None = None,
    default_limit: int | None = DEFAULT_LIMIT,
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

    # Deterministic auto-fixes for the two most common PG failures observed in
    # production: unquoted mixed-case columns and missing GROUP BY columns.
    _fix_identifier_case(tree, schema, dialect, fixes)
    _fix_group_by(tree, dialect, fixes)

    outer = _outermost_select(tree)
    is_bounded = _has_limit(outer) or _is_count_only(outer) or isinstance(tree, exp.Show)
    if not is_bounded and default_limit is not None:
        outer.set("limit", exp.Limit(expression=exp.Literal.number(default_limit)))
        fixes.append(f"Added LIMIT {default_limit} (none was present).")

    return SQLValidationResult(
        original_sql=sql,
        executed_sql=tree.sql(dialect=dialect),
        fixes_applied=fixes,
    )
