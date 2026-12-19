"""Measure WebSocket heartbeat latency while a shard's receiver is blocked."""

import asyncio
import time

from _loopback import MappedSession, upstream
from _measure import arguments, measure
from aiohttp import web

from qq_v2_sdk.protocol import RobotKey, TransportIdentity
from qq_v2_sdk.transport.http import HTTPTransport
from qq_v2_sdk.transport.shards import GatewayGroup, IdentifyBudget

BURST = 8


class Receiver:
    def __init__(self):
        self.last = 0
        self.blocked = asyncio.Event()
        self.release = asyncio.Event()
        self.done = asyncio.Event()

    async def accept(self, envelope):
        seq = envelope.payload["s"]
        if seq != self.last + 1:
            raise RuntimeError(f"out of order: {self.last} -> {seq}")
        if seq % BURST == 2:
            self.blocked.set()
            await self.release.wait()
        self.last = seq
        if seq % BURST == 1:
            self.done.set()


async def main(args):
    receiver = Receiver()
    beats = asyncio.Queue()
    socket = web.WebSocketResponse()

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            await request.read()
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path == "/gateway/bot":
            return web.json_response(
                {
                    "url": base.replace("http:", "ws:") + "/ws",
                    "shards": 1,
                    "session_start_limit": {
                        "total": 10,
                        "remaining": 10,
                        "reset_after": 60000,
                        "max_concurrency": 1,
                    },
                }
            )
        if request.path != "/ws":
            raise web.HTTPNotFound()
        await socket.prepare(request)
        await socket.send_json({"op": 10, "d": {"heartbeat_interval": 300000}})
        if (await socket.receive_json())["op"] != 2:
            raise RuntimeError("expected Identify")
        await socket.send_json(
            {"op": 0, "s": 1, "t": "READY", "d": {"session_id": "local"}}
        )
        async for message in socket:
            beat = message.json()
            if beat["op"] != 1:
                raise RuntimeError("expected heartbeat")
            await socket.send_json({"op": 11})
            beats.put_nowait(beat["d"])
        return socket

    async def run(count, record):
        for _ in range(count):
            previous = receiver.last
            receiver.blocked.clear()
            receiver.done.clear()
            receiver.release.clear()
            for i in range(1, BURST + 1):
                await socket.send_json(
                    {"op": 0, "s": previous + i, "t": "EXTRA", "d": {}}
                )
            await receiver.blocked.wait()
            start = time.perf_counter()
            await socket.send_json({"op": 1})
            seq = await beats.get()
            record(time.perf_counter() - start)
            if seq != previous:
                raise RuntimeError("heartbeat advanced before acceptance")
            receiver.release.set()
            await receiver.done.wait()
            if receiver.last != previous + BURST:
                raise RuntimeError("lost dispatch")
        return {"accepted": count * BURST, "burst": BURST}

    async with upstream(serve) as base:
        http = HTTPTransport(
            TransportIdentity(RobotKey("app")),
            "fixture-secret",
            session_factory=lambda: MappedSession(base),
        )
        group = GatewayGroup(http, receiver, IdentifyBudget())
        task = asyncio.create_task(group.run())
        try:
            await asyncio.wait_for(receiver.done.wait(), 5)
            await measure("heartbeat", args, run)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await http.close()
            if not task.cancelled():
                task.result()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(arguments(500)), 120))
