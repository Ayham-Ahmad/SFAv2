import json


def encode_sse(event: str, data: dict) -> str:
    lines = [
        f"event: {event}",
        f"data: {json.dumps(data, default=str)}",
        "",
        "",
    ]
    return "\n".join(lines)


def encode_ping() -> str:
    return encode_sse("ping", {})


def encode_error(code: str, message: str) -> str:
    return encode_sse("error", {"code": code, "message": message})
