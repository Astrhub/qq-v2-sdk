import asyncio
import json
import logging
from types import SimpleNamespace

import aiohttp
import pytest
from multidict import CIMultiDict

from qq_v2_sdk import ShardIngress
from qq_v2_sdk.errors import V2Error
from qq_v2_sdk.transport.config import TransportConfig
from qq_v2_sdk.transport.webhook import Webhook, signing_key
from qq_v2_sdk.transport.websocket import Gateway


def event(id="outer", seq=2):
    return {
        "op": 0,
        "s": seq,
        "id": id,
        "t": "FUTURE_EVENT",
        "d": {"id": "not-message", "extra": [1, 2]},
    }


class Callback:
    def __init__(self, payload, headers=None, *, raw=None):
        self.raw = (
            raw
            if raw is not None
            else json.dumps(payload, separators=(",", ":")).encode()
        )
        self.headers = CIMultiDict(headers or {})
        self.method = "POST"

    async def stream(self):
        for n in range(0, len(self.raw), 4096):
            yield self.raw[n : n + 4096]


def signed(payload, *, appid="app", secret="fixture-secret", now=1000):
    req = Callback(payload, {"X-Bot-Appid": appid, "X-Signature-Timestamp": str(now)})
    req.headers["X-Signature-Ed25519"] = (
        signing_key(secret).sign(str(now).encode() + req.raw).hex()
    )
    return req


def test_official_ed25519_fixture():
    key = signing_key("naOC0ocQE3shWLAfffVLB1rhYPG7")
    assert list(key.public_key().public_bytes_raw()) == [
        215,
        195,
        98,
        254,
        120,
        174,
        248,
        31,
        242,
        50,
        135,
        180,
        147,
        98,
        139,
        93,
        176,
        42,
        60,
        79,
        227,
        11,
        33,
        94,
        77,
        25,
        96,
        155,
        93,
        118,
        103,
        58,
    ]
    challenge_key = signing_key("DG5g3B4j9X2KOErG")
    assert (
        challenge_key.sign(b"1725442341Arq0D5A61EgUu4OxUvOp").hex()
        == "87befc99c42c651b3aac0278e71ada338433ae26fcb24307bdc5ad38c1adc2d01bcfcadc0842edac85e85205028a1132afe09280305f13aa6909ffc2d652c706"
    )


async def test_webhook_challenge_signature_replay_and_status(receiver):
    now = [1000]
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: now[0])
    try:
        assert not hook.online
        req = Callback(
            {"op": 13, "d": {"plain_token": "challenge", "event_ts": "1000"}},
            {"X-Bot-Appid": "app"},
        )
        response, code = await hook.handle(req)
        assert code == 200 and response["plain_token"] == "challenge"
        signing_key("fixture-secret").public_key().verify(
            bytes.fromhex(response["signature"]), b"1000challenge"
        )
        assert hook.challenge_answered and not hook.online
        req = signed(event())
        assert await hook.handle(req) == ({"op": 12}, 200)
        assert await hook.handle(signed(event())) == ({"op": 12}, 200)
        assert hook.online and len(receiver.events) == 1
        assert receiver.events[0].event_id == "outer"
        now[0] = 1400
        assert (await hook.handle(req))[1] == 401 and not hook.online
        hook.close()
        assert (await hook.handle(signed(event(), now=1400)))[1] == 503
    finally:
        hook.close()


class BlockingReceiver:
    def __init__(self):
        self.events = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0
        self.fail = None

    async def accept(self, envelope):
        self.calls += 1
        self.started.set()
        await self.release.wait()
        if self.fail is not None:
            raise self.fail
        self.events.append(envelope)


async def test_webhook_merges_same_signature_and_survives_first_cancel():
    receiver = BlockingReceiver()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        first = asyncio.create_task(hook.handle(signed(event())))
        await asyncio.wait_for(receiver.started.wait(), 1)
        second = asyncio.create_task(hook.handle(signed(event())))
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        assert len(hook.in_flight) == 1
        receiver.release.set()
        assert await asyncio.wait_for(second, 1) == ({"op": 12}, 200)
        assert receiver.calls == 1 and len(receiver.events) == 1
        assert not hook.in_flight and len(hook.replays.items) == 1
        assert (await hook.handle(signed(event())))[1] == 200
        assert receiver.calls == 1
    finally:
        await hook.aclose()


async def test_webhook_failure_allows_retry():
    receiver = BlockingReceiver()
    receiver.release.set()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        receiver.fail = V2Error("queue_full", "full", status=503)
        assert (await hook.handle(signed(event())))[1] == 503
        assert not hook.in_flight and not hook.replays.items
        receiver.fail = None
        assert (await hook.handle(signed(event())))[1] == 200
        assert receiver.calls == 2 and len(hook.replays.items) == 1
    finally:
        await hook.aclose()


async def test_webhook_orphan_reports_once_and_close_cancels(caplog):
    with caplog.at_level(logging.WARNING, logger="qq_v2_sdk.transport.webhook"):
        receiver = BlockingReceiver()
        hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
        waited = asyncio.create_task(hook.handle(signed(event())))
        await asyncio.wait_for(receiver.started.wait(), 1)
        waited.cancel()
        await asyncio.gather(waited, return_exceptions=True)
        receiver.fail = V2Error("queue_full", "full", status=503)
        receiver.release.set()
        await asyncio.gather(
            *(flight.task for flight in hook.in_flight.values()), return_exceptions=True
        )
        assert not hook.in_flight and not hook.replays.items
        warnings = [
            r.getMessage()
            for r in caplog.records
            if r.name == "qq_v2_sdk.transport.webhook" and r.levelno == logging.WARNING
        ]
        assert warnings == ["Webhook delivery failed with no waiter: queue_full"]
    asyncio_records = [r for r in caplog.records if r.name == "asyncio"]
    assert not any(r.levelno >= logging.ERROR for r in asyncio_records)

    receiver = BlockingReceiver()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        pending = asyncio.create_task(hook.handle(signed(event())))
        await asyncio.wait_for(receiver.started.wait(), 1)
        shared = [flight.task for flight in hook.in_flight.values()]
        await hook.aclose()
        assert all(task.done() for task in shared) and not hook.in_flight
        assert (await pending)[1] == 503
        assert not hook.replays.items
        # A waiter that outlives close cannot leave an unstarted task behind.
        assert (await hook.handle(signed(event())))[1] == 503
    finally:
        await hook.aclose()


async def test_webhook_aclose_returns_when_called_from_in_flight_task() -> None:
    finished = asyncio.Event()

    class Closer:
        def __init__(self):
            self.hook = None

        async def accept(self, envelope):
            await self.hook.aclose()
            finished.set()

    receiver = Closer()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    receiver.hook = hook
    assert (await hook.handle(signed(event())))[1] == 503
    assert finished.is_set()
    assert not hook.in_flight and (await hook.handle(signed(event())))[1] == 503


async def test_webhook_aclose_cancels_slow_body_waiter_and_other_delivery() -> None:
    slow_started = asyncio.Event()
    drained = asyncio.Event()
    first_started = asyncio.Event()
    other_started = asyncio.Event()
    close_now = asyncio.Event()
    finished = asyncio.Event()

    class SlowCallback(Callback):
        async def stream(self):
            slow_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                drained.set()
            yield b""

    class Receiver:
        async def accept(self, envelope):
            if envelope.event_id == "first":
                first_started.set()
                await close_now.wait()
                await hook.aclose()
                assert drained.is_set()
                finished.set()
            else:
                other_started.set()
                await asyncio.Event().wait()

    receiver = Receiver()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)

    slow = SlowCallback(
        {"op": 0, "id": "slow", "t": "FUTURE_EVENT", "d": {}},
        {"X-Bot-Appid": "app"},
        raw=b"",
    )
    slow_task = asyncio.create_task(hook.handle(slow))
    await asyncio.wait_for(slow_started.wait(), 1)
    first = asyncio.create_task(hook.handle(signed(event("first"))))
    await asyncio.wait_for(first_started.wait(), 1)
    second = asyncio.create_task(hook.handle(signed(event("first"))))
    other = asyncio.create_task(hook.handle(signed(event("other"))))
    await asyncio.wait_for(other_started.wait(), 1)
    assert hook.active == 4 and len(hook.in_flight) == 2
    close_now.set()
    results = await asyncio.wait_for(
        asyncio.gather(slow_task, first, second, other, return_exceptions=True),
        1,
    )
    assert all(result == ({"code": "service_stopped"}, 503) for result in results)
    assert finished.is_set() and drained.is_set()
    assert not hook.in_flight and not hook.replays.items


async def test_webhook_acknowledges_and_stays_online_after_all_waiters_cancel() -> None:
    receiver = BlockingReceiver()
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        waiter = asyncio.create_task(hook.handle(signed(event())))
        await asyncio.wait_for(receiver.started.wait(), 1)
        flight = next(iter(hook.in_flight.values()))
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        receiver.release.set()
        await asyncio.wait_for(flight.task, 1)
        assert receiver.calls == 1 and len(receiver.events) == 1
        assert len(hook.replays.items) == 1 and hook.online
        assert (await hook.handle(signed(event())))[1] == 200
        assert receiver.calls == 1
    finally:
        receiver.release.set()
        await hook.aclose()


@pytest.mark.parametrize(
    "bad",
    ["signature", "body", "appid", "timestamp", "method", "size", "unsigned", "opcode"],
)
async def test_webhook_rejects_before_intake(receiver, bad):
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    req = signed(event())
    if bad == "signature":
        req.headers["X-Signature-Ed25519"] = "00" * 64
    if bad == "body":
        req.raw += b" "
    if bad == "appid":
        req.headers["X-Bot-Appid"] = "another"
    if bad == "timestamp":
        req = signed(event(), now=2000)
    if bad == "method":
        req.method = "GET"
    if bad == "size":
        req.headers["Content-Length"] = str(1024 * 1024 + 1)
    if bad == "unsigned":
        req.headers.pop("X-Signature-Ed25519")
    if bad == "opcode":
        req = signed({"op": 12})
    try:
        _, status = await hook.handle(req)
        assert status >= 400 and len(receiver.events) == 0 and not hook.online
    finally:
        hook.close()


async def test_webhook_full_queue_never_acknowledges(receiver):
    receiver.full = True
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        assert (await hook.handle(signed(event())))[1] == 503
        assert not hook.online and not hook.replays.items
        receiver.full = False
        assert (await hook.handle(signed(event())))[1] == 200
        hook.active = 16
        assert (await hook.handle(signed(event("another"))))[1] == 503
        hook.active = 0
    finally:
        hook.close()


class FakeWS:
    def __init__(self, frames):
        self.frames = asyncio.Queue()
        for frame in frames:
            self.frames.put_nowait(frame)
        self.sent = []
        self.closed = False
        self.close_code = 1000
        self.idle = asyncio.Event()

    async def receive(self):
        if self.frames.empty():
            self.idle.set()
        frame = await self.frames.get()
        if isinstance(frame, int):
            self.close_code = frame
            return SimpleNamespace(type=aiohttp.WSMsgType.CLOSE, data=frame)
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(frame))

    async def send_json(self, value):
        self.sent.append(value)

    async def close(self):
        self.closed = True


def gateway_document(url, *, shards=1, remaining=100, concurrency=100, reset=86400000):
    return {
        "url": url,
        "shards": shards,
        "session_start_limit": {
            "total": 100,
            "remaining": remaining,
            "max_concurrency": concurrency,
            "reset_after": reset,
        },
    }


class FakeGatewayHTTP:
    transport_config = TransportConfig()

    def __init__(self, identity, sockets):
        self.identity, self.sockets = identity, list(sockets)
        self.session = self
        self.connects = 0

    async def request(self, _):
        return SimpleNamespace(data=gateway_document("wss://api.bot.qq.com/websocket"))

    async def token(self):
        return "fixture-access-token"

    async def ws_connect(self, *args, **kwargs):
        self.connects += 1
        item = self.sockets.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


HELLO = {"op": 10, "d": {"heartbeat_interval": 45000}}
READY = {
    "op": 0,
    "s": 1,
    "t": "READY",
    "d": {"session_id": "fixture-session", "user": {"id": "bot"}},
}


async def reconnect_sleep(delay):
    if delay > 1:
        await asyncio.Event().wait()
    await asyncio.sleep(0)


async def test_gateway_first_connect_resume_full_envelope_and_fatal(config, receiver):
    ingress = ShardIngress(receiver)
    first = FakeWS([HELLO, READY, event(), {"op": 7}])
    second = FakeWS([HELLO, {"op": 0, "s": 3, "t": "RESUMED", "d": ""}, event(), 4014])
    http = FakeGatewayHTTP(
        config["identity"], [OSError("first connect"), first, second]
    )
    gateway = Gateway(
        http,
        ingress,
        attempts=3,
        sleep=lambda delay: asyncio.sleep(0) if delay <= 2 else asyncio.Event().wait(),
        jitter=lambda: 0,
    )
    try:
        with pytest.raises(V2Error) as exc:
            await asyncio.wait_for(gateway.run(), 2)
        assert exc.value.business_code == 4014 and http.connects == 3
        assert (
            first.sent[0]["op"] == 2
            and first.sent[0]["d"]["intents"] == config["identity"].intents
        )
        assert second.sent[0]["op"] == 6 and second.sent[0]["d"]["seq"] == 2
        assert [e.payload for e in receiver.events if e.event_id == "outer"] == [
            event(),
            event(),
        ]
        assert (
            not gateway.online and first.closed and second.closed and not gateway.tasks
        )
    finally:
        await gateway.close()


@pytest.mark.parametrize("code", [4006, 4007, 4900, 4013])
async def test_gateway_close_policy(config, receiver, code):
    ingress = ShardIngress(receiver)
    first, second = FakeWS([HELLO, READY, code]), FakeWS([HELLO, READY, 4014])
    http = FakeGatewayHTTP(config["identity"], [first, second])
    gateway = Gateway(
        http, ingress, attempts=2, sleep=reconnect_sleep, jitter=lambda: 0
    )
    try:
        with pytest.raises(V2Error):
            await asyncio.wait_for(gateway.run(), 2)
        assert http.connects == (1 if code == 4013 else 2)
        if code != 4013:
            assert second.sent[0]["op"] == 2
    finally:
        await gateway.close()


class StepClock:
    def __init__(self):
        self.now = 0
        self.waits = asyncio.Queue()

    async def sleep(self, delay):
        future = asyncio.get_running_loop().create_future()
        self.waits.put_nowait((delay, future))
        await future

    async def tick(self):
        delay, future = await asyncio.wait_for(self.waits.get(), 1)
        self.now += delay
        future.set_result(None)


async def test_ack_deadline_and_reconnect_budget_with_virtual_clock(config, receiver):
    ingress = ShardIngress(receiver)
    clock = StepClock()
    ws = FakeWS([HELLO, READY])
    gateway = Gateway(
        FakeGatewayHTTP(config["identity"], [ws]),
        ingress,
        attempts=1,
        clock=lambda: clock.now,
        sleep=clock.sleep,
    )
    task = asyncio.create_task(gateway.run())
    try:
        await asyncio.wait_for(ws.idle.wait(), 1)
        assert gateway.online
        await clock.tick()
        await clock.tick()
        with pytest.raises(V2Error) as exc:
            await asyncio.wait_for(task, 1)
        assert (
            exc.value.code == "reconnect_exhausted"
            and gateway.last_error == "heartbeat_ack_timeout"
        )
        assert not gateway.online and ws.closed
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await gateway.close()


async def test_gateway_cancel_online_cleans_children(config, receiver):
    ingress = ShardIngress(receiver)
    ws = FakeWS([HELLO, READY])
    gateway = Gateway(
        FakeGatewayHTTP(config["identity"], [ws]), ingress, sleep=reconnect_sleep
    )
    task = asyncio.create_task(gateway.run())
    await asyncio.wait_for(ws.idle.wait(), 1)
    assert gateway.online
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await gateway.close()
    assert ws.closed and not gateway.tasks and not gateway.online


@pytest.mark.parametrize(
    "disconnect", [4009, {"op": 7}], ids=["close-4009", "opcode-7"]
)
async def test_documented_resume_then_invalid_session_identifies(
    config, receiver, disconnect, monkeypatch
):
    import qq_v2_sdk.transport.websocket as ws_mod

    debug_logs, warning_logs = [], []
    monkeypatch.setattr(
        ws_mod.logger, "debug", lambda msg, *a, **k: debug_logs.append(str(msg))
    )
    monkeypatch.setattr(
        ws_mod.logger, "warning", lambda msg, *a, **k: warning_logs.append(str(msg))
    )

    ingress = ShardIngress(receiver)
    first = FakeWS([HELLO, READY, event(), disconnect])
    resumed = FakeWS([HELLO, {"op": 0, "s": 3, "t": "RESUMED", "d": ""}, 4006])
    fresh = FakeWS([HELLO, READY, 4014])
    http = FakeGatewayHTTP(config["identity"], [first, resumed, fresh])
    gateway = Gateway(
        http,
        ingress,
        attempts=3,
        jitter=lambda: 0,
        sleep=lambda delay: asyncio.sleep(0) if delay <= 2 else asyncio.Event().wait(),
    )
    try:
        with pytest.raises(V2Error) as exc:
            await asyncio.wait_for(gateway.run(), 2)
        assert exc.value.business_code == 4014 and http.connects == 3
        assert [ws.sent[0]["op"] for ws in (first, resumed, fresh)] == [2, 6, 2]
        assert resumed.sent[0]["d"]["session_id"] == READY["d"]["session_id"]
        assert resumed.sent[0]["d"]["seq"] == event()["s"]
        assert (
            "session_id" not in fresh.sent[0]["d"] and "seq" not in fresh.sent[0]["d"]
        )
        assert any("close=4009" in m and "next=resume" in m for m in debug_logs)
        assert not any("close=4009" in m for m in warning_logs)
        assert any("close=4006" in m and "next=identify" in m for m in warning_logs)
        assert not gateway.online and not gateway.tasks
        assert all(ws.closed for ws in (first, resumed, fresh))
    finally:
        await gateway.close()


async def test_webhook_config_limits_concurrency_and_handler_timeout():
    receiver = BlockingReceiver()
    hook = Webhook(
        "app",
        "fixture-secret",
        receiver,
        clock=lambda: 1000,
        transport_config=TransportConfig(
            webhook_max_concurrency=1, handler_timeout=0.05
        ),
    )
    try:
        first = asyncio.create_task(hook.handle(signed(event(id="a"))))
        await asyncio.wait_for(receiver.started.wait(), 1)
        other = await hook.handle(signed(event(id="b")))
        assert other == ({"code": "callback_capacity"}, 503)
        assert await asyncio.wait_for(first, 1) == ({"code": "callback_timeout"}, 503)
        assert not hook.in_flight and not len(hook.replays.items)
    finally:
        receiver.release.set()
        await hook.aclose()


async def test_gateway_overflow_resumes_from_last_accepted_sequence(config):
    first, second = FakeWS([HELLO, READY, event()]), FakeWS([HELLO])
    http = FakeGatewayHTTP(config["identity"], [first, second])
    http.transport_config = TransportConfig(gateway_queue_size=1)
    started = asyncio.Event()
    seen = []

    class SlowReceiver:
        async def accept(self, envelope):
            seen.append(envelope.payload["s"])
            if seen[-1] == 2:
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return

    cursor = ShardIngress(SlowReceiver())
    gateway = Gateway(http, cursor, sleep=reconnect_sleep, jitter=lambda: 0)
    task = asyncio.create_task(gateway.run())
    try:
        await asyncio.wait_for(started.wait(), 2)
        first.frames.put_nowait(event(seq=3))
        first.frames.put_nowait(event(seq=4))
        await asyncio.wait_for(second.idle.wait(), 2)
        assert gateway.last_error == "gateway_queue_full"
        assert first.closed and seen == [1, 2] and cursor.last_sequence == 1
        assert second.sent[0]["op"] == 6 and second.sent[0]["d"]["seq"] == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await gateway.close()


async def test_invalid_session_during_ready_cannot_restore_revoked_session(config):
    first = FakeWS([HELLO, READY, {"op": 9, "d": False}])
    second = FakeWS([HELLO])
    http = FakeGatewayHTTP(config["identity"], [first, second])

    class Receiver:
        async def accept(self, envelope):
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                return

    cursor = ShardIngress(Receiver())
    gateway = Gateway(http, cursor, sleep=reconnect_sleep, jitter=lambda: 0)
    task = asyncio.create_task(gateway.run())
    try:
        await asyncio.wait_for(second.idle.wait(), 2)
        assert second.sent[0]["op"] == 2
        assert cursor.last_sequence is None and gateway.session_id is None
        assert gateway.last_failure["business_code"] == 4009
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("code", [4014, 4009])
async def test_gateway_prioritizes_only_fatal_closes_over_callback_errors(config, code):
    class Receiver:
        async def accept(self, envelope):
            await asyncio.sleep(0)
            raise RuntimeError("primary failed")

    http = FakeGatewayHTTP(config["identity"], [FakeWS([HELLO, READY, code])])
    gateway = Gateway(http, ShardIngress(Receiver()), attempts=1)
    if code == 4014:
        with pytest.raises(V2Error) as closed:
            await gateway.run()
        assert closed.value.business_code == code
    else:
        with pytest.raises(RuntimeError, match="primary failed"):
            await gateway.run()


@pytest.mark.parametrize("resumable", [True, False])
async def test_op9_resume_or_identify(config, resumable):
    class Receiver:
        async def accept(self, envelope):
            pass

    cursor = ShardIngress(Receiver())
    first = FakeWS([HELLO, READY])
    second = FakeWS([HELLO, READY, 4014])
    http = FakeGatewayHTTP(config["identity"], [first, second])
    gateway = Gateway(
        http,
        cursor,
        attempts=2,
        sleep=reconnect_sleep,
        jitter=lambda: 0,
    )
    task = asyncio.create_task(gateway.run())
    try:
        for _ in range(200):
            if gateway.online and cursor.last_sequence == 1:
                break
            await asyncio.sleep(0.01)
        assert gateway.online and cursor.last_sequence == 1
        first.frames.put_nowait({"op": 9, "d": resumable})
        for _ in range(200):
            if second.sent:
                break
            await asyncio.sleep(0.01)
        assert second.sent[0]["op"] == (6 if resumable else 2)
        if resumable:
            assert second.sent[0]["d"]["session_id"] == READY["d"]["session_id"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await gateway.close()


async def test_unsigned_challenge_is_not_a_dispatch_signing_oracle(receiver):
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    nonce = json.dumps(event(), separators=(",", ":"))
    try:
        request = Callback(
            {"op": 13, "d": {"plain_token": nonce, "event_ts": "1000"}},
            {"X-Bot-Appid": "app"},
        )
        body, status = await hook.handle(request)
        assert status == 400 and "signature" not in body
        assert not hook.online and len(receiver.events) == 0
    finally:
        await hook.aclose()


async def test_webhook_stream_limit_and_deep_json_rejected(receiver):
    hook = Webhook("app", "fixture-secret", receiver, clock=lambda: 1000)
    try:
        too_large = Callback({}, {"X-Bot-Appid": "app"}, raw=b"x" * (1024 * 1024 + 1))
        assert (await hook.handle(too_large))[1] == 413
        deep = Callback({}, {"X-Bot-Appid": "app"}, raw=b"[" * 2000 + b"]" * 2000)
        assert (await hook.handle(deep))[1] == 400
        assert not hook.online and len(receiver.events) == 0
    finally:
        await hook.aclose()
