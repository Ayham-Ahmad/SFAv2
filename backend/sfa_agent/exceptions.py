class AgentError(Exception):
    """Raised only when every model in a tier has failed. Callers decide the default."""


class LocalLLMError(AgentError):
    """Raised when the user-selected local LLM fails — no fallback attempted."""


class SQLRejectedError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)
