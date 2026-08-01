from dataclasses import dataclass, field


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

    @property
    def any_successful_retrieval(self) -> bool:
        return self.successful_retrieval

    @property
    def made_progress_since_soft_point(self) -> bool:
        return self.retrieval_after_soft_point
