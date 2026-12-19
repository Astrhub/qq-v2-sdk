import asyncio
import json

import pytest
from aiohttp import web
from test_sdk_event_shapes import DOCUMENTED
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import Client, RawEnvelope, ReplySequencer, V2Error, parse_event


def parse(name, api):
    return parse_event(
        RawEnvelope(
            {"op": 0, "t": name, "id": "outer", "d": dict(DOCUMENTED)[name]}, 100
        ),
        api,
    )


async def test_interaction_uses_separate_ids_for_ack_and_reply():
    calls = []

    async def serve(request):
        raw = await request.read()
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        body = json.loads(raw) if raw else None
        calls.append((request.method, request.path, body))
        if request.path.startswith("/interactions/"):
            return web.json_response({})
        return web.json_response({"id": "sent"})

    seq = ReplySequencer()
    client = Client("app", "fixture-secret", reply_sequencer=seq)
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            api = client.api
            event = parse("INTERACTION_CREATE", api)
            assert event.requires_ack is True
            payload = event.to_dict()
            del payload["id"]
            without_id = parse_event(RawEnvelope(payload, 100), api)
            with pytest.raises(V2Error, match="interaction.*event_id") as missing:
                await without_id.reply("no source")
            assert missing.value.code == "invalid_source"
            assert missing.value.phase == "not_sent"
            await without_id.ack()
            await parse("INTERACTION_CREATE", api.with_options()).ack()
            with pytest.raises(V2Error) as conflict:
                await event.ack(code=1)
            assert conflict.value.code == "interaction_conflict"
            sent = await event.reply("ok")
            assert sent.id == "sent"
        finally:
            await client.close()
    assert len(seq) == 0
    assert calls == [
        ("PUT", "/interactions/interaction", {"code": 0}),
        (
            "POST",
            "/v2/groups/g/messages",
            {"content": "ok", "msg_type": 0, "event_id": "outer"},
        ),
    ]


async def test_notification_reply_routes_supported_events_only():
    calls = []

    async def serve(request):
        raw = await request.read()
        if request.path == "/app/getAppAccessToken":
            return web.json_response(
                {"access_token": "fixture-token", "expires_in": 7200}
            )
        calls.append((request.method, request.path, json.loads(raw) if raw else None))
        return web.json_response({"id": "sent"})

    seq = ReplySequencer()
    client = Client("app", "fixture-secret", reply_sequencer=seq)
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        try:
            api = client.api
            expected = {
                "GROUP_ADD_ROBOT": "/v2/groups/g/messages",
                "GROUP_MSG_RECEIVE": "/v2/groups/g/messages",
                "FRIEND_ADD": "/v2/users/u/messages",
                "C2C_MSG_RECEIVE": "/v2/users/u/messages",
                "GROUP_DEL_ROBOT": None,
                "GROUP_MSG_REJECT": None,
                "FRIEND_DEL": None,
                "C2C_MSG_REJECT": None,
            }
            for name, path in expected.items():
                event = parse(name, api)
                if path is None:
                    assert not hasattr(event, "reply")
                    continue
                assert (await event.reply("ok")).id == "sent"
                assert calls[-1] == (
                    "POST",
                    path,
                    {"content": "ok", "msg_type": 0, "event_id": "outer"},
                )
        finally:
            await client.close()
    assert len(seq) == 0


async def test_cancelled_ack_is_not_replayed_by_another_api_view():
    seen = []
    started, release = asyncio.Event(), asyncio.Event()

    async def serve(request):
        data = await request.json()
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        seen.append((request.path, data))
        started.set()
        await release.wait()
        return web.Response(status=204)

    client = Client("app", "fixture-secret")
    async with upstream(serve) as base:
        client.http._factory = lambda: MappedSession(base)
        first = parse("INTERACTION_CREATE", client.api)
        second = parse("INTERACTION_CREATE", client.api.with_options())
        task = asyncio.create_task(first.ack())
        try:
            await asyncio.wait_for(started.wait(), 2)
            with pytest.raises(V2Error) as busy:
                await asyncio.wait_for(second.ack(), 2)
            assert busy.value.code == "interaction_in_progress"
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            with pytest.raises(V2Error) as unknown:
                await second.ack()
            assert unknown.value.phase == "result_unknown"
            assert seen == [("/interactions/interaction", {"code": 0})]
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await client.close()
