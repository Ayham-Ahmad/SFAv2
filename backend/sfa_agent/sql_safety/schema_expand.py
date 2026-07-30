from sqlglot import exp

def is_select_star(select_node: exp.Select) -> bool:
    for proj in select_node.expressions:
        if isinstance(proj, exp.Star):
            return True
    return False

def resolve_table(select_node: exp.Select, schema: dict) -> str | None:
    from_node = select_node.args.get("from_")
    if from_node is None:
        return None
    for table in from_node.find_all(exp.Table):
        name = table.name
        if name in schema:
            return name
    return None

def expand_star(select_node: exp.Select, columns: list[str]) -> None:
    clean = [c.split(":")[0].strip() for c in columns]
    new_exprs = [exp.to_identifier(c, quoted=True) for c in clean]
    select_node.set("expressions", new_exprs)

__all__ = ["is_select_star", "resolve_table", "expand_star"]
