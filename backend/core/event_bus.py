import asyncio
import json
import logging
from typing import AsyncGenerator, Dict, Any

logger = logging.getLogger("sfa.event_bus")

# Cap per-subscriber queue size. A slow consumer that cannot keep up should not
# let the publisher buffer an unbounded amount of memory; on overflow the OLDEST
# events are dropped so the consumer still gets the most recent state.
QUEUE_MAXSIZE = 500


class EventBus:

    def __init__(self):
        self._subscribers: Dict[int, asyncio.Queue] = {}
        self._counter = 0
        self._lock = asyncio.Lock()

    async def subscribe(self) -> int:
        async with self._lock:
            self._counter += 1
            queue = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
            self._subscribers[self._counter] = queue
            return self._counter

    async def unsubscribe(self, subscriber_id: int):
        async with self._lock:
            self._subscribers.pop(subscriber_id, None)

    async def publish(self, event_type: str, data: Dict[str, Any]):
        payload = json.dumps({"event": event_type, "data": data})
        queues = []
        async with self._lock:
            queues = list(self._subscribers.values())
        for queue in queues:
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # Drop the oldest so the consumer sees the newest state.
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    queue.put_nowait(payload)
                except asyncio.QueueFull:
                    logger.warning("event_bus.publish | queue full; dropping event %s", event_type)

    async def stream(self, subscriber_id: int) -> AsyncGenerator[str, None]:
        async with self._lock:
            queue = self._subscribers.get(subscriber_id)
        if not queue:
            return
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            await self.unsubscribe(subscriber_id)


event_bus = EventBus()
