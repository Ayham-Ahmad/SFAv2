"""Shared plumbing for the multi-provider LLM routing (Phase 1).

Holds the provider names, the ``ModelSpec`` describing how one model_configs
row routes, and the provider registry. Each provider (``groq.py``,
``deepseek.py``) is a fully self-contained implementation of the ``Provider``
protocol — nothing beyond this file is shared between them.
"""
from dataclasses import dataclass
from typing import Any, Protocol

GROQ_PROVIDER = "groq"
DEEPSEEK_PROVIDER = "deepseek"
LOCAL_PROVIDER = "local"

# Providers that never bill the company (free tier). Their token counts are
# still tracked; only the computed cost is forced to $0.
FREE_PROVIDERS = frozenset({GROQ_PROVIDER, LOCAL_PROVIDER})


def is_free_provider(provider: str) -> bool:
    return provider in FREE_PROVIDERS


@dataclass(frozen=True)
class ModelSpec:
    """How one model_configs row is routed to a provider.

    ``api_key`` / ``base_url`` are optional overrides; when empty the provider
    resolves its own credentials (env/config). ``thinking`` is the effective
    per-request thinking flag: the AND of the super admin's per-model
    ``thinking_enabled`` toggle and the user's per-session checkbox, computed
    in ``chat.py``.
    ``user_id`` is the tenant identifier sent to providers that support it
    (DeepSeek ``extra_body.user_id``). ``timeout`` is an optional per-model
    request timeout in seconds; None means the caller's default.
    """
    model_id: str
    provider: str = GROQ_PROVIDER
    api_key: str = ""
    base_url: str = ""
    thinking: bool = False
    user_id: str = ""
    timeout: float | None = None


class Provider(Protocol):
    name: str

    def resolve_key(self, spec: ModelSpec) -> str:
        """API key for the spec; overrides fall back to the provider's own."""
        ...

    def resolve_base_url(self, spec: ModelSpec) -> str:
        """Base URL for the spec; empty means the provider SDK default."""
        ...

    def sdk_client(self, spec: ModelSpec, *, timeout: float) -> Any:
        """Async OpenAI-compatible SDK client (cached by the caller)."""
        ...

    def langchain_model(
        self,
        spec: ModelSpec,
        *,
        model_id: str,
        reasoning_effort: str,
        max_tokens: int,
    ) -> Any:
        """LangChain chat model for agent-loop (tool) calls."""
        ...

    def build_structured_params(
        self,
        spec: ModelSpec,
        *,
        model_id: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        reasoning_effort: str,
        json_schema: dict,
    ) -> dict:
        """Full ``chat.completions.create`` kwargs for a structured (JSON) call."""
        ...

    def build_tool_params(
        self,
        spec: ModelSpec,
        *,
        model_id: str,
        messages: list[dict],
        tools,
        tool_choice,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str,
        include_reasoning: bool,
    ) -> dict:
        """Full ``chat.completions.create`` kwargs for a tool-loop call."""
        ...


_registry: dict[str, Provider] = {}


def register_provider(provider: Provider) -> None:
    _registry[provider.name] = provider


def get_provider(name: str) -> Provider:
    if name not in _registry:
        raise ValueError(f"Unknown LLM provider: {name}")
    return _registry[name]
