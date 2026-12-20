import asyncio
import time

import aiohttp
import pytest
from aiohttp import web
from test_transport_receive import READY, signed

from qq_v2_sdk import Client, RawEnvelope, V2Error, Webhook


async def test_embedded_dispatch_shares_setup_before_any_callback():
    entered, release = asyncio.Event(), asyncio.Event()
    seen = []

    class Bot(Client):
        async def setup_hook(self):
            assert self.http.session and not self.http.session.closed
            seen.append("setup")
            entered.set()
            await release.wait()

        async def on_ready(self, envelope):
            seen.append(envelope.payload["s"])

    bot = Bot("app", "fixture-secret")
    hook = bot.create_webhook()
    requests = [signed(dict(READY, s=n), now=int(time.time())) for n in range(3)]
    tasks = [asyncio.create_task(hook.handle(r)) for r in requests]
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert seen == ["setup"] and not hook.replays.items
        release.set()
        assert await asyncio.gather(*tasks) == [({"op": 12}, 200)] * 3
        async with bot:
            assert sorted(seen[1:]) == [0, 1, 2]
    finally:
        release.set()
        await bot.close()


async def test_builtin_webhook_verifies_signatures_and_releases_port():
    async with Client("app", "fixture-secret") as client:
        host, port = await client.start_webhook(port=0)
        assert host == "127.0.0.1" and port > 0
        with pytest.raises(RuntimeError, match="already running"):
            await client.start_webhook(port=0)
        url = f"http://{host}:{port}/qq"
        async with aiohttp.ClientSession() as session:
            for key, status in [("wrong", 401), ("fixture-secret", 200)]:
                req = signed(READY, secret=key, now=int(time.time()))
                async with session.post(url, data=req.raw, headers=req.headers) as r:
                    assert r.status == status
                    if status == 200:
                        assert await r.json() == {"op": 12}
    async with Client("app", "fixture-secret") as other:
        assert await other.start_webhook(port=port) == (host, port)


async def test_webhook_accepts_aiohttp_base_request(receiver):
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)

    async def handle(request: web.BaseRequest):
        assert isinstance(request, web.BaseRequest)
        assert not isinstance(request, web.Request)
        body, status = await hook.handle(request)
        return web.json_response(body, status=status)

    async def oversized():
        for _ in range(16):
            yield b"x" * (64 * 1024)
        yield b"x"

    runner = web.ServerRunner(web.Server(handle))
    try:
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}/qq"
        async with aiohttp.ClientSession() as session:
            req = signed(READY)
            for _ in range(2):
                async with session.post(url, data=req.raw, headers=req.headers) as r:
                    assert r.status == 200
                    assert await r.json() == {"op": 12}
            assert len(receiver.events) == 1

            bad = signed(READY, secret="wrong")
            async with session.post(url, data=bad.raw, headers=bad.headers) as r:
                assert r.status == 401

            headers = {"X-Bot-Appid": "app"}
            challenge = {
                "op": 13,
                "d": {"plain_token": "challenge", "event_ts": "1000"},
            }
            async with session.post(url, json=challenge, headers=headers) as r:
                assert r.status == 200
                assert (await r.json())["plain_token"] == "challenge"

            async with session.post(url, data=oversized(), headers=headers) as r:
                assert r.status == 413
    finally:
        await runner.cleanup()
        await hook.aclose()


async def test_setup_failure_closes_http_before_binding():
    class Failing(Client):
        async def setup_hook(self):
            raise RuntimeError("initialization failed")

    bot = Failing("app", "fixture-secret")
    with pytest.raises(RuntimeError, match="initialization failed"):
        await bot.start_webhook(port=0)
    assert bot.http.closed and bot.http.session.closed
    await bot.close()


async def test_cancelled_server_close_still_drains_listeners_and_waiters():
    bot = Client("app", "fixture-secret")
    await bot.start_webhook(port=0)
    started, stopped = asyncio.Event(), asyncio.Event()

    @bot.listen("READY")
    async def hold(event):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    await bot.accept(RawEnvelope(READY, 1))
    await asyncio.wait_for(started.wait(), 2)
    waiter = asyncio.create_task(bot.wait_for("READY"))
    closing = asyncio.create_task(bot.close())
    asyncio.get_running_loop().call_soon(closing.cancel)
    try:
        with pytest.raises(asyncio.CancelledError):
            await closing
        with pytest.raises(V2Error) as error:
            await asyncio.wait_for(waiter, 2)
        assert error.value.code == "service_stopped"
        assert stopped.is_set() and bot.http.session.closed
    finally:
        await bot.close()
