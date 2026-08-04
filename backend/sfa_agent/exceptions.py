class AgentError(Exception):
    """Raised only when every model in a tier has failed. Callers decide the default."""


class LocalLLMError(AgentError):
    """Raised when the user-selected local LLM fails — no fallback attempted."""

    def __init__(self, message: str, code: str = "LOCAL_LLM_FAILED"):
        self.code = code
        super().__init__(message)


class AgentCorrectableError(Exception):
    """LLM API error that the agent can fix (bad JSON, schema validation, etc.).
    Injected into the message history so the agent can self-correct."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class HardLLMError(Exception):
    """Base for non-recoverable LLM errors. Shown to the user as a friendly
    error message."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class HardAccountError(HardLLMError):
    """Account/provider-level fatal: auth, billing, quota, unknown model id.
    Every model on this account fails identically, so aborting the tier chain
    here is correct (Error #11)."""


class HardModelError(HardLLMError):
    """Model/request-specific fatal: a template/parser crash or schema shape
    that one model family cannot serve. The NEXT model in the tier chain may
    well succeed — must advance the chain instead of aborting it (Error #11)."""


class BudgetExhaustedError(AgentError):
    """Raised when the provider reports daily token-budget exhaustion (Groq's
    "tokens per day" 429). Per-account, so the tier chain is aborted and the
    user gets a friendly, actionable message instead of a generic failure."""


class SQLRejectedError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)
