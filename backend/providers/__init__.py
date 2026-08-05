"""Multi-provider LLM routing (Phase 1): package exports and registry.

Importing this package registers both providers so ``get_provider()`` works.
"""
from .base import (
    DEEPSEEK_PROVIDER,
    FREE_PROVIDERS,
    GROQ_PROVIDER,
    LOCAL_PROVIDER,
    ModelSpec,
    get_provider,
    is_free_provider,
    register_provider,
)
from .groq import (
    QWN_MODELS,
    REASONING_MODELS,
    GroqProvider,
    groq_provider,
    is_qwen_fallback,
    is_reasoning_model,
    resolve_reasoning_effort,
)
from .deepseek import DeepSeekProvider, deepseek_provider

register_provider(groq_provider)
register_provider(deepseek_provider)

__all__ = [
    "DEEPSEEK_PROVIDER",
    "FREE_PROVIDERS",
    "GROQ_PROVIDER",
    "LOCAL_PROVIDER",
    "ModelSpec",
    "DeepSeekProvider",
    "GroqProvider",
    "QWN_MODELS",
    "REASONING_MODELS",
    "deepseek_provider",
    "get_provider",
    "groq_provider",
    "is_free_provider",
    "is_qwen_fallback",
    "is_reasoning_model",
    "register_provider",
    "resolve_reasoning_effort",
]
