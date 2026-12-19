"""Measure concurrent HTTP reads with one shared token refresh per batch."""

import asyncio
import time

from _loopback import MappedSession, upstream
from _measure import arguments, measure
from aiohttp import web

from qq_v2_sdk.protocol import RequestSpec, RobotKey, TransportIdentity
from qq_v2_sdk.transport.http import HTTPTransport

WORKERS = 12


async def main(args):
    now = 0
    spec = RequestSpec("production", "GET", "/items")
    connections = set()
    tokens = requests = active = peak = 0

    async def serve(request):
        nonlocal tokens, requests, active, peak
        connections.add(request.transport)
        if request.path == "/app/getAppAccessToken" and request.method == "POST":
            await request.read()
            tokens += 1
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path != "/items" or request.method != "GET":
            raise web.HTTPNotFound()
        if request.headers.get("Authorization") != "QQBot fixture":
            raise web.HTTPUnauthorized()
        requests += 1
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0)
            return web.json_response({"items": []})
        finally:
            active -= 1

    async def run(count, record):
        nonlocal now, tokens, requests, peak
        connections.clear()
        tokens = requests = peak = 0
        now += 10_000
        pending = iter(range(count))
        before_send = 0.0

        async def worker():
            def ready():
                nonlocal before_send
                before_send += time.perf_counter() - start

            for _ in pending:
                start = time.perf_counter()
                response = await http.request(spec, before_send=ready)
                record(time.perf_counter() - start)
                if response.status != 200 or response.data != {"items": []}:
                    raise RuntimeError("unexpected HTTP response")

        await asyncio.gather(*(worker() for _ in range(WORKERS)))
        if requests != count or tokens != 1 or peak > 6:
            raise RuntimeError(f"requests={requests}, tokens={tokens}, peak={peak}")
        return {
            "success": requests,
            "failures": count - requests,
            "connections": len(connections),
            "max_concurrent": peak,
            "workers": WORKERS,
            "token_calls": tokens,
            "mean_before_send_us": before_send * 1_000_000 / count,
        }

    async with upstream(serve) as base:
        http = HTTPTransport(
            TransportIdentity(RobotKey("app")),
            "fixture-secret",
            session_factory=lambda: MappedSession(base),
            clock=lambda: now,
        )
        try:
            await measure("concurrent_http", args, run)
        finally:
            await http.close()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(arguments(600)), 180))
