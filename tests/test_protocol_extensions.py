import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import QQAPI, SuggestPrompt, V2Error, ValidationError
from qq_v2_sdk.transport.http import HTTPTransport


def build_api(config, base):
    http = HTTPTransport(
        config["identity"],
        config["secret"],
        session_factory=lambda: MappedSession(base),
    )
    return http, QQAPI(http)


def forbidden_api(config):
    def forbidden_session():
        raise AssertionError("request must be rejected before opening a session")

    http = HTTPTransport(
        config["identity"], config["secret"], session_factory=forbidden_session
    )
    return http, QQAPI(http)


def assert_not_sent(exc):
    assert exc.value.code == "invalid_request" and exc.value.phase == "not_sent"


async def test_message_writes_respect_host_policy(config):
    class RestrictedAPI(QQAPI):
        async def _native_write(self, method, path, body, **kwargs):
            raise PermissionError("Host blocked the message")

    http, _ = forbidden_api(config)
    api = RestrictedAPI(http)
    try:
        for send, args in (
            (api.post_group_message, ("g",)),
            (api.post_c2c_message, ("u",)),
            (api.post_c2c_stream_message, ("u", "hi", 0)),
            (api.post_message, ("c",)),
            (api.post_keyboard_message, ("c",)),
            (api.post_dms, ("d",)),
        ):
            with pytest.raises(PermissionError, match="Host blocked"):
                await send(*args)
        with pytest.raises(PermissionError, match="Host blocked"):
            await api.post_message("c", file_image=b"img")
    finally:
        await http.close()


async def test_invalid_message_extensions_preserve_operation_id(config):
    http, api = forbidden_api(config)
    try:
        view = api.with_options(operation_id="default")
        for explicit in (None, "override"):
            with pytest.raises(V2Error) as exc:
                await view.post_group_message(
                    "g",
                    content="hi",
                    extra_body={"future": memoryview(b"data")},
                    operation_id=explicit,
                )
            assert_not_sent(exc)
            assert exc.value.operation_id == (explicit or "default")
    finally:
        await http.close()


async def test_invalid_guild_patch_preserves_operation_id(config):
    http, api = forbidden_api(config)
    try:
        view = api.with_options(operation_id="default")
        for explicit in (None, "override"):
            with pytest.raises(ValidationError) as exc:
                await view.patch_guild_message(
                    "c",
                    "m",
                    markdown={"future": memoryview(b"data")},
                    operation_id=explicit,
                )
            assert_not_sent(exc)
            assert exc.value.operation_id == (explicit or "default")
    finally:
        await http.close()


async def test_invalid_message_reference_fails_before_send(config):
    http, api = forbidden_api(config)
    try:
        with pytest.raises(V2Error) as exc:
            await api.post_group_message(
                "g",
                content="hi",
                message_reference={"field": memoryview(b"data")},
                operation_id="reply",
            )
        assert_not_sent(exc)
        assert exc.value.operation_id == "reply"
    finally:
        await http.close()


async def test_raw_request_unknown_post_and_business_error(config):
    body = {"echo": {"nested": [1, {"drop": None}], "extra": "kept"}, "big": 2**64 + 7}
    api_calls = 0

    async def handler(request):
        nonlocal api_calls
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": "7200"}
            )
        assert (request.method, request.path) == ("POST", "/v9/unknown/items")
        assert request.headers["Authorization"] == "QQBot fixture-token"
        assert request.headers["X-Union-Appid"] == config["identity"].robot.appid
        assert await request.json() == body
        api_calls += 1
        if api_calls == 2:
            return web.json_response(
                {"code": 40099, "trace_id": "op-trace"}, status=200
            )
        return web.json_response(
            body, status=202, headers={"X-Tps-Trace-Id": "raw-trace"}
        )

    async with upstream(handler) as base:
        http, api = build_api(config, base)
        view = api.with_options(operation_id="op-view")
        try:
            result = await view.request("POST", "/v9/unknown/items", json_body=body)
            assert (result.status, result.trace_id, result.data) == (
                202,
                "raw-trace",
                body,
            )
            assert type(result.data["big"]) is int and result.data["big"] == 2**64 + 7
            with pytest.raises(V2Error) as inherited:
                await view.request("POST", "/v9/unknown/items", json_body=body)
            assert inherited.value.business_code == 40099
            assert inherited.value.phase == "rejected"
            assert inherited.value.trace_id == "op-trace"
            assert inherited.value.operation_id == "op-view"
        finally:
            await http.close()


async def test_c2c_suggest_prompts_and_stream_completion_are_validated_and_sent(config):
    assert SuggestPrompt.__module__ == "qq_v2_sdk.types"
    received = []

    async def handler(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        received.append((request.path, await request.json()))
        return web.json_response({"id": "stream-id"})

    async with upstream(handler) as base:
        http, api = build_api(config, base)
        try:
            prompts = [{"text": "继续说"}, {"text": "总结一下"}]
            await api.post_c2c_message("u", content="正文", suggest_prompt=prompts)
            await api.post_c2c_stream_message(
                "u",
                "建议生成中",
                1,
                input_state=11,
                stream_msg_id="stream-id",
            )
            await api.post_c2c_stream_message(
                "u",
                "",
                1,
                input_state=20,
                stream_msg_id="stream-id",
                suggest_prompt=prompts,
            )
            with pytest.raises(ValidationError):
                await api.post_c2c_message(
                    "u", content="正文", suggest_prompt=[{"text": "x"}] * 4
                )
            for invalid in ([{"text": ""}], [{"text": "x" * 21}], [{"text": 1}]):
                with pytest.raises(ValidationError):
                    await api.post_c2c_message(
                        "u", content="正文", suggest_prompt=invalid
                    )
            with pytest.raises(ValidationError):
                await api.post_c2c_stream_message(
                    "u",
                    "",
                    1,
                    input_state=11,
                    stream_msg_id="stream-id",
                    suggest_prompt=prompts,
                )
            with pytest.raises(ValidationError):
                await api.post_group_message(
                    "g", content="正文", extra_body={"suggest_prompt": prompts}
                )
        finally:
            await http.close()

    assert received[0][0] == "/v2/users/u/messages"
    assert received[0][1]["suggest_prompt"] == prompts
    assert received[1][0] == "/v2/users/u/stream_messages"
    assert received[1][1]["input_state"] == 11
    assert received[1][1]["content_raw"] == "建议生成中"
    assert received[2][1]["input_state"] == 20
    assert received[2][1]["content_raw"] == ""
    assert received[2][1]["suggest_prompt"] == prompts


async def test_extra_body_and_query_sent_on_wire(config):
    received = []

    async def handler(request):
        if request.raw_path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": "7200"}
            )
        body = await request.json() if request.can_read_body else None
        received.append(
            (request.method, request.raw_path.split("?")[0], request.query, body)
        )
        if request.method == "GET":
            return web.json_response({"announces": [], "next_cursor": "c2"})
        return web.json_response({"id": "receipt-1", "timestamp": 1700000000})

    extra = {"custom": {"nested": [1, None]}, "flag": False, "nothing": None}
    async with upstream(handler) as base:
        http, api = build_api(config, base)
        try:
            data = await api.post_group_message("g/1", 0, content="x", extra_body=extra)
            assert data["id"] == "receipt-1"
            method, path, _, body = received[-1]
            assert (method, path) == ("POST", "/v2/groups/g%2F1/messages")
            assert body["content"] == "x" and body["msg_type"] == 0
            assert {key: body[key] for key in extra} == extra

            page = await api.get_group_announces(
                "g/1",
                cursor="a+b",
                limit=10,
                extra_query={"extra": ["值", "last"], "flag": "1"},
            )
            assert page == {"announces": [], "next_cursor": "c2"}
            method, path, query, body = received[-1]
            assert (method, path, body) == ("GET", "/v2/groups/g%2F1/announces", None)
            assert query.getall("cursor") == ["a+b"] and query["limit"] == "10"
            assert query["flag"] == "1"
            assert query.getall("extra") == ["值", "last"]
            assert [call[0] for call in received] == ["POST", "GET"]
        finally:
            await http.close()


async def test_raw_and_extra_conflicts_rejected_before_network(config):
    http, api = forbidden_api(config)
    try:
        for path in (
            "http://api.bot.qq.com/v2/menu",
            "https://api.bot.qq.com/v2/menu",
            "//api.bot.qq.com/v2/menu",
            "/v2/menu?x=1",
        ):
            with pytest.raises(V2Error) as exc:
                await api.request("GET", path)
            assert_not_sent(exc)
        with pytest.raises(V2Error) as exc:
            await api.request(
                "POST",
                "/v9/unknown/items",
                json_body={"a": 1},
                multipart={"file": b"x"},
            )
        assert_not_sent(exc)
        keys = (
            "msg_id",
            "event_id",
            "msg_seq",
            "msg_type",
            "card",
            "group_openid",
            "operation_id",
            "Authorization",
            "X-Union-Appid",
        )
        for key in keys:
            with pytest.raises(V2Error) as exc:
                await api.post_group_message("g", 0, content="x", extra_body={key: "x"})
            assert_not_sent(exc)
        for params in (
            {"cursor": "x"},
            {"limit": "10"},
            {"group_openid": "x"},
            {"Authorization": "x"},
            {"X-Union-Appid": "x"},
            {"operation_id": "x"},
        ):
            with pytest.raises(V2Error) as exc:
                await api.get_group_announces("g", extra_query=params)
            assert_not_sent(exc)
        assert http.session is None and http._refresh is None
    finally:
        await http.close()


@pytest.mark.parametrize("multipart", [False, True])
async def test_raw_request_snapshots_fields_before_token_and_retry(config, multipart):
    body = {"values": ["original"]}
    form = {"text": "original", "file": b"original"}
    params = {"key": ["a", "b"]}
    sent = []
    tokens = 0

    async def handler(request):
        nonlocal tokens
        if request.path == "/app/getAppAccessToken":
            tokens += 1
            body["values"][0] = f"changed-{tokens}"
            form.update(text="changed", file=b"changed")
            params["key"].clear()
            return web.json_response(
                {"access_token": f"fixture-{tokens}", "expires_in": 7200}
            )
        if multipart:
            data = await request.post()
            value = (data["text"], data["file"].file.read())
        else:
            value = await request.json()
        sent.append((request.query.getall("key"), value))
        return (
            web.json_response({"err_code": 40011027}, status=401)
            if len(sent) == 1
            else web.Response(status=204)
        )

    async with upstream(handler) as base:
        http, api = build_api(config, base)
        try:
            kwargs = {"multipart": form} if multipart else {"json_body": body}
            await api.request("POST", "/future", params=params, **kwargs)
        finally:
            await http.close()

    expected = ("original", b"original") if multipart else {"values": ["original"]}
    assert tokens == 2
    assert sent == [(["a", "b"], expected)] * 2


async def test_guild_cursors_use_last_validated_id(config):
    queries = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        queries.append(dict(request.query))
        if request.path == "/users/@me/guilds":
            rows = [] if "before" in request.query else [{"id": "1"}, {"id": "g+2"}]
        else:
            rows = [{"user": {"id": "u+1"}}]
        return web.json_response(rows)

    async with upstream(serve) as base:
        http, api = build_api(config, base)
        try:
            guilds = [row async for row in api.iter_me_guilds(limit=2, desc=True)]
            assert [row["id"] for row in guilds] == ["1", "g+2"]
            with pytest.raises(V2Error) as error:
                async for _ in api.iter_guild_members("g", limit=1):
                    pass
            assert error.value.code == "pagination_incomplete"
        finally:
            await http.close()
    assert queries == [
        {"limit": "2"},
        {"limit": "2", "before": "g+2"},
        {"limit": "1", "after": "0"},
        {"limit": "1", "after": "u+1"},
    ]
