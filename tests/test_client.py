import asyncio
import time
from unittest.mock import create_autospec

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream
from test_transport_receive import HELLO, READY, gateway_document, signed

from qq_v2_sdk import (
    EVENT_INTENTS,
    Client,
    GenericEvent,
    GroupMessage,
    Intents,
    RawEnvelope,
    ShardIngress,
    TransportConfig,
    ValidationError,
    parse_event,
)
from qq_v2_sdk.errors import V2Error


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


async def test_raw_event_hook_orders_known_and_unknown_dispatches():
    seen = []

    class Bot(Client):
        async def on_raw_event(self, envelope):
            seen.append(("raw", envelope.payload["t"], envelope.payload["s"]))
            envelope.payload["s"] = 999
            envelope.payload["d"]["id"] = "mutated"
            envelope.payload["d"]["session_id"] = "mutated"

        async def on_ready(self, envelope):
            seen.append(("handler", envelope.payload["t"], envelope.payload["s"]))
            assert envelope.payload["d"]["session_id"] == "original"

    async with Bot("app", "fixture-secret", intents=Intents.none()) as client:
        ingress = ShardIngress(client)
        payload = {"op": 0, "s": 2, "t": "READY", "d": {"session_id": "original"}}
        ready = RawEnvelope(payload, time.time(), "websocket")
        seen_payload = {"op": 0, "s": 4, "t": "FUTURE_FORUM_EVENT", "d": {"id": "x"}}
        unknown = RawEnvelope(seen_payload, time.time(), "websocket")
        await ingress.accept(ready)
        await ingress.accept(unknown)
        await client.accept(RawEnvelope({"op": 11}, time.time(), "websocket"))
        assert payload["d"]["session_id"] == "original" and payload["s"] == 2
        assert unknown.payload["d"] == {"id": "x"}
        assert ingress.last_sequence == 4
        assert seen == [
            ("raw", "READY", 2),
            ("handler", "READY", 2),
            ("raw", "FUTURE_FORUM_EVENT", 4),
        ]


async def test_raw_hook_failure_blocks_sequence_and_unknown_handlers_are_rejected():
    async with Client("app", "fixture-secret") as client:

        @client.event
        async def on_raw_event(_envelope):
            raise RuntimeError("hook failed")

        ingress = ShardIngress(client)
        with pytest.raises(RuntimeError, match="hook failed"):
            await ingress.accept(
                RawEnvelope(
                    {"op": 0, "s": 5, "t": "FUTURE_EVENT", "d": {}},
                    time.time(),
                    "websocket",
                )
            )
        assert ingress.last_sequence is None

        async def on_unknown_event(_envelope):
            pass

        with pytest.raises(ValueError):
            client.event(on_unknown_event)


async def test_raw_event_hook_failure_withholds_webhook_ack():
    async with Client("app", "fixture-secret") as client:
        hook = client.create_webhook()
        fail = True
        calls = []

        @client.event
        async def on_raw_event(envelope):
            calls.append(envelope.payload)
            if fail:
                raise V2Error("intake_full", "full", status=503)

        request = signed({"op": 0, "t": "FUTURE_EVENT", "d": {}}, now=int(time.time()))
        assert await hook.handle(request) == ({"code": "intake_full"}, 503)
        assert len(calls) == 1 and not hook.replays.items

        fail = False
        assert await hook.handle(request) == ({"op": 12}, 200)
        assert len(calls) == 2 and len(hook.replays.items) == 1


async def test_raw_event_hook_can_close_client_before_dispatch():
    seen = []

    async with Client("app", "fixture-secret", intents=Intents.none()) as client:

        @client.event
        async def on_raw_event(_envelope):
            await client.close()

        @client.event
        async def on_ready(_envelope):
            seen.append(True)

        ingress = ShardIngress(client)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(
                ingress.accept(
                    RawEnvelope(
                        {"op": 0, "s": 4, "t": "READY", "d": {}},
                        time.time(),
                        "websocket",
                    )
                ),
                2,
            )
        assert not seen and ingress.last_sequence is None


def test_intents_from_raw_preserves_unknown_bits_and_defaults():
    flags = Intents.from_raw((1 << 31) | 1)
    assert int(flags) == (1 << 31) | 1
    assert flags.guilds and not flags.public_guild_messages
    assert int(flags | Intents.from_raw(1 << 30)) == (1 << 31) | 1 | (1 << 30)
    assert int(flags & Intents.from_raw((1 << 31) | (1 << 30))) == 1 << 31
    assert int(flags & ~flags) == 0
    assert int(~~flags) == 1
    assert int(flags - Intents.from_events("GUILD_CREATE")) == 1 << 31
    assert int(flags - Intents.from_raw(1 << 31)) == 1
    assert int(flags) == (1 << 31) | 1
    with pytest.raises(TypeError):
        _ = flags - 1
    assert (
        int(Intents.from_raw(0)) == 0 and int(Intents.from_raw(2**32 - 1)) == 2**32 - 1
    )
    for bad in (True, False, -1, 2**32, "1", 1.0):
        with pytest.raises((TypeError, ValueError)):
            Intents.from_raw(bad)
    with pytest.raises(ValueError):
        Intents(1 << 2)
    with pytest.raises(ValueError):
        Intents.from_events("NOT_AN_EVENT")


async def test_typed_callbacks_isolate_raw_and_route_invalid_dispatches():
    seen = []

    class Bot(Client):
        async def on_raw_event(self, envelope):
            seen.append(("raw", envelope.payload["s"]))
            envelope.payload["d"].clear()

        async def on_group_message_create(self, message):
            pytest.fail("The decorator must override this method")

        async def on_unknown_event(self, event):
            assert isinstance(event, GenericEvent)
            seen.append((event.name, event.schema_missing))

    async with Bot("app", "fixture-secret", event_mode="typed") as client:

        @client.event
        async def on_group_message_create(message: GroupMessage):
            seen.append(("group", message.author.id))

        body = {"id": "m", "author": {"member_openid": "u"}, "group_openid": "g"}
        for seq, (name, data) in enumerate(
            [
                ("GROUP_MESSAGE_CREATE", body),
                ("GROUP_MESSAGE_CREATE", dict(body, author={"id": "wrong"})),
                ("FUTURE_EVENT", {}),
            ]
        ):
            payload = {"op": 0, "t": name, "s": seq, "d": data}
            await client.accept(RawEnvelope(payload, time.time()))
        assert seen == [
            ("raw", 0),
            ("group", "u"),
            ("raw", 1),
            ("GROUP_MESSAGE_CREATE", ("author.member_openid",)),
            ("raw", 2),
            ("FUTURE_EVENT", ()),
        ]


async def test_invalid_typed_event_requires_successful_fallback():
    with pytest.raises(ValueError):
        Client("app", "fixture-secret", event_mode="other")
    async with Client("app", "fixture-secret", event_mode="typed") as client:

        @client.event
        async def on_ready(event):
            pytest.fail("A malformed READY must not reach the dedicated handler")

        ingress = ShardIngress(client)
        event = RawEnvelope({"op": 0, "s": 4, "t": "READY", "d": {}}, time.time())
        with pytest.raises(V2Error) as caught:
            await ingress.accept(event)
        assert caught.value.code == "invalid_typed_event"
        assert caught.value.details["event"] == "READY"
        assert ingress.last_sequence is None

        @client.event
        async def on_unknown_event(event: GenericEvent):
            assert "session_id" in event.schema_missing

        await ingress.accept(event)
        assert ingress.last_sequence == 4


async def test_generic_only_handler_keeps_field_errors_and_bounds_large_events():
    seen = []
    async with Client("app", "fixture-secret", event_mode="typed") as client:

        @client.event
        async def on_unknown_event(event: GenericEvent):
            seen.append(event)

        ingress = ShardIngress(client)
        body = {"id": "m", "author": {"member_openid": "u"}, "group_openid": "g"}
        payload = {"op": 0, "s": 1, "t": "GROUP_MESSAGE_CREATE", "d": body}
        await ingress.accept(RawEnvelope(payload, 100))
        assert not seen and ingress.last_sequence == 1

        bad = dict(payload, s=2, d=dict(body, author={"id": "wrong"}))
        await ingress.accept(RawEnvelope(bad, 100))
        assert seen[0].schema_missing == ("author.member_openid",)
        assert not seen[0].payload_omitted and seen[0].to_dict() == bad

        header = {"op": 0, "s": 3, "t": "FUTURE_EVENT", "id": "outer"}
        large = dict(header, d=[0] * 4091)
        await ingress.accept(RawEnvelope(large, 100, "websocket"))
        assert ingress.last_sequence == 3 and len(seen) == 2
        event = seen[-1]
        assert event.payload_omitted and event.schema_invalid == ("payload",)
        assert event.data is None and event.raw == header
        assert event.envelope == RawEnvelope(header, 100, "websocket")
        with pytest.raises(ValidationError):
            parse_event(RawEnvelope(large, 100), client.api)


@pytest.mark.parametrize("nonfinite", [False, True])
async def test_unsafe_dispatch_requires_successful_fallback_for_ack(nonfinite):
    calls = []
    async with Client("app", "fixture-secret", event_mode="typed") as client:
        hook = client.create_webhook()
        nested = {}
        for _ in range(32):
            nested = {"next": nested}
        data = {"extra": float("nan")} if nonfinite else nested
        payload = {"op": 0, "s": 1, "t": "READY", "d": data}

        @client.event
        async def on_ready(event):
            pytest.fail("A partial event must never reach the dedicated handler")

        ingress = ShardIngress(client)
        with pytest.raises(ValidationError) as error:
            await ingress.accept(RawEnvelope(payload, 100))
        assert error.value.code == "invalid_sdk_event" and ingress.last_sequence is None

        @client.event
        async def on_unknown_event(event: GenericEvent):
            calls.append(event)
            if len(calls) == 1:
                raise V2Error("unavailable", "try again", status=503)

        request = signed(payload, now=int(time.time()))
        assert await hook.handle(request) == ({"code": "unavailable"}, 503)
        assert not hook.replays.items
        assert await hook.handle(request) == ({"op": 12}, 200)
        assert len(calls) == 2 and all(e.payload_omitted for e in calls)


async def test_raw_hook_can_inspect_deep_json_before_limited_fallback():
    body = b"[" * 600 + b"0" + b"]" * 600
    event = RawEnvelope.parse(b'{"op":0,"t":"FUTURE","d":' + body + b"}")
    calls = []
    async with Client("app", "fixture-secret", event_mode="typed") as client:

        @client.event
        async def on_raw_event(envelope):
            calls.append("raw")
            envelope.payload["d"][0].clear()

        @client.event
        async def on_unknown_event(fallback):
            calls.append("generic")
            assert fallback.payload_omitted and fallback.data is None

        await client.accept(event)
        assert calls == ["raw", "generic"] and event.payload["d"][0]


async def test_nonfinite_dispatch_uses_header_only_fallback():
    envelope = RawEnvelope.parse(b'{"op":0,"t":"FUTURE","s":7,"d":{"n":1e400}}')
    seen = []
    async with Client("app", "fixture-secret", event_mode="typed") as client:

        @client.event
        async def on_unknown_event(event: GenericEvent):
            seen.append(event)

        with pytest.raises(ValidationError, match="non-finite"):
            parse_event(envelope, client.api)
        ingress = ShardIngress(client)
        await ingress.accept(envelope)
        assert ingress.last_sequence == 7 and len(seen) == 1
        assert seen[0].payload_omitted and seen[0].schema_invalid == ("payload",)
        assert seen[0].to_dict() == {"op": 0, "t": "FUTURE", "s": 7}
