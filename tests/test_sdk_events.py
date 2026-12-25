"""Public event views and bounded real-time observation contracts."""

import asyncio
import os
import subprocess
import sys
from unittest.mock import create_autospec

import pytest

from qq_v2_sdk.catalog import (
    CONNECTION_EVENTS,
    DEPRECATED_EVENT_NAMES,
    EVENT_INTENTS,
    EVENT_REPLACEMENTS,
)
from qq_v2_sdk.errors import V2Error
from qq_v2_sdk.events import EventBus, EventContext, NativeEvent
from qq_v2_sdk.http_catalog import HTTP_TARGETS


def context(*, recovered=False):
    return EventContext(
        "p",
        "app",
        "production",
        "g",
        "websocket",
        (0, 1),
        "session",
        100.0,
        1,
        recovered=recovered,
    )


def event(name="GROUP_MEMBER_ADD", *, recovered=False):
    return NativeEvent(
        {"id": "event", "op": 0, "d": {"nested": ["original"]}, "s": 7, "t": name},
        context(recovered=recovered),
    )


def test_sdk_core_imports_without_host_or_botpy():
    code = """import builtins
original = builtins.__import__
def deny(name, *args, **kwargs):
    if name == 'astrbot' or name.startswith('astrbot.') or name == 'botpy' or name.startswith('botpy.'):
        raise AssertionError('host dependency: ' + name)
    return original(name, *args, **kwargs)
builtins.__import__ = deny
import qq_v2_sdk, pkgutil, importlib
for module in pkgutil.walk_packages(qq_v2_sdk.__path__, qq_v2_sdk.__name__ + "."):
    importlib.import_module(module.name)
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_catalog_excludes_only_documented_deprecated_announces():
    assert len(HTTP_TARGETS) == 104
    assert sum(entry.support != "excluded" for entry in HTTP_TARGETS.values()) == 97
    assert (
        HTTP_TARGETS["A026"].path == "/v2/groups/{group_openid}/members/{member_openid}"
    )
    assert HTTP_TARGETS["A027"].pagination == "cursor"
    assert HTTP_TARGETS["A058"].effect == "write"
    assert HTTP_TARGETS["A041"].support == "native"
    assert HTTP_TARGETS["A047"].support == HTTP_TARGETS["A048"].support == "native"
    assert HTTP_TARGETS["A103"].path == "/v2/users/{user_openid}/info"
    assert (
        HTTP_TARGETS["A103"].method == "GET" and HTTP_TARGETS["A103"].effect == "read"
    )
    assert HTTP_TARGETS["A104"].path == "/v2/groups/{group_openid}/announces"
    assert (
        HTTP_TARGETS["A104"].method == "GET" and HTTP_TARGETS["A104"].effect == "read"
    )
    assert (
        HTTP_TARGETS["A104"].pagination == "cursor"
        and HTTP_TARGETS["A104"].support == "native"
    )
    assert HTTP_TARGETS["A104"].permission == "invitation_only_unverified"
    assert {
        item.identifier for item in HTTP_TARGETS.values() if item.support == "excluded"
    } == {"A079", "A080", "A087", "A088", "A089", "A090", "A091"}
    assert all(
        item.support == "native"
        for item in HTTP_TARGETS.values()
        if item.identifier
        not in {"A079", "A080", "A087", "A088", "A089", "A090", "A091"}
    )


def test_retired_group_events_keep_compatibility_markers():
    assert DEPRECATED_EVENT_NAMES == {"GROUP_MSG_RECEIVE", "GROUP_MSG_REJECT"}
    assert EVENT_REPLACEMENTS == {
        "GROUP_MSG_RECEIVE": "GROUP_BOT_RECV_SCOPE_CHANGE",
        "GROUP_MSG_REJECT": "GROUP_BOT_RECV_SCOPE_CHANGE",
    }
    assert (
        EVENT_INTENTS["GROUP_MSG_RECEIVE"]
        == EVENT_INTENTS["GROUP_MSG_REJECT"]
        == EVENT_INTENTS["GROUP_BOT_RECV_SCOPE_CHANGE"]
        == 1 << 25
    )


def test_event_names_and_payload_are_defensive():
    assert len(EVENT_INTENTS) == 60 and CONNECTION_EVENTS == {"READY", "RESUMED"}
    notice = event()
    with pytest.raises(TypeError):
        notice.payload["d"]["nested"] = []
    with pytest.raises(TypeError):
        notice.d["nested"][0] = "poison"
    raw = notice.raw()
    raw["d"]["nested"][0] = "changed"
    assert notice.d["nested"] == ("original",)
    assert NativeEvent({"op": 0, "t": "RESUMED", "d": ""}, context()).d == ""
    assert NativeEvent({"op": 0, "t": "FUTURE", "d": []}, context()).known is False
    assert notice.key == ("app", "production", "event")
    assert NativeEvent({"op": 0, "t": "RESUMED", "d": ""}, context()).key == (
        "app",
        "production",
        "p",
        "g",
        1,
    )


async def test_full_queue_gap_recovered_filter_and_owner_close():
    bus = EventBus(max_bytes=256)
    owner = object()
    sub = bus.subscribe({"GROUP_MEMBER_ADD"}, owner=owner, capacity=1)
    bus.publish(event(recovered=True))
    assert sub.queue.empty()
    bus.publish(event())
    assert sub.queue.qsize() == 1
    bus.publish(event())
    assert (
        sub.closed and sub.gap == "subscription_gap" and bus.diagnostics()["gaps"] == 1
    )
    recovered = bus.stream({"GROUP_MEMBER_ADD"}, owner=owner, include_recovered=True)
    bus.publish(event(recovered=True))
    assert recovered.queue.qsize() == 1
    bus.close_owner(owner)
    assert recovered.closed and bus.diagnostics()["subscriptions"] == 0
    await bus.close()


async def test_rejected_events_do_not_bind_owner_clients():
    class CountingClient:
        def __init__(self):
            self.binds = []

        def with_options(self, *, owner):
            self.binds.append(owner)
            return self

    owner = object()
    ctx = context()
    client = CountingClient()
    notice = NativeEvent(
        {
            "op": 0,
            "id": "e1",
            "t": "GROUP_MEMBER_ADD",
            "d": {"group_openid": "g"},
        },
        ctx,
        client=client,
    )
    bus = EventBus(max_bytes=1024)
    bus.publish(notice)
    assert client.binds == []

    filtered = bus.subscribe({"GROUP_MEMBER_ADD"}, owner=owner, capacity=1)
    bus.publish(NativeEvent({"op": 0, "t": "RESUMED", "d": ""}, ctx, client=client))
    assert filtered.queue.empty() and client.binds == []

    bus.publish(notice)
    assert client.binds == [owner] and filtered.queue.qsize() == 1
    bus.publish(notice)
    assert filtered.closed and filtered.gap == "subscription_gap"
    assert client.binds == [owner] and bus.queued_bytes == 0

    bus.publish(notice)
    assert client.binds == [owner]

    budget_client = CountingClient()
    budget_bus = EventBus(max_bytes=1)
    budget_sub = budget_bus.subscribe({"GROUP_MEMBER_ADD"}, owner=owner)
    budget_bus.publish(
        NativeEvent(
            {"op": 0, "t": "GROUP_MEMBER_ADD", "d": {}}, ctx, client=budget_client
        )
    )
    assert budget_sub.closed and budget_sub.gap == "subscription_gap"
    assert budget_client.binds == [] and budget_bus.queued_bytes == 0

    await bus.close()
    await budget_bus.close()


async def test_callback_timeout_isolated_and_close_is_idempotent():
    bus = EventBus()
    received = []
    fast_done = asyncio.Event()
    slow_started = asyncio.Event()

    async def blocked(_event):
        slow_started.set()
        await asyncio.Event().wait()

    async def ok(notice):
        received.append(notice.t)
        fast_done.set()

    slow = bus.subscribe(
        {"GROUP_MEMBER_ADD"}, owner=object(), callback=blocked, timeout=0.01
    )
    fast = bus.subscribe({"GROUP_MEMBER_ADD"}, owner=object(), callback=ok)
    bus.publish(event())
    await asyncio.wait_for(asyncio.gather(fast_done.wait(), slow.queue.join()), 1)
    assert (
        slow_started.is_set()
        and received == ["GROUP_MEMBER_ADD"]
        and slow.failures == 1
    )
    await slow.close()
    await slow.close()
    await fast.close()
    assert fast.closed
    await bus.close()
    assert not bus.subscriptions
    assert bus.diagnostics()["failures"] == 1
    with pytest.raises(V2Error) as exc:
        bus.subscribe({"GROUP_MEMBER_ADD"}, owner=object())
    assert exc.value.code == "service_stopped"


async def test_autospec_async_callback_delivers_and_rejects_sync():
    async def callback(_event):
        pass

    mock = create_autospec(callback)
    bus = EventBus()
    sub = bus.subscribe({"GROUP_MEMBER_ADD"}, owner=object(), callback=mock)
    bus.publish(event())
    await asyncio.wait_for(sub.queue.join(), 1)
    mock.assert_awaited_once()
    with pytest.raises(V2Error):
        bus.subscribe(
            {"GROUP_MEMBER_ADD"}, owner=object(), callback=lambda _event: None
        )
    await bus.close()
