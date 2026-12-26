import json

import pytest
from aiohttp import web
from test_transport_http import MappedSession, spec, upstream

from qq_v2_sdk import (
    QQAPI,
    APIError,
    AuthError,
    BadRequestError,
    ForbiddenError,
    HTTPTransport,
    NotFoundError,
    PassiveReplyError,
    RateLimitError,
    ServerError,
    V2Error,
    ValidationError,
    WakeupError,
    decode_response,
)


def _decode_error(status, code, path="/v2/groups/g/messages"):
    with pytest.raises(V2Error) as exc:
        decode_response(status, json.dumps({"err_code": code}).encode(), {}, path=path)
    return exc.value


@pytest.mark.parametrize(
    "status,code,path,expected",
    [
        (401, None, "/v2/groups/g/messages", AuthError),
        (403, None, "/v2/groups/g/messages", ForbiddenError),
        (404, None, "/v2/groups/g/messages", NotFoundError),
        (400, None, "/v2/groups/g/messages", BadRequestError),
        (429, None, "/v2/groups/g/messages", RateLimitError),
        (503, None, "/v2/groups/g/messages", ServerError),
        (200, 40011027, "/v2/groups/g/messages", AuthError),
        (200, 50000000, "/v2/groups/g/messages", ServerError),
        (200, 59999999, "/v2/groups/g/messages", ServerError),
        (200, 999999, "/v2/groups/g/messages", APIError),
        (200, 40034128, "/v2/groups/g/messages", PassiveReplyError),
        (200, 40034005, "/v2/groups/g/messages", PassiveReplyError),
        (200, 40034024, "/v2/groups/g/messages", PassiveReplyError),
        (200, 40034105, "/v2/groups/g/messages", ForbiddenError),
        (400, 40034128, "/v2/groups/g/messages", PassiveReplyError),
        (200, 50002, "/v2/users/u/stream_messages", RateLimitError),
        (200, 50002, "/v2/users/u/messages", APIError),
    ],
)
def test_decode_response_error_categories(status, code, path, expected):
    error = _decode_error(status, code, path)
    assert type(error) is expected
    assert error.business_code == code and error.http_status == status
    if code is not None:
        assert error.phase == "rejected"
    assert isinstance(error, V2Error)
    if code == 40034005:
        assert error.code == "qq_api_error" and error.status == 502
    if code == 40034128:
        assert error.code == "passive_quota_exhausted" and error.status == 429


@pytest.mark.parametrize(
    "business_code,error_code,message",
    [
        (
            40034122,
            "wakeup_quota_exhausted",
            "QQ rejected the wakeup message because its quota is exhausted.",
        ),
        (40034123, "wakeup_unsupported", "QQ does not support wakeup messages."),
    ],
)
def test_decode_response_wakeup_errors_are_stable(business_code, error_code, message):
    with pytest.raises(WakeupError) as exc:
        decode_response(
            200,
            json.dumps(
                {"err_code": business_code, "message": "never-echo-this-body"}
            ).encode(),
            {},
            path="/v2/groups/g/messages",
        )

    error = exc.value
    assert type(error) is WakeupError
    assert (error.code, error.business_code, error.phase, error.http_status) == (
        error_code,
        business_code,
        "rejected",
        200,
    )
    assert str(error) == message
    assert "never-echo-this-body" not in str(error.as_dict())


@pytest.mark.parametrize(
    "refresh,expected,phase,code,api_calls",
    [
        (False, AuthError, "not_sent", "qq_api_error", 0),
        (True, RateLimitError, "rejected", "token_refresh_failed", 1),
    ],
)
async def test_token_failure_categories(
    config, refresh, expected, phase, code, api_calls
):
    state = {"token": 0, "api": 0}

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            state["token"] += 1
            if not refresh:
                return web.json_response(
                    {"err_code": 100016, "trace_id": "tok-1"},
                    status=400,
                )
            if state["token"] == 1:
                return web.json_response({"access_token": "t", "expires_in": 7200})
            return web.json_response(
                {"err_code": 100001},
                status=429,
                headers={"Retry-After": "7"},
            )
        state["api"] += 1
        return web.json_response(
            {"err_code": 40011027 if refresh else 999999}, status=401
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            max_attempts=1,
        )
        try:
            with pytest.raises(expected) as exc:
                await QQAPI(http).request("POST", "/x", operation_id="job")
            error = exc.value
            assert type(error) is expected
            assert error.phase == phase and error.code == code
            assert error.operation_id == "job"
            assert error.business_code == (100001 if refresh else 100016)
            assert state["api"] == api_calls
            if refresh:
                assert state["token"] == 2
                assert error.retry_after == "7"
                assert error.retry_after_seconds == 7
        finally:
            await http.close()


async def test_invalid_path_rejected_before_session_creation(config):
    def create_session():
        raise AssertionError("invalid path must be rejected before creating a session")

    http = HTTPTransport(
        config["identity"],
        config["secret"],
        session_factory=create_session,
        max_attempts=1,
    )
    try:
        with pytest.raises(ValidationError):
            await http.request(spec(config, "GET", "https://evil.example/x"))
        assert http.session is None
    finally:
        await http.close()


@pytest.mark.parametrize(
    "status,legacy_status",
    [(200, 502), (400, 400), (429, 429)],
)
def test_token_rate_limit_categories(status, legacy_status):
    error = _decode_error(status, 100001, "/app/getAppAccessToken")
    assert type(error) is RateLimitError
    assert error.business_code == 100001 and error.http_status == status
    assert (error.code, error.status) == (
        "qq_rate_limited" if status == 429 else "qq_api_error",
        legacy_status,
    )


def test_ordinary_endpoint_token_error_code():
    error = _decode_error(200, 100001)
    assert type(error) is APIError
    assert (error.code, error.status) == ("qq_api_error", 502)


async def test_invalid_upload_and_pagination_responses_are_api_errors(config):
    long_id = "x" * 513
    replies = {
        "/users/@me/guilds": [{"id": long_id}],
        "/guilds/g/members": [{"user": {"id": long_id}}],
        "/v2/groups/g/members": {"members": [], "next_cursor": "c" * 4097},
    }

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path.endswith("/upload_prepare"):
            group = request.path == "/v2/groups/g/upload_prepare"
            url = (
                "https://upload.example/item" if group else "http://upload.example/item"
            )
            part = {"index": 1, "block_size": "1", "presigned_url": url}
            return web.json_response(
                {
                    "upload_id": long_id if group else "ok",
                    "block_size": "1",
                    "parts": [part],
                }
            )
        return web.json_response(replies[request.path])

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        try:
            api = QQAPI(http)
            with pytest.raises(ValidationError):
                await api.me_guilds(guild_id=long_id)
            assert http.session is None
            for scene, code in (("group", "invalid_id"), ("c2c", "invalid_media_url")):
                with pytest.raises(APIError) as exc:
                    await api.begin_upload(scene, "g", b"x", operation_id="job")
                error = exc.value
                assert (error.code, error.status) == (code, 502)
                assert (error.phase, error.operation_id) == (
                    "result_unknown",
                    "job:prepare",
                )
            for pages, code in (
                (api.iter_me_guilds(), "invalid_id"),
                (api.iter_guild_members("g"), "invalid_id"),
                (api.iter_group_members("g"), "invalid_management_response"),
            ):
                with pytest.raises(APIError) as exc:
                    await anext(pages)
                assert (exc.value.code, exc.value.phase) == (code, "response_received")
        finally:
            await http.close()


async def test_access_token_business_rejection_refreshes_once(config):
    state = {"token": 0, "api": 0}

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            state["token"] += 1
            return web.json_response(
                {"access_token": f"token-{state['token']}", "expires_in": 7200}
            )
        state["api"] += 1
        if state["api"] == 1:
            return web.json_response({"err_code": 40011027}, status=401)
        return web.json_response({"ok": True})

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        try:
            result = await QQAPI(http).request("POST", "/v2/items")
            assert result.data == {"ok": True}
            assert state == {"token": 2, "api": 2}
        finally:
            await http.close()


async def test_server_business_errors_retry_reads_not_writes(config):
    state = {"token": 0, "get": 0, "post": 0}
    delays = []

    async def sleep(delay):
        delays.append(delay)

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            state["token"] += 1
            return web.json_response({"access_token": "token", "expires_in": 7200})
        if request.method == "GET":
            state["get"] += 1
            if state["get"] == 1:
                return web.json_response(
                    {"err_code": 50000000, "trace_id": "server-retry"}, status=500
                )
            return web.json_response({"ok": "read"})
        state["post"] += 1
        return web.json_response(
            {"err_code": 50000000, "trace_id": "write-no-replay"}, status=500
        )

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
            sleep=sleep,
        )
        try:
            read = await http.request(spec(config, "GET", "/items"))
            assert read.data == {"ok": "read"}
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "POST", "/items"))
            assert exc.value.business_code == 50000000
            assert exc.value.trace_id == "write-no-replay"
            assert exc.value.phase == "rejected"
            assert state == {"token": 1, "get": 2, "post": 1}
            assert delays == [0.25]
        finally:
            await http.close()


@pytest.mark.parametrize("response", [{}, {"err_code": 11242}])
async def test_read_429_and_legacy_business_errors_are_not_retried(config, response):
    calls = 0

    async def handler(request):
        nonlocal calls
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "token", "expires_in": 7200})
        calls += 1
        if response:
            return web.json_response(response, status=200)
        return web.Response(status=429)

    async with upstream(handler) as base:
        http = HTTPTransport(
            config["identity"],
            config["secret"],
            session_factory=lambda: MappedSession(base),
        )
        try:
            with pytest.raises(V2Error) as exc:
                await http.request(spec(config, "GET", "/items"))
            assert calls == 1
            assert exc.value.business_code == response.get("err_code")
        finally:
            await http.close()
