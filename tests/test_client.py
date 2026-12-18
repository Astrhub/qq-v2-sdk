import asyncio
import time
from unittest.mock import create_autospec

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream
from test_transport_receive import HELLO, READY, gateway_document, signed

from qq_v2_sdk import EVENT_INTENTS, Client, Intents, RawEnvelope, TransportConfig


def test_intent_families_and_mask_operations():
    messages = Intents.from_events(
        "READY", "GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE"
    )
    assert int(messages) == EVENT_INTENTS["C2C_MESSAGE_CREATE"]
    flags = Intents.none()
    flags.group_member_event = True
    assert (messages | flags).group_member_event and not messages.group_member_event
    assert int(messages & flags) == 0 and int(~flags | flags) == int(Intents.all())
    flags.group_member_event = False
    assert int(flags) == 0
    default = Intents.default()
    assert (
        default.interaction
        and default.public_guild_messages
        and default.group_and_c2c_event
    )
    with pytest.raises(ValueError):
        Intents.from_events("NOT_AN_EVENT")


async def test_client_dispatch_and_context_cleanup():
    seen = []

    class Bot(Client):
        async def on_ready(self, envelope):
            seen.append(envelope.payload["d"]["session_id"])

    async with Bot("app", "fixture-secret", intents=Intents.none()) as client:

        @client.event
        async def on_group_at_message_create(envelope):
            seen.append(envelope.message_id)

        assert client.api.http is client.http and client.http.identity.intents == 0
        await client.accept(
            RawEnvelope(
                {"op": 0, "t": "READY", "d": {"session_id": "s"}},
                time.time(),
                "websocket",
            )
        )
        hook = client.create_webhook()
        event = {"op": 0, "t": "GROUP_AT_MESSAGE_CREATE", "d": {"id": "m"}}
        assert await hook.handle(signed(event, now=int(time.time()))) == (
            {"op": 12},
            200,
        )
        assert seen == ["s", "m"]
    assert client.http.closed and client.http.session.closed and hook.stopped
    await client.close()


async def test_ready_handler_can_close_its_own_gateway():
    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path == "/gateway/bot":
            return web.json_response(
                gateway_document(base.replace("http:", "ws:") + "/ws")
            )
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json(HELLO)
        assert (await ws.receive_json())["d"]["intents"] == int(Intents.default())
        await ws.send_json(READY)
        await ws.receive()
        return ws

    async with upstream(serve) as base:
        bot = Client("app", "fixture-secret")
        bot.http._factory = lambda: MappedSession(base)
        finished = asyncio.Event()

        @bot.event
        async def on_ready(envelope):
            await bot.close()
            finished.set()

        await asyncio.wait_for(bot.start(), 3)
        assert finished.is_set() and bot.http.session.closed


async def test_client_shares_transport_config_with_webhook():
    shared = TransportConfig(webhook_max_concurrency=2)
    async with Client("app", "fixture-secret", transport_config=shared) as client:
        assert client.http.transport_config is shared
        assert client.create_webhook().transport_config is shared


async def test_event_accepts_autospec_and_rejects_sync():
    async def on_ready(_envelope):
        pass

    mock = create_autospec(on_ready)
    async with Client("app", "fixture-secret") as client:
        client.event(mock)
        await client.accept(
            RawEnvelope({"op": 0, "t": "READY", "d": {}}, time.time(), "webhook")
        )
        mock.assert_awaited_once()
        with pytest.raises(TypeError):
            client.event(lambda _envelope: None)
