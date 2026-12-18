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
        (200, 999999, "/v2/groups/g/messages", APIError),
        (200, 40034128, "/v2/groups/g/messages", PassiveReplyError),
        (200, 40034005, "/v2/groups/g/messages", PassiveReplyError),
        (400, 40034128, "/v2/groups/g/messages", PassiveReplyError),
        (200, 50002, "/v2/users/u/stream_messages", RateLimitError),
        (200, 50002, "/v2/users/u/messages", APIError),
    ],
)
def test_decode_response_error_categories(status, code, path, expected):
    error = _decode_error(status, code, path)
    assert type(error) is expected
    assert error.business_code == code and error.http_status == status
    assert isinstance(error, V2Error)
    if code == 40034005:
        assert error.code == "qq_api_error" and error.status == 502
    if code == 40034128:
        assert error.code == "passive_quota_exhausted" and error.status == 429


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
        return web.json_response({"err_code": 999999}, status=401)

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
