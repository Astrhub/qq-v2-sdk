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
            scope = parse("GROUP_BOT_RECV_SCOPE_CHANGE", api)
            await scope.reply("scope")
            assert calls[3] == (
                "POST",
                "/v2/groups/g/messages",
                {"event_id": "outer", "msg_type": 0, "content": "scope"},
            )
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


async def test_stream_waits_for_receipts_and_stops_on_mismatched_ids():
    seen = []
    started, release = asyncio.Event(), asyncio.Event()
    ids = iter(["s1", "s1", "s1", "s2", "mismatch"])

    async def serve(request):
        data = await request.json()
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        assert request.path == "/v2/users/u/stream_messages"
        seen.append(data)
        if len(seen) == 2:
            started.set()
            await release.wait()
        return web.json_response({"id": next(ids)})

    client = Client("app", "fixture-secret")
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            body = dict(DOCUMENTED)["C2C_MESSAGE_CREATE"]
            payload = {"op": 0, "t": "C2C_MESSAGE_CREATE", "d": body}
            event = parse_event(RawEnvelope(payload, 100), client.api)
            stream = await event.reply_stream("a")
            pending = asyncio.create_task(stream.send("b"))
            try:
                await asyncio.wait_for(started.wait(), 2)
                with pytest.raises(V2Error) as busy:
                    await stream.send("racing")
                assert busy.value.code == "stream_busy" and stream.index == 0
            finally:
                release.set()
                await pending
            await stream.send("c", final=True)
            assert stream.closed and stream.index == 2
            with pytest.raises(V2Error) as closed:
                await stream.send("d")
            assert closed.value.code == "stream_closed"
            assert [r["index"] for r in seen] == [0, 1, 2]
            assert [r["input_state"] for r in seen] == [1, 1, 10]
            assert [r["content_raw"] for r in seen] == ["a", "b", "c"]
            assert [r.get("stream_msg_id") for r in seen] == [None, "s1", "s1"]
            assert {(r["msg_id"], r["msg_seq"]) for r in seen} == {("m", 1)}

            other = await event.reply_stream("new")
            with pytest.raises(APIError) as unknown:
                await other.send("bad")
            assert unknown.value.phase == "result_unknown"
            assert other.closed and other.index == 0 and other.msg_seq == 2
            assert len(seen) == 5
        finally:
            await client.close()


async def test_stream_replace_requires_previous_body_prefix_and_append_is_unrestricted():
    seen = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        assert request.path == "/v2/users/u/stream_messages"
        seen.append(await request.json())
        return web.json_response({"id": "stream-id"})

    client = Client("app", "fixture-secret")
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            body = dict(DOCUMENTED)["C2C_MESSAGE_CREATE"]
            payload = {"op": 0, "t": "C2C_MESSAGE_CREATE", "d": body}
            event = parse_event(RawEnvelope(payload, 100), client.api)
            replace = await event.reply_stream(
                "a", input_mode="replace", operation_id="trace"
            )
            await replace.send("ab")

            with pytest.raises(ValidationError) as error:
                await replace.send("a")
            assert (
                error.value.code,
                error.value.phase,
                error.value.operation_id,
            ) == ("invalid_stream", "not_sent", "trace")
            assert not replace.closed and replace.index == 1
            assert [item["content_raw"] for item in seen] == ["a", "ab"]

            append = await event.reply_stream("a")
            await append.send("z")
            assert [item["content_raw"] for item in seen] == ["a", "ab", "a", "z"]
        finally:
            await client.close()


async def test_stream_replace_keeps_successful_prefix_after_rejected_send():
    seen = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        assert request.path == "/v2/users/u/stream_messages"
        data = await request.json()
        seen.append(data)
        if data["content_raw"] == "ab-failed":
            return web.json_response({"code": 40093001}, status=400)
        return web.json_response({"id": "stream-id"})

    client = Client("app", "fixture-secret")
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            body = dict(DOCUMENTED)["C2C_MESSAGE_CREATE"]
            payload = {"op": 0, "t": "C2C_MESSAGE_CREATE", "d": body}
            event = parse_event(RawEnvelope(payload, 100), client.api)
            stream = await event.reply_stream(
                "a", input_mode="replace", operation_id="trace"
            )
            await stream.send("ab")

            with pytest.raises(V2Error) as error:
                await stream.send("ab-failed")
            assert (error.value.phase, error.value.operation_id) == (
                "rejected",
                "trace",
            )
            assert not stream.closed and stream.index == 1

            await stream.send("abc")
            assert stream.index == 2
            assert [item["content_raw"] for item in seen] == [
                "a",
                "ab",
                "ab-failed",
                "abc",
            ]
        finally:
            await client.close()


async def test_stream_suggestions_finish_without_repeating_body():
    seen = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        seen.append(await request.json())
        return web.json_response({"id": "stream-id"})

    client = Client("app", "fixture-secret")
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            body = dict(DOCUMENTED)["C2C_MESSAGE_CREATE"]
            payload = {"op": 0, "t": "C2C_MESSAGE_CREATE", "d": body}
            event = parse_event(RawEnvelope(payload, 100), client.api)
            stream = await event.reply_stream("正文")
            prompts = [{"text": "继续展开"}, {"text": "换个说法"}]
            with pytest.raises(ValidationError):
                await stream.send("", suggest_prompt=[])
            assert not stream.closed and stream.index == 0
            assert [item["input_state"] for item in seen] == [1]
            await stream.send("", suggest_prompt=prompts)

            assert stream.closed and stream.index == 1
            assert [item["input_state"] for item in seen] == [1, 20]
            assert [item["content_raw"] for item in seen] == ["正文", ""]
            assert seen[-1]["suggest_prompt"] == prompts
        finally:
            await client.close()


@pytest.mark.parametrize("method", ["reply", "reply_stream"])
async def test_empty_sequence_from_custom_store_never_reaches_qq(method):
    class EmptyStore:
        async def reserve(self, robot, msg_id, *, msg_seq=None):
            return None

    client = Client("app", "fixture-secret", reply_sequencer=EmptyStore())
    client.http._factory = lambda: pytest.fail("Unexpected HTTP connection")
    try:
        body = dict(DOCUMENTED)["C2C_MESSAGE_CREATE"]
        payload = {"op": 0, "t": "C2C_MESSAGE_CREATE", "d": body}
        event = parse_event(RawEnvelope(payload, 100), client.api)
        with pytest.raises(ValidationError) as error:
            await getattr(event, method)("text", operation_id="trace")
        assert error.value.code == "invalid_sequence"
        assert error.value.phase == "not_sent" and error.value.operation_id == "trace"
    finally:
        await client.close()


async def test_cancelling_queued_writes_allows_explicit_retry():
    received = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        received.append((request.method, await request.json()))
        return web.json_response({"id": "stream"})

    async with upstream(serve) as base:
        client = Client("app", "fixture-secret")
        client.http._factory = lambda: MappedSession(base)
        async with client:

            def event(name, api):
                payload = {"op": 0, "t": name, "d": dict(DOCUMENTED)[name]}
                return parse_event(RawEnvelope(payload, 100), api)

            interaction = event("INTERACTION_CREATE", client.api)
            stream = await event("C2C_MESSAGE_CREATE", client.api).reply_stream("a")
            slots = client.http._slots
            for _ in range(client.http.transport_config.max_concurrency):
                await slots.acquire()
            try:
                for write in (interaction.ack(), stream.send("b", final=True)):
                    task = asyncio.create_task(write)
                    await asyncio.sleep(0)
                    assert not task.done()
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
            finally:
                for _ in range(client.http.transport_config.max_concurrency):
                    slots.release()

            assert len(received) == 1 and not stream.closed and stream.index == 0
            await event("INTERACTION_CREATE", client.api.with_options()).ack()
            await stream.send("b", final=True)
            assert [method for method, _ in received] == ["POST", "PUT", "POST"]
            assert received[-1][1]["index"] == 1 and stream.closed
