"""Groq provider — self-contained implementation of the Provider protocol.

Carries the Groq-specific bits that previously lived in llm_client/client.py:
the reasoning-effort model sets and the exact param shapes (json_schema
response format, ``max_completion_tokens`` + ``reasoning_effort`` for reasoning
models, ``max_tokens`` otherwise). Backwards-compatible with the pre-provider
behavior byte-for-byte.
"""
from groq import AsyncGroq
from langchain_groq import ChatGroq

from api.config import settings

from .base import GROQ_PROVIDER, ModelSpec

REASONING_MODELS = {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}

QWN_MODELS = {"qwen/qwen3.6-27b"}


def is_reasoning_model(model_id: str) -> bool:
    return model_id in REASONING_MODELS


def is_qwen_fallback(model_id: str) -> bool:
    return model_id in QWN_MODELS


def resolve_reasoning_effort(model_id: str, effort: str) -> str:
    if is_qwen_fallback(model_id):
        return "default"
    return effort


class GroqProvider:
    name = GROQ_PROVIDER

    def resolve_key(self, spec: ModelSpec) -> str:
        return spec.api_key or settings.GROQ_API_KEY

    def resolve_base_url(self, spec: ModelSpec) -> str:
        return ""

    def sdk_client(self, spec: ModelSpec, *, timeout: float) -> AsyncGroq:
        return AsyncGroq(api_key=self.resolve_key(spec), timeout=timeout)

    def langchain_model(
        self,
        spec: ModelSpec,
        *,
        model_id: str,
        reasoning_effort: str,
        max_tokens: int,
    ) -> ChatGroq:
        kwargs: dict = {
            "api_key": self.resolve_key(spec),
            "model": model_id,
            "temperature": 0.3,
            "timeout": 60.0,
        }
        if is_reasoning_model(model_id):
            kwargs["reasoning_effort"] = reasoning_effort
            kwargs["model_kwargs"] = {"include_reasoning": True, "max_completion_tokens": max_tokens}
        else:
            kwargs["max_tokens"] = max_tokens
        return ChatGroq(**kwargs)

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
        params: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": json_schema,
            },
        }
        if is_reasoning_model(model_id):
            params["max_completion_tokens"] = max_tokens
            params["reasoning_effort"] = resolve_reasoning_effort(model_id, reasoning_effort)
        else:
            params["max_tokens"] = max_tokens
        return params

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
        params: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
        }
        if is_reasoning_model(model_id):
            params["max_completion_tokens"] = max_tokens
            params["reasoning_effort"] = resolve_reasoning_effort(model_id, reasoning_effort)
            if include_reasoning:
                params["include_reasoning"] = True
        else:
            params["max_tokens"] = max_tokens
        if tools is not None:
            params["tools"] = tools
        if tool_choice is not None:
            params["tool_choice"] = tool_choice
        return params


groq_provider = GroqProvider()
