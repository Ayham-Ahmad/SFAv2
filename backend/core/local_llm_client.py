import httpx
import sentry_sdk
from typing import Dict, Tuple, Any, Optional


class LocalLLMResponse:
    """Wraps an OpenAI-compatible response dict to match the Groq SDK response interface."""
    def __init__(self, data: dict):
        self._data = data
        self.choices = [type('Choice', (), {'message': type('Message', (), {'content': data.get("choices", [{}])[0].get("message", {}).get("content", "")})()})()]
        self.usage = type('Usage', (), {
            'prompt_tokens': data.get("usage", {}).get("prompt_tokens", 0),
            'completion_tokens': data.get("usage", {}).get("completion_tokens", 0),
            'total_tokens': data.get("usage", {}).get("total_tokens", 0),
        })()


async def call_local_llm(
    prompt: str,
    config: Dict[str, Any],
    usage_metrics: Dict[str, Any],
    temperature: float = 0.0,
    max_tokens: int = 2048,
    stop: Optional[list[str]] = None,
) -> Tuple[str, Dict[str, Any]]:
    from ..utils.calculating import extract_tokens

    base_url = config.get("base_url", "http://localhost:11434").rstrip("/")
    model_name = config.get("model_name", "llama3")
    api_key = config.get("api_key")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if stop:
        payload["stop"] = stop

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{base_url}/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()

        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if not content:
            raise ValueError("Local LLM returned an empty response.")

        response_obj = LocalLLMResponse(data)
        extract_tokens(response_obj, f"local-llm:{model_name}", usage_metrics)
        usage_metrics["api_call"] += 1

        return content, usage_metrics

    except httpx.ConnectError:
        sentry_sdk.capture_message(f"[LocalLLM] Cannot connect to {base_url}", level="error")
        return f"Final Answer: Cannot connect to local LLM at {base_url}. Is the server running?", usage_metrics
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return "Final Answer: I encountered a technical issue connecting to the local LLM. Please try again shortly.", usage_metrics
