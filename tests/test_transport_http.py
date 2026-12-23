import asyncio
import base64
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import aiohttp
import pytest
from aiohttp import web

from qq_v2_sdk import QQAPI, V2Error
from qq_v2_sdk.protocol import RequestSpec
from qq_v2_sdk.transport.config import TransportConfig
from qq_v2_sdk.transport.http import HTTPTransport, retry_delay


class MappedSession:
    """Explicit fixture: preserve the driver but route fixed QQ URLs to local mock I/O."""

    def __init__(self, base):
        self.base = base
        self.inner = aiohttp.ClientSession()
        self.calls = []

    @property
    def closed(self):
        return self.inner.closed

    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        assert parsed.scheme == "https" and parsed.hostname in {
            "api.bot.qq.com",
            "q.qq.com",
        }
        assert (
            parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
        )
        self.calls.append((method, url, kwargs))
        return self.inner.request(
            method,
            self.base + parsed.path + ("?" + parsed.query if parsed.query else ""),
            **kwargs,
        )

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)

    async def close(self):
        await self.inner.close()


@asynccontextmanager
async def upstream(handler):
    app = web.Application(client_max_size=9 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    finally:
        await runner.cleanup()


def spec(config, method="GET", path="/items", **kwargs):
    return RequestSpec(config["identity"].robot.environment, method, path, **kwargs)


def test_retry_delay_limits_explicit_and_default_delays():
    assert retry_delay(None, 4) == 4
    assert retry_delay(None, 5) is None
    assert retry_delay("bad", 5) is None
    assert retry_delay("5", 5) == 5
    assert retry_delay("Thu, 01 Jan 1970 00:00:06 GMT", 0, wall=lambda: 0) is None


async def test_real_http_query_multipart_empty_array_and_errors(config):
    received = []

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            assert (await request.json())["clientSecret"] == config["secret"]
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": "7200"}
            )
        assert request.headers["Authorization"] == "QQBot fixture-token"
        received.append(request.path)
        if request.path == "/items":
            assert (
                request.query.getall("ids") == ["a", "b"]
                and request.query["cursor"] == "a+b"
            )
            return web.json_response(
                [{"id": "real-fixture-result"}], headers={"X-Tps-Trace-Id": "trace"}
            )
        if request.path == "/upload":
            form = await request.post()
            assert form["file"].file.read() == b"bytes" and form["value"] == "x"
            return web.Response(status=204)
        return web.json_response(
            {"code": 40093001, "message": config["secret"]},
            status=400,
            headers={"X-Tps-Trace-Id": "trace", "Retry-After": "3"},
        )

    async with upstream(handler) as base:
        session = MappedSession(base)
        http = HTTPTransport(
            config["identity"], config["secret"], session_factory=lambda: session
        )
        try:
            result = await http.request(
                spec(config, params={"ids": ["a", "b"], "cursor": "a+b"})
            )
            assert (
                result.data == [{"id": "real-fixture-result"}]
                and result.trace_id == "trace"
            )
            assert (
                await http.request(
                    spec(
                        config,
                        "POST",
                        "/upload",
                        multipart={"file": b"bytes", "value": "x"},
                    )
                )
            ).data is None
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "POST", "/error"))
            assert exc.value.business_code == 40093001 and exc.value.phase == "rejected"
            assert exc.value.retry_after == "3" and config["secret"] not in str(
                exc.value
            )
            assert all(not call[2]["allow_redirects"] for call in session.calls)
        finally:
            await http.close()
        assert session.closed and http._token == http._secret == ""


@pytest.mark.parametrize(
    "status,method,expected,phase",
    [
        (401, "POST", 2, "rejected"),
        (429, "GET", 3, "rejected"),
        (503, "GET", 3, "result_unknown"),
        (503, "POST", 1, "result_unknown"),
        (429, "POST", 1, "rejected"),
        (302, "POST", 1, "rejected"),
    ],
)
async def test_retry_limits_and_write_disposition(
    config, status, method, expected, phase
):
    counts = {"token": 0, "api": 0}
    delays = []

    async def sleep(delay):
        delays.append(delay)

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            counts["token"] += 1
            return web.json_response(
                {"access_token": f"token-{counts['token']}", "expires_in": 7200}
            )
        counts["api"] += 1
        return web.Response(
            status=status,
            headers={"Retry-After": "1", "Location": "https://evil.invalid/"},
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            sleep=sleep,
        )
        try:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, method))
            assert exc.value.phase == phase
            assert counts["api"] == expected and counts["token"] == (
                2 if status == 401 else 1
            )
            if status == 429 and method == "GET":
                assert delays == [1, 1]
        finally:
            await http.close()


async def test_single_flight_expiry_cancellation_and_rotation(config):
    now = [0]
    entered, release = asyncio.Event(), asyncio.Event()
    count = 0
    valid = [True]

    def guard():
        if not valid[0]:
            raise V2Error("stale_generation", "fixture revoked")

    async def handler(request):
        nonlocal count
        count += 1
        entered.set()
        await release.wait()
        return web.json_response({"access_token": f"token-{count}", "expires_in": 100})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            guard=guard,
            session_factory=lambda: MappedSession(base),
            clock=lambda: now[0],
        )
        try:
            first = asyncio.create_task(http.token())
            await entered.wait()
            second = asyncio.create_task(http.token())
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            release.set()
            assert await second == "token-1" and count == 1
            assert (
                len(set(await asyncio.gather(*(http.token() for _ in range(20))))) == 1
            )
            now[0] = 90
            assert await http.token() == "token-2" and count == 2
            valid[0] = False
            with pytest.raises(V2Error) as exc:
                await http.token()
            assert exc.value.code == "stale_generation"
        finally:
            await http.close()


async def test_unknown_write_timeout_is_not_replayed(config):
    received, finish = asyncio.Event(), asyncio.Event()
    count = 0

    async def handler(request):
        nonlocal count
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "t", "expires_in": 7200})
        count += 1
        received.set()
        await finish.wait()
        return web.json_response({"id": "already-sent"})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            timeout=0.05,
        )
        try:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "POST"))
            assert (
                received.is_set() and count == 1 and exc.value.phase == "result_unknown"
            )
        finally:
            finish.set()
            await http.close()


async def test_stop_cancels_pending_refresh_and_closes_session(config):
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        entered.set()
        await release.wait()
        return web.json_response(
            {"access_token": "must-not-survive", "expires_in": 7200}
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        task = asyncio.create_task(http.request(spec(config)))
        await entered.wait()
        await http.close()
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        assert (
            http.session.closed
            and http._refresh is None
            and task.done()
            and not http._active
        )
        assert not http._token


async def test_body_trace_id_err_code_public_rate_limit_and_once_retry(
    config, monkeypatch
):
    import qq_v2_sdk.transport.http as http_mod

    warnings = []
    monkeypatch.setattr(
        http_mod.logger, "warning", lambda msg, *a, **k: warnings.append(str(msg))
    )
    step = [0]

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "token-fixture-123", "expires_in": 7200}
            )
        step[0] += 1
        if step[0] == 1:
            return web.json_response({"id": "ok-1", "trace_id": "body-trace-ok"})
        if step[0] == 2:
            return web.json_response(
                {"err_code": 11252, "trace_id": "once-retry-1"}, status=400
            )
        if step[0] == 3:
            return web.json_response(
                {"id": "ok-after-once-retry", "trace_id": "once-retry-2"}
            )
        if step[0] in (4, 5):
            return web.json_response(
                {"code": 11281, "trace_id": f"twice-fail-{step[0]}"}, status=400
            )
        return web.json_response(
            {"err_code": 20028, "trace_id": "rate-trace-1"}, status=200
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            sleep=lambda _: asyncio.sleep(0),
        )
        try:
            res1 = await http.request(spec(config, "GET"))
            assert res1.trace_id == "body-trace-ok"

            res2 = await http.request(spec(config, "GET"))
            assert (
                res2.data["id"] == "ok-after-once-retry"
                and res2.trace_id == "once-retry-2"
            )
            assert step[0] == 3

            with pytest.raises(V2Error) as once_exhausted:
                await http.request(spec(config, "GET"))
            assert once_exhausted.value.business_code == 11281
            assert once_exhausted.value.trace_id == "twice-fail-5"
            assert step[0] == 5
            assert any(
                "trace_id=twice-fail-5" in m and "business_code=11281" in m
                for m in warnings
            )

            with pytest.raises(V2Error) as rate_limited:
                await http.request(spec(config, "POST"))
            assert rate_limited.value.code == "qq_rate_limited"
            assert rate_limited.value.business_code == 20028
            assert rate_limited.value.trace_id == "rate-trace-1"
            assert any(
                "trace_id=rate-trace-1" in m and "business_code=20028" in m
                for m in warnings
            )
        finally:
            await http.close()


TUWEN_CARD = {
    "type": "tuwen",
    "content": {
        "title": "标题文字",
        "description": "说明文字",
        "url": "https://news.qq.com/a",
        "pic_url": "https://inews.gtimg.com/p.jpg",
    },
}


async def test_native_tuwen_card_is_sent_and_invalid_bodies_stay_offline(config):
    calls = []

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        assert request.path in ("/v2/groups/g/messages", "/v2/users/u/messages")
        calls.append(await request.json())
        return web.json_response({"id": "native-sent"})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        api = QQAPI(http)
        try:
            data = await api.post_group_message(
                "g", 8, card=TUWEN_CARD, keyboard={"id": "tpl"}
            )
            assert data["id"] == "native-sent"
            assert calls[-1] == {
                "msg_type": 8,
                "keyboard": {"id": "tpl"},
                "card": TUWEN_CARD,
            }
            private = await api.post_c2c_message("u", 8, card=TUWEN_CARD)
            assert (
                private["id"] == "native-sent" and calls[-1]["card"]["type"] == "tuwen"
            )
            with pytest.raises(V2Error) as mixed:
                await api.post_group_message("g", 8, content="x", card=TUWEN_CARD)
            assert mixed.value.code == "invalid_message"
            bad = {
                "type": "tuwen",
                "content": {**TUWEN_CARD["content"], "url": "http://news.qq.com/a"},
            }
            with pytest.raises(V2Error) as invalid_url:
                await api.post_c2c_message("u", 8, card=bad)
            assert invalid_url.value.code == "invalid_message"
            assert len(calls) == 2
        finally:
            await http.close()


@pytest.mark.filterwarnings("error::ResourceWarning")
async def test_direct_upload_encodes_once_within_slot_and_pending_limit(
    config, monkeypatch
):
    import json as json_module

    from qq_v2_sdk.media_types import _DirectFileBody

    original = json_module.dumps
    dumps = []

    def counting_dumps(value, *args, **kwargs):
        if isinstance(value, _DirectFileBody):
            dumps.append(True)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(json_module, "dumps", counting_dumps)
    entered, release = asyncio.Event(), asyncio.Event()
    auth, bodies = [], []
    tokens = 0

    async def handler(request):
        nonlocal tokens
        if request.path == "/app/getAppAccessToken":
            tokens += 1
            return web.json_response(
                {"access_token": f"token-{tokens}", "expires_in": 7200}
            )
        auth.append(request.headers["Authorization"])
        if request.path == "/items":
            entered.set()
            await release.wait()
            return web.json_response({"ok": True})
        bodies.append(await request.read())
        if len(bodies) == 1:
            return web.json_response({"message": "unauthorized"}, status=401)
        return web.json_response({"file_info": "fixture-file", "ttl": 0})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            transport_config=TransportConfig(
                max_concurrency=1, connector_limit=2, max_pending=2
            ),
        )
        api = QQAPI(http)
        try:
            assert (await http.token()) == "token-1"
            get_task = asyncio.create_task(http.request(spec(config)))
            await asyncio.wait_for(entered.wait(), 5)
            upload = asyncio.create_task(
                api.post_group_file(
                    "g", 4, file_name="big.bin", file_data=b"x" * (5 * 1024 * 1024)
                )
            )
            await asyncio.sleep(0)
            with pytest.raises(V2Error) as capacity:
                await api.post_c2c_file("u", 4, file_name="s.bin", file_data=b"s")
            assert capacity.value.code == "request_capacity"
            assert dumps == []
            release.set()
            assert (await asyncio.wait_for(get_task, 5)).data == {"ok": True}
            assert await asyncio.wait_for(upload, 10) == {
                "file_info": "fixture-file",
                "ttl": 0,
            }
            assert auth == ["QQBot token-1", "QQBot token-1", "QQBot token-2"]
            assert len(bodies) == 2 and bodies[0] == bodies[1]
            assert len(dumps) == 1
        finally:
            release.set()
            await http.close()


@pytest.mark.filterwarnings("error::ResourceWarning")
async def test_direct_media_upload_allows_base64_payload_within_limit(config):
    payload = bytes(range(256)) * 20480
    uploaded = []

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        assert request.content_type == "application/json"
        body = await request.json()
        assert body["file_type"] == 4
        assert body["file_name"] == "fixture.bin"
        assert body["srv_send_msg"] is False
        assert base64.b64decode(body["file_data"]) == payload
        uploaded.append(request.path)
        return web.json_response({"file_info": "fixture-file", "ttl": 0})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        api = QQAPI(http)
        try:
            group = await api.post_group_file(
                "g", 4, file_name="fixture.bin", file_data=payload
            )
            c2c = await api.post_c2c_file(
                "u", 4, file_name="fixture.bin", file_data=payload
            )
            assert uploaded == ["/v2/groups/g/files", "/v2/users/u/files"]
            assert group == c2c == {"file_info": "fixture-file", "ttl": 0}
            assert len(http.session.calls) == 3 and len(uploaded) == 2
        finally:
            await http.close()


async def test_oversized_json_rejected_before_token_or_request(config):

    def forbidden_session():
        raise AssertionError("oversized JSON must be rejected before opening a session")

    http = HTTPTransport(
        config["identity"],
        config["secret"],
        session_factory=forbidden_session,
    )
    cases = [
        ("/items", {"blob": "x" * (1024 * 1024 + 1)}),
        ("/v2/groups/g/files", {"file_data": "A" * (2 * 1024 * 1024)}),
        (
            "/v2/users/u/files",
            {
                "file_type": 4,
                "srv_send_msg": False,
                "file_name": "big.bin",
                "file_data": "A" * (7 * 1024 * 1024),
            },
        ),
    ]
    try:
        for path, body in cases:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "POST", path, json_body=body))
            assert exc.value.code == "invalid_request"
            assert exc.value.phase == "not_sent"
        api = QQAPI(http)
        oversized = b"x" * (5 * 1024 * 1024 + 1)
        for upload, target in (
            (api.post_group_file, "g"),
            (api.post_c2c_file, "u"),
        ):
            with pytest.raises(V2Error) as exc:
                await upload(target, 4, file_name="big.bin", file_data=oversized)
            assert exc.value.code == "invalid_media_input"
        assert http.session is None and http._refresh is None
    finally:
        await http.close()


def test_transport_config_rejects_invalid_values():
    with pytest.raises(ValueError):
        TransportConfig(max_concurrency=True)
    with pytest.raises(ValueError):
        TransportConfig(connector_limit=6)
    with pytest.raises(ValueError):
        TransportConfig(max_concurrency=4, max_pending=2)
    with pytest.raises(ValueError):
        TransportConfig(body_timeout=float("nan"))
    with pytest.raises(ValueError):
        TransportConfig(handler_timeout=-1)
    assert TransportConfig().max_pending == 32


async def test_http_transport_applies_configured_concurrency(config):
    entered = asyncio.Event()
    release = asyncio.Event()
    running, peak = 0, 0

    async def handler(request):
        nonlocal running, peak
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "t", "expires_in": 7200})
        running += 1
        peak = max(peak, running)
        entered.set()
        await release.wait()
        running -= 1
        return web.json_response({"id": "ok"})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            transport_config=TransportConfig(
                max_concurrency=1, connector_limit=2, max_pending=2
            ),
        )
        try:
            tasks = [
                asyncio.create_task(http.request(spec(config, "GET", "/items")))
                for _ in range(2)
            ]
            await asyncio.wait_for(entered.wait(), 1)
            with pytest.raises(V2Error) as error:
                await http.request(spec(config, "GET", "/items"))
            assert error.value.code == "request_capacity"
            release.set()
            await asyncio.gather(*tasks)
            assert peak == 1
        finally:
            release.set()
            await http.close()


@pytest.mark.parametrize(
    "value",
    ["socks5://127.0.0.1:1080", "http://", "http://127.0.0.1:65536"],
)
def test_transport_config_rejects_invalid_proxy(value):
    with pytest.raises(ValueError):
        TransportConfig(proxy=value)


def test_transport_config_hides_proxy_from_repr():
    config = TransportConfig(proxy="http://127.0.0.1:8080")
    assert config.proxy == "http://127.0.0.1:8080"
    assert TransportConfig().proxy is None
    assert "proxy" not in repr(config)


@pytest.fixture
async def refused_proxy():
    seen = []

    async def reject(reader, writer):
        try:
            seen.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(reject, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", seen
    finally:
        server.close()
        await server.wait_closed()


async def test_proxy_used_by_http_and_upload_sessions(config, refused_proxy):
    proxy, seen = refused_proxy
    http = HTTPTransport(
        config["identity"],
        config["secret"],
        transport_config=TransportConfig(proxy=proxy),
        timeout=2,
    )
    http.start()
    main = http.session
    upload = http._get_upload_session()
    try:
        for session in (main, upload):
            with pytest.raises(aiohttp.ClientHttpProxyError):
                await asyncio.wait_for(session.get("https://127.0.0.1:1/"), 5)
        assert len(seen) == 2
        assert all(line.startswith(b"CONNECT 127.0.0.1:1 ") for line in seen)
        assert upload is not main
    finally:
        await http.close()
    assert main.closed and upload.closed


async def test_close_closes_upload_session_when_main_close_raises(config):
    class FailingClose(MappedSession):
        async def close(self):
            raise RuntimeError("main close failed")

    def build_session():
        return FailingClose("http://127.0.0.1:1")

    http = HTTPTransport(
        config["identity"],
        config["secret"],
        session_factory=build_session,
    )
    http.start()
    main = http.session
    upload = http._get_upload_session()
    try:
        with pytest.raises(RuntimeError, match="main close failed"):
            await http.close()
        assert upload.closed
        assert not main.closed
    finally:
        await main.inner.close()


async def test_close_cancels_presigned_part_upload(config):
    entered = asyncio.Event()
    finished = asyncio.Event()

    async def proxy(reader, writer):
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            assert header.startswith(b"CONNECT ")
            entered.set()
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "t", "expires_in": 7200})
        return web.json_response(
            {
                "upload_id": "up",
                "block_size": "4",
                "parts": [
                    {
                        "index": 1,
                        "block_size": "4",
                        "presigned_url": f"https://127.0.0.1:{port}/part",
                    }
                ],
            }
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            transport_config=TransportConfig(proxy=f"http://127.0.0.1:{port}"),
        )
        try:
            handle = await QQAPI(http).begin_upload("group", "g", b"data")
            part = asyncio.create_task(handle.put_part(1))
            await asyncio.wait_for(entered.wait(), 5)
            await http.close()
            assert part.cancelled()
            await asyncio.wait_for(finished.wait(), 2)
            with pytest.raises(asyncio.CancelledError):
                await part
            assert (
                handle.closed
                and not handle.put_done
                and not http._upload_tasks
                and not http._active
            )
        finally:
            await http.close()
            server.close()
            await server.wait_closed()


@pytest.mark.parametrize(
    "body,phase",
    [
        (b"<html>ambiguous</html>", "result_unknown"),
        (b'{"code":40093002}', "rejected"),
        (b'{"code":"never-echo-this-credential"}', "result_unknown"),
        (b"x" * (1024 * 1024 + 1), "result_unknown"),
    ],
)
async def test_write_200_invalid_body_is_not_success_or_replayed(config, body, phase):
    count = 0

    async def handler(request):
        nonlocal count
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        count += 1
        return web.Response(body=body)

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        try:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "POST"))
            assert exc.value.phase == phase and count == 1
            assert exc.value.http_status == 200
            assert "never-echo" not in str(exc.value.as_dict())
        finally:
            await http.close()


async def test_long_retry_after_is_not_ignored(config):
    count = 0

    async def handler(request):
        nonlocal count
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        count += 1
        return web.Response(status=429, headers={"Retry-After": "120"})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        try:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config))
            assert exc.value.retry_after == "120" and count == 1
        finally:
            await http.close()


async def test_rotation_during_refresh_never_publishes_old_token(config):
    entered, release = asyncio.Event(), asyncio.Event()
    valid = [True]

    def guard():
        if not valid[0]:
            raise V2Error("stale_generation", "fixture rotation")

    async def handler(request):
        entered.set()
        await release.wait()
        return web.json_response(
            {"access_token": "old-generation-token", "expires_in": 7200}
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            guard=guard,
            session_factory=lambda: MappedSession(base),
        )
        pending = asyncio.create_task(http.token())
        try:
            await asyncio.wait_for(entered.wait(), 1)
            valid[0] = False
            release.set()
            with pytest.raises(V2Error) as exc:
                await pending
            assert exc.value.code == "stale_generation" and not http._token
        finally:
            release.set()
            await http.close()


async def test_http_close_survives_repeated_caller_cancellation(config):
    entered, release, finished = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    class Session:
        closed = False
        calls = 0

        async def close(self):
            self.calls += 1
            entered.set()
            await release.wait()
            self.closed = True
            finished.set()

    session = Session()
    http = HTTPTransport(
        config["identity"],
        config["secret"],
        session_factory=lambda: session,
    )
    http.start()
    first = asyncio.create_task(http.close())
    await entered.wait()
    try:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(http.close())
        await asyncio.sleep(0)
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        release.set()
        await asyncio.wait_for(finished.wait(), 1)
        await http.close()
        assert session.closed and session.calls == 1 and http._closing.done()
        assert not http._secret and not http._token and http._refresh is None
    finally:
        release.set()
        await http.close()
