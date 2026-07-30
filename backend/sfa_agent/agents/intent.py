from ..llm_client import LLMClient
from ..contracts import Intent, Complexity, IntentResult
from .base import run_structured

GUARD_PROMPT = (
    "You are an intent classifier for a financial analysis agent. "
    "Classify the user's request as one of:\n"
    "- FINANCIAL: any question about revenue, costs, profit, margins, growth, "
    "trends, comparisons, financial statements, or business performance.\n"
    "- GREETING: a greeting, thank-you, or non-question.\n"
    "- IRRELEVANT: anything not about business or financial data.\n\n"
    "If FINANCIAL, determine the complexity:\n"
    "- LOOKUP: answerable with a single SELECT query and no computation. "
    "Never use LOOKUP if the user asks for a chart, graph, or visualization.\n"
    "- COMPUTATION: needs math (e.g. growth rate, margin, ratio) after retrieval.\n"
    "- ANALYSIS: needs multiple tools, charts, graphs, visualizations, "
    "or advisory context. If the user asks to 'show', 'display', or "
    "'create' a chart/graph/plot/visualization, use ANALYSIS.\n\n"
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
        canned_response="I can only help with financial questions. Please ask about revenue, costs, profits, or business performance.",
    )
