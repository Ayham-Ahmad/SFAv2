class AgentError(Exception):
    """Raised only when every model in a tier has failed. Callers decide the default."""


class LocalLLMError(AgentError):
    """Raised when the user-selected local LLM fails — no fallback attempted."""


class AgentCorrectableError(Exception):
    """LLM API error that the agent can fix (bad JSON, schema validation, etc.).
    Injected into the message history so the agent can self-correct."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class HardLLMError(Exception):
    """Non-recoverable LLM error (auth, model not found, network down).
    Shown to the user as a friendly error message."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class SQLRejectedError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)
