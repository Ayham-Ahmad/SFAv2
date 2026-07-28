import time
from sqlalchemy.orm import Session
from typing import Callable, Optional, Any, Coroutine, List

from . import tents_agent, tables_agent, guard_agent, intent_agent, verifier_agent, planner_agent
from ..tools.tools_manager import ToolsManager
from ..services.prompts import CreatePrompt, UpdatePrompt, StopPrompt
from ..services.fallback import FallBackService
from ..core.llm_client import call_agent
from ..utils.clean import extract_react_components, clean_tables_schema, get_chosen_tables_schema
from ..utils.responses import get_fallback_response
from ..utils.logger import logging
from api.database.events import TentCRUD
from api.database.events.sessions_events import SessionCRUD
from api.database.events.model_events import ModelConfigCRUD
from api.constants import AIModel
from api.database.schemas import get_usage_metrics_dict
from api.config import settings

logger = logging.getLogger("sfa.agent")


class SFA:

    def __init__(self, user_query: str, db: Session, company_id: int, user_id: int = None, session_id: int = None, local_llm_config: dict = None, model: str = None, fallback_models: List[str] = None, step_callback: Optional[Callable[..., Coroutine]] = None):
        self.user_query = user_query
        self.db = db
        self.company_id = company_id
        self.user_id = user_id
        self.session_id = session_id
        self.local_llm_config = local_llm_config
        self.model = model or AIModel.LLAMA_33_70B
        self.fallback_models = fallback_models or []
        self.step_callback = step_callback
        self.max_iterations = settings.MAX_ITERATIONS
        self.usage_metrics = get_usage_metrics_dict()
        self.last_retrieval_results = None
        self.all_generated_graphs = []

    async def _emit(self, event_type: str, data: dict = None):
        if self.step_callback:
            await self.step_callback(event_type, data or {})

    def _stop_requested(self) -> bool:
        if not self.session_id:
            return False
        return SessionCRUD.check_and_clear_stop_signal(self.db, self.session_id)

    async def main(self, request=None):

        query_preview = self.user_query[:80] + ("..." if len(self.user_query) > 80 else "")
        logger.info("Query: %s | model=%s | company=%s", query_preview, self.model, self.company_id)


        # 1. GUARD AGENT
        await self._emit("step", {"name": "guard", "description": "Checking query safety..."})
        t0 = time.time()
        guard_model = ModelConfigCRUD.get_guard_model(self.db)
        guard_model_id = guard_model.model_id if guard_model else AIModel.LLAMA_GUARD_86M.value
        guard_threshold = guard_model.guard_score_threshold if guard_model else 0.5
        is_safe, self.usage_metrics = await guard_agent.is_query_safe(self.user_query, self.usage_metrics, model=guard_model_id, threshold=guard_threshold, fallback_models=self.fallback_models)
        logger.info("Guard: safe=%s | model=%s | threshold=%.2f | %.2fs", is_safe, guard_model_id, guard_threshold, time.time() - t0)
        if not is_safe:
            return "Sorry, I can't proceed with this request", self.usage_metrics, []




        # 2. INTENT AGENT
        await self._emit("step", {"name": "intent", "description": "Classifying intent..."})
        t0 = time.time()
        intent_model = ModelConfigCRUD.get_intent_model(self.db)
        intent_model_id = intent_model.model_id if intent_model else AIModel.LLAMA_31_8B.value
        intent_response, self.usage_metrics = await intent_agent.classify_intent(self.user_query, self.usage_metrics, model=intent_model_id, fallback_models=self.fallback_models)
        intent     = intent_response.get("intent", "FINANCIAL")
        complexity = intent_response.get("complexity", "ANALYSIS") or "ANALYSIS"
        confidence = intent_response.get("confidence", 0.0)

        if intent in ("GREETING", "IRRELEVANT"):
            return intent_response.get("response", ""), self.usage_metrics, []

        if complexity == "LOOKUP":
            self.max_iterations = min(self.max_iterations, 4)
        elif complexity == "COMPUTATION":
            self.max_iterations = min(self.max_iterations, 4)
        else:
            self.max_iterations = min(self.max_iterations, 7)

        logger.info("Intent: %s | complexity=%s | confidence=%.2f | budget=%d iters | model=%s | %.2fs",
                     intent, complexity, confidence, self.max_iterations, intent_model_id, time.time() - t0)




        # 3. TENT AGENT
        await self._emit("step", {"name": "tents", "description": "Selecting databases..."})
        t0 = time.time()
        tents_ids, self.usage_metrics = await tents_agent.get_relevant_tents(self.user_query, self.db, self.company_id, self.usage_metrics, model=self.model, fallback_models=self.fallback_models)
        logger.info("Tents: %s | %.2fs", tents_ids, time.time() - t0)
        if not tents_ids:
            return "Sorry, can you clarify your request, like add the kind of data that you need?", self.usage_metrics, []




        # 4. TABLES AGENT
        await self._emit("step", {"name": "tables", "description": "Selecting tables..."})
        t0 = time.time()
        tents_schema = TentCRUD.get_tables_schema(self.db, self.company_id, tents_ids)
        clean_schema_for_agent = clean_tables_schema(tents_schema)
        tables, self.usage_metrics = await tables_agent.get_relevant_tables(self.db, self.user_query, tents_ids, clean_schema_for_agent, self.usage_metrics, model=self.model, fallback_models=self.fallback_models)
        tables_schema = get_chosen_tables_schema(tables, tents_schema)
        logger.info("Tables: %s | %.2fs", tables_schema, time.time() - t0)




        # 4.5 PLANNER AGENT (Phase 5) FOR ANALYSIS only
        execution_plan = ""
        if complexity == "ANALYSIS":
            await self._emit("step", {"name": "planner", "description": "Generating execution plan..."})
            t0 = time.time()
            execution_plan, self.usage_metrics = await planner_agent.generate_plan(self.user_query, tables_schema, self.usage_metrics, model=self.model, fallback_models=self.fallback_models)
            logger.info("Planner: valid=%s | %.2fs", bool(execution_plan.strip()), time.time() - t0)




        # 5. PREPARE PROMPT
        base_prompt = CreatePrompt.init_prompt(
            user_query=self.user_query,
            tents_schema=tables_schema,
            complexity=complexity,
            execution_plan=execution_plan,
            iteration=self.max_iterations
        )
        current_prompt = base_prompt
        scratchpad = ""
        iterations = 0
        logger.info("Prompt ready | length=%d chars", len(base_prompt))




        # 6. AGENT LOOP
        logger.info("Entering reasoning loop | max_iterations=%d", self.max_iterations)
        while iterations < self.max_iterations:

            if self._stop_requested():
                logger.warning("Stop signal received at iteration %d — forcing Final Answer", iterations)
                current_prompt += StopPrompt.prompt()

            llm_raw_output, self.usage_metrics = await call_agent(
                prompt=current_prompt,
                model=self.model,
                usage_metrics=self.usage_metrics,
                user_query=self.user_query,
                scratchpad=scratchpad,
                local_llm_config=self.local_llm_config,
                fallback_models=self.fallback_models,
            )

            output_preview = (llm_raw_output or "")[:200]
            logger.info("Iteration %d | output preview: %s", iterations, output_preview)

            components = extract_react_components(llm_raw_output)

            thought = components.get("thought", "")
            if thought:
                await self._emit("thought", {"thought": thought})

            is_final_answer = components["action"] == "Final Answer" or "Final Answer:" in llm_raw_output
            is_malformed = not components["action"] and not components.get("action_input") and not is_final_answer and not thought
            action_is_none = components["action"] in ("None", None) and not is_final_answer

            if is_malformed:
                logger.warning("Iteration %d | malformed output — appending format reminder", iterations)
                current_prompt += (
                    "\n\nSYSTEM: Your previous output was not in the required format. "
                    "You must respond with: Thought: ... Action: ... Action Input: ```json ...```"
                )
                iterations += 1
                continue

            if action_is_none:
                if scratchpad.strip():
                    logger.warning("Iteration %d | Action=None with data — forcing Final Answer nudge", iterations)
                    current_prompt += (
                        "\n\nSYSTEM: You output 'Action: None' which is invalid. "
                        "You ALREADY have data in your scratchpad. "
                        "Output your Final Answer NOW using the gathered data. "
                        "Format: 'Final Answer: <your answer>'"
                    )
                else:
                    logger.warning("Iteration %d | Action=None with no data — injecting format reminder", iterations)
                    current_prompt += (
                        "\n\nSYSTEM: You output 'Action: None' which is not a valid tool name. "
                        "Valid tools are: retrieval, math, graph, advisory. "
                        "If you have enough data, output: 'Final Answer: <your answer>'. "
                        "Otherwise, call a valid tool."
                    )
                iterations += 1
                continue

            if is_final_answer:
                if iterations == 0 and not scratchpad:
                    logger.warning("Iteration 0 | Final Answer rejected — no tool calls. Forcing retrieval.")
                    current_prompt += (
                        "\n\nSYSTEM: You MUST call the retrieval tool before outputting a Final Answer. "
                        "Schema presence does not confirm or deny data existence — only a SQL query can do that. "
                        "Call the retrieval tool now with a query against the available tables."
                    )
                    iterations += 1
                    continue

                logger.info("Final Answer found at iteration %d — running verifier", iterations)
                final_answer = components.get("action_input", "Analysis complete.")
                await self._emit("step", {"name": "verifier", "description": "Verifying answer..."})

                verified_answer, self.usage_metrics = await verifier_agent.verify_answer(
                    final_answer=final_answer,
                    scratchpad=scratchpad,
                    usage_metrics=self.usage_metrics,
                    model=self.model,
                    fallback_models=self.fallback_models,
                    user_query=self.user_query,
                    tents_schema=tables_schema,
                )
                components["action_input"] = verified_answer
                return components, self.usage_metrics, self.all_generated_graphs

            logger.debug("Iteration %d | action=%s | not a final answer, executing tools", iterations, components.get("action"))

            action_input = components.get("action_input")

            if isinstance(action_input, dict) and "error" in action_input:
                observation = f"Observation: ERROR - {action_input['error']}. Please output valid JSON."
                logger.warning("Tool input error: %s", action_input["error"])
            else:
                tool_name = (action_input or {}).get("action", "") if isinstance(action_input, dict) else ""
                tool_emits = {"retrieval": "Executing database query...", "math": "Running calculation...", "graph": "Generating chart...", "advisory": "Looking up knowledge base..."}
                if tool_name in tool_emits:
                    await self._emit("step", {"name": tool_name, "description": tool_emits[tool_name]})

                t0 = time.time()
                observation, self.usage_metrics, self.last_retrieval_results, step_graphs = await ToolsManager.main_agent_output_manager(
                    self.db, self.company_id, action_input, request, self.usage_metrics, complexity, self.last_retrieval_results, self.user_id
                )
                if step_graphs:
                    self.all_generated_graphs.extend(step_graphs)
                logger.info("Tool %s executed | %.2fs", tool_name, time.time() - t0)

            current_prompt, scratchpad = UpdatePrompt.update_prompt(base_prompt, scratchpad, llm_raw_output, observation)

            iterations += 1

            if iterations == self.max_iterations - 1:
                logger.info("Last iteration — injecting final answer nudge")
                current_prompt += (
                    "\n\nSYSTEM: Final iteration — output your Final Answer NOW "
                    "using the data gathered so far."
                )

        logger.warning("Max iterations reached (%d) — generating fallback summary", self.max_iterations)

        fallback_answer, self.usage_metrics = await FallBackService.generate_fallback_summary(
            user_query=self.user_query,
            scratchpad=scratchpad,
            usage_metrics=self.usage_metrics,
            fallback_models=self.fallback_models,
        )

        return get_fallback_response(fallback_answer), self.usage_metrics, self.all_generated_graphs
