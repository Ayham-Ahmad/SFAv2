import json
import hashlib
from collections.abc import Callable


class RepetitionGuard:
    def __init__(self):
        self._seen: dict[str, str] = {}

    def _signature(self, tool_name: str, arguments: dict) -> str:
        norm = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
        raw = f"{tool_name}::{norm}"
        return hashlib.sha256(raw.encode()).hexdigest()

    def check(self, tool_name: str, arguments: dict) -> str | None:
        sig = self._signature(tool_name, arguments)
        if sig in self._seen:
            prior_summary = self._seen[sig]
            return (
                f"You already ran this exact call and got: {prior_summary}. "
                "Do not repeat it — use the data you already have, or try something different."
            )
        return None

    def record(self, tool_name: str, arguments: dict, summary: str) -> str:
        sig = self._signature(tool_name, arguments)
        self._seen[sig] = summary
        return sig
