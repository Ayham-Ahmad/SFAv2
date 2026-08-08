"""DeepSeek provider — self-contained implementation of the Provider protocol.

Routes to the OpenAI-compatible DeepSeek API (base_url https://api.deepseek.com).
Structured output uses ``json_object`` (not ``json_schema``), which requires the
literal word "json" to appear in the prompt — a guard sentence naming every
required key is appended to the final user message so the model emits a
*complete* object (json_object does not enforce the schema server-side, so a
missing field must be prevented in the prompt and repaired by corrective
retries). Thinking mode is controlled by the super admin's per-model toggle
(``ModelSpec.thinking``), AND-ed with the per-request user checkbox when the
spec is built in ``chat.py``.

Tool-loop (agent) calls enable thinking through ``ThinkingChatOpenAI``, which
round-trips DeepSeek's ``reasoning_content`` (stock ChatOpenAI drops it on parse
and never re-sends it, so a thinking tool loop would 400 on the second turn).
The per-company ``user_id`` is sent as ``extra_body.user_id``.
"""
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from openai import AsyncOpenAI

from api.config import settings

from .base import DEEPSEEK_PROVIDER, ModelSpec

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_TIMEOUT = 300.0

JSON_GUARD = (
    "\n\nRespond in JSON format. Your entire reply must be a single valid JSON "
    "object that satisfies the expected structure, with no prose around it."
)

_JSON_FIELD_GUARD = (
    "\n\nYour JSON object MUST contain every one of the following keys and no "
    "others: {keys}. Missing, misspelled, or extra keys are rejected."
)

# DeepSeek's API rejects ``max_tokens`` above 8192. Formatter/verifier windows
# are sized for Groq gpt-oss (up to 16K), and a DeepSeek model can become the
# classification tier, so every DeepSeek request is clamped to this ceiling.
DEEPSEEK_MAX_OUTPUT_TOKENS = 8192


def clamp_max_output_tokens(max_tokens: int) -> int:
    return min(int(max_tokens), DEEPSEEK_MAX_OUTPUT_TOKENS)


def resolve_reasoning_effort(model_id: str, effort: str) -> str:
    """Map a SFA effort level (low/medium/high) to a deepseek-v4-* value.

    Confirmed with DeepSeek (2026-08-05, see MDFiles/deepseek_review.md): the
    only valid ``reasoning_effort`` values today are ``high`` and ``max``. For
    compatibility the server maps ``low``/``medium`` -> ``high`` and ``xhigh``
    -> ``max`` on both models (so sending "low" already yields "high"); pro
    will gain a true ``low`` after early Aug 2026. Unknown values default to
    high (the thinking default).
    """
    effort = (effort or "").lower()
    if effort in {"xhigh", "max"}:
        return "max"
    return "high"


class ThinkingChatOpenAI(ChatOpenAI):
    """ChatOpenAI that round-trips DeepSeek ``reasoning_content``.

    Stock ChatOpenAI drops ``reasoning_content`` when converting a response
    (it is not extracted into ``additional_kwargs``) and never re-sends it, so a
    thinking-enabled tool loop would 400 on the second turn — DeepSeek requires
    the previous assistant's ``reasoning_content`` to be echoed back alongside
    its ``tool_calls``. This subclass stashes the reasoning on the message and
    injects it back into the assistant message dict on the next request.

    Both the sync ``_generate`` and async ``_agenerate`` paths funnel through
    ``_create_chat_result``, so the two overrides below cover every call.
    """

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        response_dict = response if isinstance(response, dict) else response.model_dump()
        choices = response_dict.get("choices") or []
        for generation, choice in zip(result.generations, choices):
            reasoning = (choice.get("message") or {}).get("reasoning_content")
            if reasoning is not None and isinstance(generation.message, AIMessage):
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return result

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        converted = payload.get("messages")
        if not isinstance(converted, list):
            # Responses-API payloads are structured differently; DeepSeek uses
            # chat-completions, so reasoning injection only applies to those.
            return payload
        for message, message_dict in zip(self._convert_input(input_).to_messages(), converted):
            if isinstance(message, AIMessage):
                reasoning = message.additional_kwargs.get("reasoning_content")
                if reasoning is not None:
                    message_dict["reasoning_content"] = reasoning
        return payload


class DeepSeekProvider:
    name = DEEPSEEK_PROVIDER

    def resolve_key(self, spec: ModelSpec) -> str:
        return spec.api_key or settings.DEEPSEEK_API_KEY

    def resolve_base_url(self, spec: ModelSpec) -> str:
        return (spec.base_url or settings.DEEPSEEK_BASE_URL or DEFAULT_BASE_URL).rstrip("/")

    def resolve_timeout(self, spec: ModelSpec) -> float:
        # DeepSeek thinking mode is slow — 60s is not enough for deep analysis.
        return spec.timeout or DEFAULT_TIMEOUT

    def _thinking_enabled(self, spec: ModelSpec) -> bool:
        # The super admin's per-model Models-page toggle is the master switch;
        # the per-request user checkbox is already AND-ed in when the spec was
        # built (chat.py _build_model_specs). No env flag involved.
        return bool(spec.thinking)

    def _extra_body(self, spec: ModelSpec, *, thinking: bool) -> dict:
        extra: dict = {"thinking": {"type": "enabled" if thinking else "disabled"}}
        if spec.user_id:
            extra["user_id"] = spec.user_id
        return extra

    def sdk_client(self, spec: ModelSpec, *, timeout: float) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key=self.resolve_key(spec),
            base_url=self.resolve_base_url(spec),
            timeout=timeout,
        )

    def langchain_model(
        self,
        spec: ModelSpec,
        *,
        model_id: str,
        reasoning_effort: str,
        max_tokens: int,
    ) -> ChatOpenAI:
        thinking = self._thinking_enabled(spec)
        kwargs: dict = {
            "api_key": self.resolve_key(spec),
            "model": model_id,
            "base_url": self.resolve_base_url(spec),
            "timeout": spec.timeout or DEFAULT_TIMEOUT,
            "max_tokens": clamp_max_output_tokens(max_tokens),
            "extra_body": self._extra_body(spec, thinking=thinking),
        }
        if thinking:
            # ThinkingChatOpenAI round-trips reasoning_content on tool turns.
            # Thinking mode silently ignores temperature — drop it so the
            # intent is explicit; reasoning_effort goes top-level (high/max).
            kwargs["temperature"] = None
            kwargs["reasoning_effort"] = resolve_reasoning_effort(model_id, reasoning_effort)
        else:
            # 0.3 matches the pre-provider ChatGroq default.
            kwargs["temperature"] = 0.3
        return ThinkingChatOpenAI(**kwargs)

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
        messages = self._ensure_json_guard(messages, json_schema)
        thinking = self._thinking_enabled(spec)
        params: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": clamp_max_output_tokens(max_tokens),
            "response_format": {"type": "json_object"},
            "extra_body": self._extra_body(spec, thinking=thinking),
        }
        if thinking:
            # Thinking mode silently ignores temperature/top_p — drop it so the
            # intent is explicit rather than relying on the API to ignore it.
            params.pop("temperature", None)
            params["reasoning_effort"] = resolve_reasoning_effort(model_id, reasoning_effort)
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
        thinking = self._thinking_enabled(spec) and include_reasoning
        params: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": clamp_max_output_tokens(max_tokens),
            "extra_body": self._extra_body(spec, thinking=thinking),
        }
        if tools is not None:
            params["tools"] = tools
        if tool_choice is not None:
            params["tool_choice"] = tool_choice
        if thinking:
            # Thinking with tool calls is only safe when the caller round-trips
            # ``reasoning_content`` on the next turn (the agent loop does via
            # ThinkingChatOpenAI).
            params.pop("temperature", None)
            params["reasoning_effort"] = resolve_reasoning_effort(model_id, reasoning_effort)
        return params

    @staticmethod
    def _ensure_json_guard(messages: list[dict], json_schema: dict | None = None) -> list[dict]:
        if not messages:
            return messages
        user_msg = messages[-1]
        if not isinstance(user_msg, dict) or user_msg.get("role") != "user":
            return messages
        content = user_msg.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        additions = []
        # json_object mode requires the literal word "json" in the prompt.
        if "json" not in content.lower():
            additions.append(JSON_GUARD)
        # Completeness fix: name the required keys so json_object cannot omit one.
        additions.append(_required_keys_guard(json_schema))
        if not additions:
            return messages
        updated = list(messages)
        updated[-1] = {**user_msg, "content": content + "".join(additions)}
        return updated


def _required_keys_guard(json_schema: dict | None) -> str:
    """List the JSON keys the output object must contain.

    DeepSeek's ``json_object`` mode does NOT enforce the schema server-side —
    the model can return a valid-looking object missing a required field (the
    exact cause of the missing-``confidence`` bug). Naming the required keys in
    the prompt makes the model emit a complete object. When no schema is
    available the plain "satisfies the expected structure" guard still applies.

    Two schema shapes reach this helper: the bare JSON schema passed directly
    (``required`` at the top level, as in the unit tests) and the wrapper dict
    built by ``LLMClient.complete_structured`` (``{"name", "schema", "strict"}``,
    with ``required`` nested under ``schema``). Nested objects referenced from
    ``$defs`` (e.g. ``PlanStep`` inside ``steps``, ``TableSelection`` inside
    ``tables``) get their own required-key sentence so the model cannot omit a
    field of an array element.
    """
    if not json_schema:
        return ""
    schema = json_schema.get("schema") or json_schema
    parts: list[str] = []
    required = schema.get("required") or []
    if required:
        parts.append(_JSON_FIELD_GUARD.format(keys=_format_guard_keys(required)))
    parts.extend(_nested_required_guards(schema))
    return "".join(parts)


def _format_guard_keys(keys: list) -> str:
    return ", ".join(f"'{k}'" for k in keys)


def _nested_required_guards(schema: dict) -> list[str]:
    """One guard sentence per nested object type referenced via ``$defs``."""
    guards: list[str] = []
    defs = schema.get("$defs") or {}
    seen: set[str] = set()
    for name, sub in defs.items():
        if not isinstance(sub, dict) or sub.get("type") != "object":
            continue
        if name in seen:
            continue
        seen.add(name)
        sub_required = sub.get("required") or []
        if sub_required:
            guards.append(
                "\n\nEvery '" + name + "' object must contain exactly these keys and "
                "no others: " + _format_guard_keys(sub_required) + "."
            )
    return guards


deepseek_provider = DeepSeekProvider()
