"""Specialist agent profiles for SFAv2.

One orchestrator (the pipeline) routes every query to a specialist agent. A
specialist is a profile layered over the same reasoning loop: a tool set, an
iteration budget, a reasoning effort, and a prompt addendum that steers how the
agent approaches the question.

The specialists are:
- FUNDAMENTAL: the company's own financial statements (default).
- MARKET: live market data — prices, tickers, exchange rates.
- RISK: volatility, debt, liquidity, downside.
- NEWS: context beyond the numbers (macro, compliance, strategy).
- REPORTING: clean summaries and dashboards.

Keep profiles boring and explicit: each field is a plain value, never derived.
"""

from dataclasses import dataclass

from .contracts.intent import Complexity, Specialist

# Tools that may run in addition to the complexity base set, per specialist.
# Keys: Specialist -> Complexity -> set of tool names. The complexity base
# tools always apply (see tools.registry.ALLOWED_BY_COMPLEXITY).
SPECIALIST_TOOL_EXTRAS: dict[Specialist, dict[Complexity, set[str]]] = {
    Specialist.FUNDAMENTAL: {
        Complexity.COMPUTATION: {"financial_ratios"},
        Complexity.ANALYSIS: {"financial_ratios"},
    },
    Specialist.MARKET: {
        Complexity.COMPUTATION: {
            "fetch_market_data", "fetch_company_financials", "fetch_exchange_rates",
        },
        Complexity.ANALYSIS: {
            "fetch_market_data", "fetch_company_financials", "fetch_exchange_rates",
        },
    },
    Specialist.RISK: {
        Complexity.COMPUTATION: {"financial_ratios"},
        Complexity.ANALYSIS: {"financial_ratios", "fetch_market_data"},
    },
    Specialist.NEWS: {},
    Specialist.REPORTING: {},
}


@dataclass(frozen=True)
class SpecialistProfile:
    name: Specialist
    label: str
    description: str
    # Extra iteration ceiling on top of the complexity ceiling. Market/risk
    # agents fetch live data and may need a couple more steps.
    budget_boost: int
    # Overrides REASONING_EFFORT_MAP when set; otherwise the complexity map
    # decides.
    reasoning_effort: str = ""
    # Encouraged default chart type; "" means leave it to the agent.
    chart_preference: str = ""
    # Appended to the loop system prompt verbatim.
    prompt_addendum: str = ""


PROFILES: dict[Specialist, SpecialistProfile] = {
    Specialist.FUNDAMENTAL: SpecialistProfile(
        name=Specialist.FUNDAMENTAL,
        label="Fundamental Analyst",
        description="Deep-dives the company's own financial statements — revenue, costs, margins, and growth — from its connected databases.",
        budget_boost=0,
        reasoning_effort="",
        chart_preference="",
        prompt_addendum=(
            "You are the Fundamental Analyst. Work primarily from the company's own "
            "financial data. Use financial_ratios to compute standard margin, "
            "efficiency, and leverage ratios instead of hand-writing them in "
            "calculate when the needed columns are present. Keep the final answer "
            "grounded in the retrieved figures."
        ),
    ),
    Specialist.MARKET: SpecialistProfile(
        name=Specialist.MARKET,
        label="Market Analyst",
        description="Answers market and stock questions — prices, tickers, exchange rates — using live market data plus the company's own databases.",
        budget_boost=2,
        reasoning_effort="medium",
        chart_preference="line",
        prompt_addendum=(
            "You are the Market Analyst. For market questions use fetch_market_data, "
            "fetch_company_financials, and fetch_exchange_rates first — they return "
            "live data without a database. Only fall back to run_sql when the "
            "question is about the company's own records. If live data is "
            "unavailable, say so and base the answer on what you could retrieve. "
            "When you cite a price or rate, name its date."
        ),
    ),
    Specialist.RISK: SpecialistProfile(
        name=Specialist.RISK,
        label="Risk Manager",
        description="Assesses risk — volatility, drawdowns, debt, liquidity, concentration — and always states limitations.",
        budget_boost=1,
        reasoning_effort="high",
        chart_preference="",
        prompt_addendum=(
            "You are the Risk Manager. Quantify risk with numbers where possible: "
            "volatility, drawdowns, leverage, liquidity, and concentration. Be "
            "conservative: state the assumptions behind every metric and call out "
            "data limitations. Use financial_ratios for debt/liquidity ratios and "
            "fetch_market_data for volatility when a ticker is known. Never present "
            "a risk number without its source and period."
        ),
    ),
    Specialist.NEWS: SpecialistProfile(
        name=Specialist.NEWS,
        label="News & Context Analyst",
        description="Answers that need context beyond the numbers — macro outlook, compliance, strategy, or explanations.",
        budget_boost=0,
        reasoning_effort="medium",
        chart_preference="",
        prompt_addendum=(
            "You are the News & Context Analyst. Use search_knowledge to ground "
            "contextual claims (macro, compliance, strategy). Keep every numeric "
            "claim backed by a retrieved data tool, and clearly separate what is "
            "context from what is data."
        ),
    ),
    Specialist.REPORTING: SpecialistProfile(
        name=Specialist.REPORTING,
        label="Reporting Agent",
        description="Builds clean summaries, dashboards, and reports from the data; presentation and completeness matter.",
        budget_boost=0,
        reasoning_effort="medium",
        chart_preference="bar",
        prompt_addendum=(
            "You are the Reporting Agent. Produce a clean, well-structured report "
            "with a short headline, the key numbers, and a chart when one helps "
            "communicate the trend. Prefer make_chart over long prose tables. Keep "
            "the report complete but tight."
        ),
    ),
}

# Safe default when no specialist is chosen (backwards compatible).
DEFAULT_SPECIALIST = Specialist.FUNDAMENTAL


def get_profile(specialist: Specialist | None) -> SpecialistProfile:
    """Resolve a specialist to its profile, defaulting to FUNDAMENTAL."""
    if specialist is None:
        specialist = DEFAULT_SPECIALIST
    return PROFILES.get(specialist, PROFILES[DEFAULT_SPECIALIST])


def specialist_tool_names(
    specialist: Specialist | None,
    complexity: Complexity,
) -> set[str]:
    """Extra tool names a specialist may use at a given complexity.

    The returned set is the *addition* to the complexity base set — callers
    must union it with ALLOWED_BY_COMPLEXITY[complexity]. A ``None`` specialist
    (no profile resolved yet) contributes nothing, so existing base-only
    callers keep their exact tool set.
    """
    if specialist is None:
        return set()
    return set(SPECIALIST_TOOL_EXTRAS.get(specialist, {}).get(complexity, set()))


def specialist_ceiling(
    specialist: Specialist | None,
    complexity: Complexity,
    base_ceiling: int,
) -> int:
    """Iteration ceiling for a specialist: complexity ceiling + budget boost."""
    profile = get_profile(specialist)
    return base_ceiling + profile.budget_boost
