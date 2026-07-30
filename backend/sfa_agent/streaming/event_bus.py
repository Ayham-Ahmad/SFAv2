import asyncio
import json
import logging
from collections.abc import AsyncIterator

logger = logging.getLogger("sfa.streaming")


class EventBus:
    def __init__(self):
        self._queues: list[asyncio.Queue] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._queues.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._queues:
            self._queues.remove(q)

    async def publish(self, event: str, data: dict) -> None:
        logger.debug("event | %s | %s", event, json.dumps(data, default=str)[:200])
        for q in self._queues:
            await q.put({"event": event, "data": data})

    async def publish_done(self) -> None:
        await self.publish("done", {})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.publish_done()

    def stream(self) -> AsyncIterator:
        q = self.subscribe()
        return self._stream_inner(q)

    async def _stream_inner(self, q: asyncio.Queue) -> AsyncIterator:
        try:
            while True:
                msg = await asyncio.wait_for(q.get(), timeout=30.0)
                yield msg
                if msg.get("event") == "done":
                    return
                if msg.get("event") == "error":
                    return
        except asyncio.TimeoutError:
            yield {"event": "error", "data": {"code": "timeout", "message": "No event received for 30s"}}
        finally:
            self.unsubscribe(q)
