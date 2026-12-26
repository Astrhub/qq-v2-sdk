import asyncio
from urllib.parse import urlsplit

import pytest

from qq_v2_sdk import Client, HTTPTransport, RequestSpec, RobotKey, TransportIdentity
from qq_v2_sdk.errors import V2Error
from qq_v2_sdk.transport.shards import GatewayGroup, IdentifyBudget, ShardIngress
from qq_v2_sdk.transport.websocket import Gateway


class FakeResponse:
    def __init__(self, status, body, *, entered=None, release=None):
        self.status = status
        self.headers = {}
        self.content = self
        self._body = body
        self._entered = entered
        self._release = release

    async def __aenter__(self):
        if self._entered is not None:
            self._entered.set()
            await self._release.wait()
        return self

    async def __aexit__(self, *_):
        return False

    async def iter_chunked(self, _size):
        yield self._body


class FakeSession:
    def __init__(self, item_responses=((200, b'{"ok": true}'),), item_gate=None):
        self.calls = []
        self.closed = False
        self.item_responses = list(item_responses)
        self.item_calls = 0
        self.item_gate = item_gate

    def request(self, method, url, **kwargs):
        path = urlsplit(url).path
        self.calls.append((method, path, kwargs))
        if path == "/app/getAppAccessToken":
            return FakeResponse(
                200, b'{"access_token": "fixture-token", "expires_in": 7200}'
            )
        response = self.item_responses[
            min(self.item_calls, len(self.item_responses) - 1)
        ]
        self.item_calls += 1
        entered, release = (
            self.item_gate if self.item_gate is not None else (None, None)
        )
        self.item_gate = None
        return FakeResponse(response[0], response[1], entered=entered, release=release)

    async def close(self):
        self.closed = True


class Receiver:
    async def accept(self, _envelope):
        return None


def make_transport(session=None, **kwargs):
    identity = TransportIdentity(RobotKey("fixture-app"))
    return HTTPTransport(
        identity,
        "fixture-secret",
        session_factory=(lambda: session) if session is not None else None,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_http_diagnostics_counts_activity_and_never_calls_session():
    entered, release = asyncio.Event(), asyncio.Event()
    session = FakeSession(
        item_responses=((503, b"temporary"), (200, b'{"ok": true}')),
        item_gate=(entered, release),
    )

    async def sleep(_delay):
        return None

    http = make_transport(session, sleep=sleep)
    task = asyncio.create_task(http.request(RequestSpec("production", "GET", "/items")))
    await entered.wait()
    calls_before = len(session.calls)
    active = http.diagnostics()
    assert active.active_requests == 1
    assert active.upload_tasks == 0
    assert active.request_count == 1
    assert active.token_cached
    assert not active.token_refreshing
    assert len(session.calls) == calls_before

    release.set()
    assert (await task).data == {"ok": True}
    complete = http.diagnostics()
    assert (
        complete.active_requests == 0
        and complete.request_count == 1
        and complete.retry_count == 1
        and complete.token_refresh_count == 1
    )
    assert complete.last_error is not None
    assert complete.last_error.code is not None
    await http.close()
    assert http.diagnostics().closed


@pytest.mark.asyncio
async def test_http_diagnostics_reports_provider_refresh_and_redacts_error():
    entered, release = asyncio.Event(), asyncio.Event()

    async def provider(*, rejected=None):
        assert rejected is None
        entered.set()
        await release.wait()
        return "fixture-token"

    http = make_transport(token_provider=provider)
    refreshing = asyncio.create_task(http.token())
    await entered.wait()
    snapshot = http.diagnostics()
    assert snapshot.token_refreshing and snapshot.token_refresh_count == 1
    release.set()
    assert await refreshing == "fixture-token"
    assert not http.diagnostics().token_refreshing

    error = V2Error(
        "fixture_error",
        "body fixture-secret openid-value must not be copied",
        status=400,
        http_status=400,
        business_code=4001,
        trace_id="trace-safe",
        operation_id="operation-safe",
        details={"message": "fixture-secret", "openid": "openid-value"},
    )
    http._remember_failure(error)
    failure = http.diagnostics().last_error
    assert failure is not None
    assert (
        failure.code == "fixture_error"
        and failure.status == 400
        and failure.http_status == 400
        and failure.business_code == 4001
        and failure.phase == "not_sent"
        and failure.trace_id == "trace-safe"
        and failure.operation_id == "operation-safe"
    )
    rendered = repr(failure)
    assert all(
        value not in rendered
        for value in ("body fixture", "fixture-secret", "openid-value")
    )
    await http.close()


@pytest.mark.asyncio
async def test_client_diagnostics_is_valid_before_setup_and_after_close():
    client = Client("fixture-app", "fixture-secret", shard_mode="manual")
    client.http._factory = lambda: (_ for _ in ()).throw(AssertionError("network call"))

    before = client.diagnostics()
    assert not before.closed and not before.ready
    assert before.gateway.state == "idle"
    assert before.gateway.shards == ()
    assert before.gateway.connected == 0
    assert before.gateway.heartbeat_ack_age is None

    await client.close()
    after = client.diagnostics()
    assert after.closed and after.http.closed
    assert after.gateway.shards == ()


def make_gateway(now, shard):
    http = make_transport()
    gateway = Gateway(
        http,
        ShardIngress(Receiver()),
        clock=lambda: now[0],
        shard=shard,
    )
    return http, gateway


def test_gateway_diagnostics_reports_ack_age_and_safe_failure():
    now = [100.0]
    http, gateway = make_gateway(now, (0, 2))
    gateway.state = "online"
    gateway.connected = True
    gateway.session_id = "session-secret"
    gateway.attempts = 3
    gateway.last_ack = 95.0
    gateway._last_ack_at = 95.0
    gateway.last_failure = V2Error(
        "gateway_io_failure",
        "gateway message fixture-secret openid-value",
        status=503,
        http_status=502,
        business_code=4009,
        trace_id="trace-safe",
        operation_id="operation-safe",
        details={"openid": "openid-value"},
    ).as_dict()
    http._factory = lambda: (_ for _ in ()).throw(AssertionError("network call"))

    snapshot = gateway.diagnostics()
    assert snapshot.online and snapshot.connected
    assert snapshot.shard == (0, 2)
    assert snapshot.session_id_present
    assert snapshot.attempts == 3
    assert snapshot.heartbeat_ack_age == 5.0
    assert snapshot.last_failure is not None
    assert snapshot.last_failure.http_status == 502
    rendered = repr(snapshot)
    assert all(
        value not in rendered
        for value in ("session-secret", "fixture-secret", "openid-value")
    )
    with pytest.raises(AttributeError):
        snapshot.state = "changed"


def test_gateway_group_diagnostics_aggregates_shards_and_handles_empty_group():
    now = [100.0]
    http, first = make_gateway(now, (0, 2))
    _, second = make_gateway(now, (1, 2))
    first.state = "online"
    first.connected = True
    first.session_id = "session-one"
    first.attempts = 2
    first.last_ack = 95.0
    first._last_ack_at = 95.0
    second.state = "backoff"
    second.connected = False
    second.attempts = 4
    second.last_ack = 80.0
    second._last_ack_at = 80.0
    second.last_failure = V2Error(
        "gateway_closed",
        "sensitive failure message",
        status=503,
        business_code=4009,
        details={"openid": "openid-value"},
    ).as_dict()
    group = GatewayGroup(http, Receiver(), IdentifyBudget(clock=lambda: now[0]))
    group.gateways = [first, second]
    group._state = "connecting"
    calls_before = len(getattr(http, "calls", ()))

    snapshot = group.diagnostics()
    assert snapshot.state == "degraded"
    assert not snapshot.online and snapshot.connected == 1
    assert snapshot.shard is None
    assert snapshot.session_id_present
    assert snapshot.attempts == 6
    assert snapshot.heartbeat_ack_age == 20.0
    assert len(snapshot.shards) == 2
    assert [item.shard for item in snapshot.shards] == [(0, 2), (1, 2)]
    assert snapshot.last_failure is not None
    assert "sensitive failure message" not in repr(snapshot)
    assert len(getattr(http, "calls", ())) == calls_before

    empty = GatewayGroup(http, Receiver(), IdentifyBudget(clock=lambda: now[0]))
    empty_snapshot = empty.diagnostics()
    assert (
        empty_snapshot.state == "idle"
        and not empty_snapshot.online
        and empty_snapshot.connected == 0
        and empty_snapshot.shards == ()
        and empty_snapshot.heartbeat_ack_age is None
    )
