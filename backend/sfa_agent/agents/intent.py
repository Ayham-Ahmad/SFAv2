from ..llm_client import LLMClient
from ..contracts import Intent, Complexity, IntentResult
from .base import run_structured

GUARD_PROMPT = (
    "You are an intent classifier for SFA, an AI business analyst. SFA works "
    "with the user's own connected business databases ('tents'): it reads the "
    "schema, runs SQL, calculates metrics, and answers any question that can be "
    "answered from that data.\n"
    "Classify the user's request as one of:\n"
    "- FINANCIAL: the request asks about the user's own data in any way — "
    "analyzing, retrieving, counting, summarizing, comparing, or exploring it. "
    "This covers numbers and figures in those databases regardless of subject "
    "area, plus 'what data do we have', 'how many records', 'show the latest "
    "row per database', and similar data-exploration requests.\n"
    "- GREETING: a greeting, thank-you, or non-question.\n"
    "- IRRELEVANT: anything that cannot be answered from the user's own "
    "connected data, such as general knowledge, current events, coding help, "
    "or personal questions.\n\n"
    "If FINANCIAL, determine the complexity:\n"
    "- LOOKUP: answerable with a single SELECT query and no computation. "
    "Never use LOOKUP if the user asks for a chart, graph, or visualization, "
    "or if the request spans multiple databases or tables.\n"
    "- COMPUTATION: needs math (e.g. growth rate, margin, ratio) after retrieval.\n"
    "- ANALYSIS: needs multiple tools, multiple databases/tables, charts, "
    "graphs, visualizations, or advisory context. If the user asks to 'show', "
    "'display', or 'create' a chart/graph/plot/visualization, or to enumerate "
    "data across several databases/tables, use ANALYSIS.\n\n"
    "For GREETING or IRRELEVANT, set complexity to NONE and provide a "
    "polite canned_response."
)


async def run_intent(client: LLMClient, query: str) -> IntentResult:
    result = await run_structured(
        client,
        system_prompt=GUARD_PROMPT,
        user_content=query,
        output_model=IntentResult,
    )
    if result is not None:
        return result
    return IntentResult(
        intent=Intent.IRRELEVANT,
        complexity=Complexity.NONE,
        confidence=0.0,
        canned_response="I can't help with that. I'm here to answer questions about your own connected business data — try asking about your revenue, costs, or any of the numbers in your databases.",
    )
