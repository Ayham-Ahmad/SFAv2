from ..contracts import Complexity

CEILINGS = {
    Complexity.LOOKUP: 4,
    Complexity.COMPUTATION: 6,
    Complexity.ANALYSIS: 9,
}

SOFT_BUDGET_FRACTION = 0.7
MAX_EXTENSION = 2


def get_budget(complexity: Complexity) -> tuple[int, int]:
    ceiling = CEILINGS[complexity]
    soft_point = int(ceiling * SOFT_BUDGET_FRACTION)
    return soft_point, ceiling


def should_continue(
    state,
    complexity: Complexity,
) -> bool:
    soft_point, ceiling = get_budget(complexity)

    if state.iteration >= ceiling:
        return False

    if state.iteration >= soft_point:
        state.soft_point_passed = True
        if not state.any_successful_retrieval:
            return False
        if state.made_progress_since_soft_point:
            return state.iteration < ceiling + MAX_EXTENSION

    return True
