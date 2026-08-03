from dataclasses import dataclass, field

# Tools that bring data into the conversation. When one of these fails, the
# answer may be missing real numbers and is reported as "degraded" so the UI
# can warn the user. run_sql is the only data-access tool: MongoDB tents are
# auto-dispatched through it, so a failed Mongo query surfaces as a run_sql
# error. Chart/calculation/advisory failures never set the flag.
DATA_RETRIEVAL_TOOLS = frozenset({"run_sql"})


@dataclass
class LoopState:
    iteration: int = 0
    messages: list[dict] = field(default_factory=list)
    prior_tool_results: list[dict] = field(default_factory=list)
    successful_retrieval: bool = False
    stop_requested: bool = False
    sql_errored: bool = False
    final_answer: str | None = None
    soft_point_passed: bool = False
    retrieval_after_soft_point: bool = False
    llm_error_count: int = 0
    verification_feedback_count: int = 0
    tool_errors: dict[str, int] = field(default_factory=dict)

    @property
    def any_successful_retrieval(self) -> bool:
        return self.successful_retrieval

    @property
    def made_progress_since_soft_point(self) -> bool:
        return self.retrieval_after_soft_point

    @property
    def degraded(self) -> bool:
        """True when a data-retrieval tool failed, so the answer may be partial."""
        return any(
            tool in DATA_RETRIEVAL_TOOLS and count > 0
            for tool, count in self.tool_errors.items()
        )
