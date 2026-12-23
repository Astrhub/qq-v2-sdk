"""Real loopback WS groups and deterministic robot-wide Session budgets."""

import asyncio
import copy
import ssl
from dataclasses import replace
from types import SimpleNamespace

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream
from test_transport_receive import (
    HELLO,
    READY,
    FakeGatewayHTTP,
    FakeWS,
    StepClock,
    gateway_document,
)

from qq_v2_sdk.errors import V2Error
from qq_v2_sdk.protocol import RawEnvelope, RequestSpec
from qq_v2_sdk.transport.http import HTTPTransport
from qq_v2_sdk.transport.shards import (
    GatewayGroup,
    IdentifyBudget,
    ShardIngress,
    gateway_info,
)
from qq_v2_sdk.transport.websocket import Gateway


@pytest.mark.parametrize(
    "key,value",
    [("shards", v) for v in (None, 0, -1, True, "2", 1025)]
    + [
        ("total", True),
        ("total", 0),
        ("remaining", -1),
        ("remaining", 101),
        ("remaining", False),
        ("reset_after", 0),
        ("reset_after", 86400001),
        ("reset_after", "5000"),
        ("max_concurrency", 0),
        ("max_concurrency", True),
        ("max_concurrency", -1),
    ],
)
def test_gateway_contract_never_coerces_or_falls_back(key, value):
    data = gateway_document("wss://api.sgroup.qq.com/websocket")
    (data if key == "shards" else data["session_start_limit"])[key] = value
    with pytest.raises(V2Error) as exc:
        gateway_info(data)
    assert exc.value.code == "invalid_gateway"


class Discovery:
    def __init__(self, config, *, remaining=100, concurrency=1, reset=20000):
        self.identity = config["identity"]
        self.data = gateway_document(
            "wss://api.sgroup.qq.com/websocket",
            remaining=remaining,
            concurrency=concurrency,
            reset=reset,
        )
        self.calls = []

    async def request(self, spec):
        self.calls.append(spec.url)
        assert spec.url == "https://api.bot.qq.com/gateway/bot"
        return SimpleNamespace(data=copy.deepcopy(self.data))


async def test_shared_budget_five_second_window_remaining_reset_and_cancellation(
    config,
):
    clock = StepClock()
    budget = IdentifyBudget(clock=lambda: clock.now, sleep=clock.sleep)
    first, second = (
        Discovery(config, remaining=2, concurrency=1),
        Discovery(config, remaining=100),
    )
    await budget.acquire(first, lambda: None)
    pending = asyncio.create_task(budget.acquire(second, lambda: None))
    await clock.tick()
    await pending
    assert clock.now == 5 and budget.remaining == 0 and second.calls == []
    pending = asyncio.create_task(budget.acquire(first, lambda: None))
    first.data["session_start_limit"]["remaining"] = 3
    await clock.tick()
    await pending
    assert clock.now == 20 and budget.remaining == 2 and len(first.calls) == 2
    pending = asyncio.create_task(budget.acquire(second, lambda: None))
    delay, future = await asyncio.wait_for(clock.waits.get(), 1)
    assert delay == 5
    pending.cancel()
    await asyncio.gather(pending, return_exceptions=True)
    assert budget.remaining == 2 and future.cancelled() and not budget.lock.locked()


async def test_refresh_rate_limit_cools_down_all_shards_without_refunding_identify(
    config,
):
    clock = StepClock()
    budget = IdentifyBudget(clock=lambda: clock.now, sleep=clock.sleep)
    http = Discovery(config, remaining=2, concurrency=1, reset=200000)
    await budget.acquire(http, lambda: None)
    assert budget.remaining == 1
    clock.now = 61
    original_request = http.request
    attempts = []

    async def throttled(spec):
        attempts.append(spec.url)
        if len(attempts) == 1:
            raise V2Error(
                "qq_rate_limited",
                "fixture",
                status=429,
                http_status=429,
                retry_after="120",
            )
        return await original_request(spec)

    http.request = throttled

    async def refresh():
        try:
            return await budget.discover(http, refresh=True)
        except V2Error as exc:
            return exc.code

    results = await asyncio.gather(*(refresh() for _ in range(16)))
    assert results.count("qq_rate_limited") == 1 and len(attempts) == 1
    assert all(result is budget.info for result in results[1:])
    assert budget.refresh_not_before == 181 and budget.remaining == 1
    clock.now = 180
    assert (
        await budget.discover(http, refresh=True) is budget.info and len(attempts) == 1
    )
    clock.now = 181
    http.data["session_start_limit"]["remaining"] = 2
    await budget.discover(http, refresh=True)
    assert len(attempts) == 2 and budget.remaining == 1 and not budget.lock.locked()


async def test_handshake_completion_sets_rate_window_and_uncertainty_does_not_refund(
    config,
):
    clock = StepClock()
    budget = IdentifyBudget(clock=lambda: clock.now, sleep=clock.sleep)
    http = Discovery(config)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def uncertain():
        async with budget.session_start(http, lambda: None):
            entered.set()
            await finish.wait()

    task = asyncio.create_task(uncertain())
    await entered.wait()
    clock.now = 3
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert budget.remaining == 99 and list(budget.starts) == [3]
    pending = asyncio.create_task(budget.acquire(http, lambda: None))
    await clock.tick()
    await pending
    assert clock.now == 8 and budget.remaining == 98


async def test_resume_with_no_budget_bypasses_wait_and_keeps_real_seq(config, receiver):
    cursor = ShardIngress(receiver)
    budget = IdentifyBudget()
    http = FakeGatewayHTTP(
        config["identity"],
        [FakeWS([HELLO, {"op": 0, "s": 3, "t": "RESUMED", "d": {}}, 4014])],
    )
    budget.info = gateway_document("wss://api.sgroup.qq.com/websocket", remaining=0)
    budget.remaining, budget.reset_at = 0, 0
    gateway = Gateway(http, cursor, budget=budget, attempts=1)
    gateway.session_id, cursor.last_sequence = "observed-session", 2
    socket = http.sockets[0]
    try:
        with pytest.raises(V2Error) as exc:
            await gateway.run()
        assert exc.value.business_code == 4014
        assert socket.sent[0] == {
            "op": 6,
            "d": {
                "token": "QQBot fixture-access-token",
                "session_id": "observed-session",
                "seq": 2,
            },
        }
        assert budget.remaining == 0 and not budget.starts
    finally:
        await gateway.close()


async def test_independent_cursors_advance_only_on_accept(receiver):
    left, right = ShardIngress(receiver), ShardIngress(receiver)
    await left.accept(RawEnvelope({**READY, "s": 100}, 1))
    await right.accept(RawEnvelope({**READY, "s": 2}, 1))
    receiver.full = True
    with pytest.raises(V2Error):
        await right.accept(RawEnvelope({**READY, "s": 3}, 2))
    assert left.last_sequence == 100 and right.last_sequence == 2
    assert len(receiver.events) == 2


@pytest.fixture
async def group_env(config, receiver):
    handshakes, beats = asyncio.Queue(), asyncio.Queue()
    sockets, requests = {}, []
    suggestion = [3]
    info = {"url": ""}

    async def handle(request):
        requests.append((request.method, request.path))
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-group-token", "expires_in": 7200}
            )
        if request.path == "/gateway/bot":
            assert request.headers["Authorization"] == "QQBot fixture-group-token"
            return web.json_response(
                gateway_document(info["url"], shards=suggestion[0])
            )
        if request.path == "/check":
            assert request.headers["Authorization"] == "QQBot fixture-group-token"
            return web.json_response({"alive": True})
        assert (
            request.path == "/ws"
            and "Authorization" not in request.headers
            and "Cookie" not in request.headers
        )
        ws = web.WebSocketResponse(autoclose=False)
        await ws.prepare(request)
        await ws.send_json(HELLO)
        login = await ws.receive_json()
        shard = (
            login["d"]["shard"][0]
            if login["op"] == 2
            else int(login["d"]["session_id"].split("-")[-1])
        )
        sockets[shard] = ws
        handshakes.put_nowait(login)
        seq = 100 if shard == 0 else shard
        await ws.send_json(
            {
                "op": 0,
                "s": seq,
                "t": "READY" if login["op"] == 2 else "RESUMED",
                "d": {"session_id": f"session-{shard}", "user": {"id": "real-bot"}},
            }
        )
        await ws.send_json({"op": 1})
        async for msg in ws:
            value = msg.json()
            if value["op"] == 1:
                beats.put_nowait((shard, value["d"]))
                await ws.send_json({"op": 11})
        return ws

    async with upstream(handle) as base:
        info["url"] = base.replace("http:", "ws:") + "/ws"
        http = HTTPTransport(
            replace(config["identity"], shard_mode="auto"),
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        context = ssl.create_default_context()
        group = GatewayGroup(http, receiver, IdentifyBudget(), ssl_context=context)
        try:
            yield SimpleNamespace(
                group=group,
                http=http,
                receiver=receiver,
                context=context,
                sockets=sockets,
                handshakes=handshakes,
                beats=beats,
                suggestion=suggestion,
                requests=requests,
                config=config,
            )
        finally:
            await group.close()
            await http.close()


async def start_group(e, count):
    e.suggestion[0] = count
    task = asyncio.create_task(e.group.run())
    logins = [await asyncio.wait_for(e.handshakes.get(), 2) for _ in range(count)]
    beats = [await asyncio.wait_for(e.beats.get(), 2) for _ in range(count)]
    return task, logins, beats


@pytest.mark.parametrize("count", [2, 9])
async def test_auto_group_opens_every_shard_without_starving_http_or_token(
    group_env, count
):
    e = group_env
    task = None
    try:
        task, logins, beats = await start_group(e, count)
        assert sorted(x["d"]["shard"] for x in logins) == [
            [i, count] for i in range(count)
        ]
        assert all(x["op"] == 2 for x in logins)
        assert sorted(beats) == [(i, 100 if i == 0 else i) for i in range(count)]
        assert e.group.online and e.group.status()["connected"] == count
        assert e.group.status()["recommended"] == e.group.status()["planned"] == count
        e.http._expires = 0
        responses = await asyncio.wait_for(
            asyncio.gather(
                *(
                    e.http.request(RequestSpec("production", "GET", "/check"))
                    for _ in range(6)
                )
            ),
            2,
        )
        assert all(r.data == {"alive": True} for r in responses)
        assert e.requests.count(("POST", "/app/getAppAccessToken")) == 2
        assert e.requests.count(("GET", "/gateway/bot")) == 1
        assert e.http.session.inner.connector is not e.group.session.connector
        assert e.group.session.connector.limit == 32
        assert e.group.session.connector._ssl is e.context
        assert e.group.session.connector._ssl.check_hostname
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await e.group.close()
    assert not e.group.tasks and e.group.session.closed
    assert all(not g.tasks and g.ws is None for g in e.group.gateways)
    assert len(e.receiver.events) == count


async def test_manual_group_ignores_recommendation_but_reports_it(group_env):
    e = group_env
    e.http.identity = replace(e.config["identity"], shard=(2, 5))
    task = asyncio.create_task(e.group.run())
    try:
        login = await asyncio.wait_for(e.handshakes.get(), 2)
        await asyncio.wait_for(e.beats.get(), 2)
        assert login["d"]["shard"] == [2, 5] and e.group.online
        assert e.group.status()["recommended"] == 3 and e.group.status()["planned"] == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "count,code",
    [(0, "invalid_gateway"), (True, "invalid_gateway"), (33, "shard_capacity")],
)
async def test_invalid_or_unsupported_auto_group_starts_no_sockets(
    group_env, count, code
):
    e = group_env
    e.suggestion[0] = count
    with pytest.raises(V2Error) as exc:
        await e.group.run()
    assert (
        exc.value.code == code
        and e.group.session is None
        and e.group.status()["state"] == "failed"
    )
    assert not e.sockets and not e.group.tasks


async def test_one_shard_resume_then_identify_preserves_others_and_aggregates_failure(
    group_env, monkeypatch
):
    e = group_env
    original = Gateway.__init__
    waiting, release = asyncio.Event(), asyncio.Event()

    async def short_backoff(delay):
        if delay < 15:
            waiting.set()
            await release.wait()
        else:
            await asyncio.Event().wait()

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs, sleep=short_backoff, jitter=lambda: 0)

    monkeypatch.setattr(Gateway, "__init__", init)
    task = None
    try:
        task, _, _ = await start_group(e, 2)
        await e.sockets[1].close(code=4009)
        await asyncio.wait_for(waiting.wait(), 2)
        assert (
            not e.group.online
            and e.group.state == "degraded"
            and e.group.gateways[0].online
        )
        release.set()
        resume = await asyncio.wait_for(e.handshakes.get(), 2)
        await asyncio.wait_for(e.beats.get(), 2)
        assert (
            resume["op"] == 6
            and resume["d"]["seq"] == 1
            and resume["d"]["session_id"] == "session-1"
        )
        assert e.group.budget.remaining == 98
        await e.sockets[1].close(code=4006)
        fresh = await asyncio.wait_for(e.handshakes.get(), 2)
        await asyncio.wait_for(e.beats.get(), 2)
        assert (
            fresh["op"] == 2
            and fresh["d"]["shard"] == [1, 2]
            and e.group.budget.remaining == 97
        )
        assert e.group.gateways[0].ingress.last_sequence == 100
        await e.sockets[1].close(code=4014)
        with pytest.raises(V2Error) as exc:
            await asyncio.wait_for(task, 2)
        assert exc.value.business_code == 4014 and e.group.state == "failed"
        assert not e.group.online and e.group.session.closed and not e.group.tasks
    finally:
        release.set()
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_http_gateway_discovery_waits_for_retry_after_without_terminating(
    group_env, monkeypatch
):
    e = group_env
    e.suggestion[0] = 1
    original = e.group.budget.discover
    calls, delays = [], []
    parked, resume = asyncio.Event(), asyncio.Event()

    async def discover(http, *, refresh=False):
        calls.append(refresh)
        if len(calls) == 1:
            raise V2Error(
                "qq_rate_limited",
                "fixture",
                status=429,
                http_status=429,
                retry_after="120",
            )
        return await original(http, refresh=refresh)

    async def sleep(delay):
        delays.append(delay)
        parked.set()
        await resume.wait()

    monkeypatch.setattr(e.group.budget, "discover", discover)
    e.group.sleep, e.group.jitter = sleep, lambda: 0
    task = asyncio.create_task(e.group.run())
    try:
        await asyncio.wait_for(parked.wait(), 2)
        status = e.group.status()
        assert (
            delays == [120]
            and status["state"] == "backoff"
            and status["connected"] == 0
        )
        assert (
            status["discovery_failure"]["retry_after"] == "120"
            and status["next_retry_at"] is not None
        )
        assert not task.done() and e.group.session is None
        resume.set()
        assert (await asyncio.wait_for(e.handshakes.get(), 2))["op"] == 2
        await asyncio.wait_for(e.beats.get(), 2)
        assert (
            e.group.online and e.group.next_retry_at is None and calls == [False, False]
        )
    finally:
        resume.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await e.group.close()


async def test_handler_failure_is_isolated_to_failing_shard(group_env):
    e = group_env

    class Receiver:
        async def accept(self, envelope):
            if envelope.payload["t"] == "READY":
                envelope.payload["s"] = 999
                envelope.payload["d"]["session_id"] = "rewritten"
            if envelope.payload["t"] == "BROKEN_EVENT":
                raise RuntimeError("private note")

    e.group.ingress = Receiver()
    task, _, beats = await start_group(e, 2)
    try:
        assert sorted(beats) == [(0, 100), (1, 1)]
        left, right = e.group.gateways
        assert (left.session_id, right.session_id) == ("session-0", "session-1")
        await e.sockets[0].send_json({"op": 0, "s": 101, "t": "BROKEN_EVENT"})
        done, _ = await asyncio.wait(
            e.group.tasks, timeout=2, return_when=asyncio.FIRST_COMPLETED
        )
        assert len(done) == 1
        await e.sockets[1].send_json({"op": 0, "s": 3, "t": "FUTURE_EVENT"})
        await e.sockets[1].send_json({"op": 1})
        assert await asyncio.wait_for(e.beats.get(), 2) == (1, 3)
        assert left.ingress.last_sequence == 100
        assert not task.done() and e.group.state == "degraded"
        failure = e.group.terminal_failures[0]
        assert failure["code"] == "handler_failed"
        assert "private note" not in repr(failure)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_single_shard_preserves_callback_exception_chain(group_env):
    cause = ValueError("cause")
    error = RuntimeError("failed callback")

    class Receiver:
        async def accept(self, envelope):
            if envelope.payload["t"] == "BROKEN_EVENT":
                raise error from cause

    group_env.group.ingress = Receiver()
    task, _, _ = await start_group(group_env, 1)
    try:
        await group_env.sockets[0].send_json({"op": 0, "s": 101, "t": "BROKEN_EVENT"})
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(task, 2)
        assert caught.value is error and error.__cause__ is cause
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_slow_dispatch_keeps_heartbeats_and_other_shards_live(group_env):
    started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    seen = []

    class Receiver:
        async def accept(self, envelope):
            if envelope.payload["t"] == "READY":
                return
            seq = envelope.payload["s"]
            seen.append(seq)
            if seq == 101:
                started.set()
                await release.wait()
            if seq == 102:
                finished.set()

    e = group_env
    e.group.ingress = Receiver()
    task, _, _ = await start_group(e, 2)
    try:
        left, right = e.sockets[0], e.sockets[1]
        await left.send_json({"op": 0, "s": 101, "t": "SLOW"})
        await asyncio.wait_for(started.wait(), 2)
        await left.send_json({"op": 0, "s": 102, "t": "NEXT"})
        await left.send_json({"op": 1})
        assert await asyncio.wait_for(e.beats.get(), 2) == (0, 100)
        await right.send_json({"op": 0, "s": 2, "t": "OTHER"})
        await right.send_json({"op": 1})
        assert await asyncio.wait_for(e.beats.get(), 2) == (1, 2)
        assert seen == [101, 2]
        release.set()
        await asyncio.wait_for(finished.wait(), 2)
        assert seen == [101, 2, 102]
        assert e.group.gateways[0].ingress.last_sequence == 102
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("redirect", [False, True], ids=["direct", "redirect"])
async def test_actual_aiohttp_websocket_handshake_and_redirect(config, redirect):
    heartbeat_received, release = asyncio.Event(), asyncio.Event()
    server_frames, handshakes = [], []
    seen_payloads = []

    class Receiver:
        async def accept(self, envelope):
            seen_payloads.append(envelope.payload)

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        if request.path == "/gateway/bot":
            assert request.headers["Authorization"] == "QQBot fixture-token"
            return web.json_response(gateway_document(gateway_url))
        assert "Authorization" not in request.headers
        handshakes.append(str(request.url))
        if request.path == "/redirect":
            raise web.HTTPFound(target_url)
        assert request.path == "/websocket" and request.query["route"] == "fixture"
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json(HELLO)
        server_frames.append(await ws.receive_json())
        await ws.send_json(READY)
        await ws.send_json(
            {
                "op": 0,
                "s": 8,
                "t": "FUTURE_EVENT",
                "id": "evt-8",
                "d": {"id": "m8"},
            }
        )
        for _ in range(200):
            if cursor.last_sequence == 8:
                break
            await asyncio.sleep(0.01)
        await ws.send_json({"op": 1})
        server_frames.append(await ws.receive_json())
        await ws.send_json({"op": 11})
        heartbeat_received.set()
        await release.wait()
        await ws.close()
        return ws

    class LocalSession(MappedSession):
        async def ws_connect(self, url, **kwargs):
            assert url == gateway_url
            return await self.inner.ws_connect(url, **kwargs)

    cursor = ShardIngress(Receiver())
    async with upstream(handler) as base, upstream(handler) as ws_base:
        target_url = ws_base + "/websocket?route=fixture"
        gateway_url = (base + "/redirect" if redirect else target_url).replace(
            "http://", "ws://", 1
        )
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: LocalSession(base),
        )
        gateway = Gateway(http, cursor)
        task = asyncio.create_task(gateway.run())
        try:
            await asyncio.wait_for(heartbeat_received.wait(), 2)
            assert handshakes == (
                [base + "/redirect", target_url] if redirect else [target_url]
            )
            assert gateway.online and server_frames[0]["op"] == 2
            assert server_frames[0]["d"]["token"] == "QQBot fixture-token"
            assert server_frames[1] == {"op": 1, "d": 8}
            assert cursor.last_sequence == 8
            assert seen_payloads[-1]["id"] == "evt-8"
        finally:
            task.cancel()
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            await gateway.close()
            await http.close()
        assert http.session.closed and not gateway.tasks
