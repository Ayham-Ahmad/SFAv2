"""Dependency-free in-process metrics (Prometheus text-format compatible).

Counters and histograms live in a process-wide singleton (`metrics`). A future
`/metrics` endpoint can call `metrics.render()` to expose Prometheus exposition
text; for now the counters are also surfaced via the `summary()` helper for
structured logging. Deliberately no third-party dependency (prometheus_client is
not installed), so this module imports nothing from the rest of the package.
"""

import threading


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple, int]] = {}
        self._histograms: dict[str, list[float]] = {}

    def inc(
        self,
        name: str,
        labels: dict[str, str] | None = None,
        amount: int = 1,
    ) -> None:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            bucket = self._counters.setdefault(name, {})
            bucket[key] = bucket.get(key, 0) + amount

    def observe(self, name: str, value: float) -> None:
        with self._lock:
            self._histograms.setdefault(name, []).append(value)

    def get(self, name: str, labels: dict[str, str] | None = None) -> int:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            return self._counters.get(name, {}).get(key, 0)

    def render(self) -> str:
        """Prometheus exposition text for all collected metrics."""
        lines: list[str] = []
        with self._lock:
            for name, bucket in sorted(self._counters.items()):
                lines.append(f"# TYPE {name} counter")
                for key, value in sorted(bucket.items()):
                    if key:
                        label_str = "{" + ",".join(f'{k}="{v}"' for k, v in key) + "}"
                    else:
                        label_str = ""
                    lines.append(f"{name}{label_str} {value}")
            for name, observations in sorted(self._histograms.items()):
                lines.append(f"# TYPE {name} histogram")
                lines.append(f"{name}_count {len(observations)}")
                lines.append(f"{name}_sum {sum(observations)}")
        return "\n".join(lines) + "\n"

    def summary(self) -> dict:
        """Plain-dict snapshot for structured logging (JSON-friendly)."""
        with self._lock:
            return {
                name: {
                    ", ".join(f"{k}={v}" for k, v in key) or "total": count
                    for key, count in bucket.items()
                }
                for name, bucket in self._counters.items()
            }


metrics = Metrics()
