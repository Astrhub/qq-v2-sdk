import asyncio
import json

import pytest
from aiohttp import web
from test_sdk_event_shapes import DOCUMENTED
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import (
    APIError,
    Client,
    RawEnvelope,
    ReplySequencer,
    RobotKey,
    V2Error,
    ValidationError,
    parse_event,
)


async def test_sequencer_capacity_expiry_and_concurrent_reservations():
    now = 0.0
    seq = ReplySequencer(capacity=1, clock=lambda: now)
    robot = RobotKey("app")
    first = await asyncio.gather(*(seq.reserve(robot, "m") for _ in range(5)))
    assert sorted(first) == [1, 2, 3, 4, 5] and len(seq) == 1
    assert await seq.reserve(robot, "m", msg_seq=9) == 9
    for value in (9, 5, True, 0):
        with pytest.raises(ValidationError):
            await seq.reserve(robot, "m", msg_seq=value)
    with pytest.raises(V2Error) as error:
        await seq.reserve(robot, "other")
    assert error.value.code == "reply_capacity" and error.value.phase == "not_sent"
    now = 3599.9
    assert await seq.reserve(robot, "m") == 10
    now = 3600.0
    assert await seq.reserve(robot, "other", msg_seq=2**31 - 1) == 2**31 - 1
    with pytest.raises(ValidationError):
        await seq.reserve(robot, "other")


async def test_replies_share_numbers_and_recall_only_sent_messages():
    calls = []

    async def serve(request):
        raw = await request.read()
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        data = json.loads(raw) if raw else None
        calls.append((request.method, request.path, data))
        if request.method == "DELETE":
            return web.Response(status=204)
        if data["content"] == "bad":
            return web.json_response({"id": ""})
        return web.json_response(
            {"id": f"sent-{len(calls)}", "ext_info": {"ref_idx": "ref"}}
        )

    seq = ReplySequencer()
    client = Client("app", "fixture-secret", reply_sequencer=seq)
    samples = dict(DOCUMENTED)

    def parse(name, api):
        payload = {"op": 0, "t": name, "id": "outer", "d": samples[name]}
        return parse_event(RawEnvelope(payload, 100), api)

    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            api = client.api
            view = api.with_options(operation_id="trace")
            group = parse("GROUP_AT_MESSAGE_CREATE", api)
            with pytest.raises(ValidationError):
                await group.reply("雪" * 180000)
            assert len(seq) == 0 and client.http.session is None
            sent = await group.reply("a")
            same = parse("GROUP_AT_MESSAGE_CREATE", view)
            private = await same.reply_private("u", "b")
            assert sent.ref_idx == "ref" and private.msg_seq == 2
            await private.recall()
            assert calls[:3] == [
                (
                    "POST",
                    "/v2/groups/g/messages",
                    {"msg_id": "m", "msg_seq": 1, "msg_type": 0, "content": "a"},
                ),
                (
                    "POST",
                    "/v2/users/u/messages",
                    {"msg_id": "m", "msg_seq": 2, "msg_type": 0, "content": "b"},
                ),
                ("DELETE", "/v2/users/u/messages/sent-2", None),
            ]
            for name, path in (
                ("MESSAGE_CREATE", "/channels/channel/messages"),
                ("DIRECT_MESSAGE_CREATE", "/dms/guild/messages"),
            ):
                reply = await parse(name, api).reply("note")
                await reply.recall()
                assert calls[-2] == ("POST", path, {"msg_id": "m", "content": "note"})
                assert calls[-1] == ("DELETE", f"{path}/{reply.id}", None)
            c2c = parse("C2C_MESSAGE_CREATE", view)
            with pytest.raises(APIError) as error:
                await c2c.reply("bad")
            assert error.value.phase == "result_unknown"
            assert error.value.operation_id == "trace"
            assert (await c2c.reply("next")).msg_seq == 4
        finally:
            await client.close()
