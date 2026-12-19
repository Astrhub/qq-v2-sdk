import asyncio

import pytest
from test_transport_receive import READY

from qq_v2_sdk import Client, RawEnvelope, ShardIngress, V2Error


def ready(seq):
    return RawEnvelope(dict(READY, s=seq, d=dict(READY["d"], extra=[seq])), 100)


async def test_typed_observers_only_share_accepted_events():
    seen = []
    async with Client("app", "fixture-secret", event_mode="typed") as client:
        ingress = ShardIngress(client)

        @client.event
        async def on_ready(event):
            if event.raw["s"] == 1:
                raise RuntimeError("primary failed")
            seen.append(event)

        async def record(event):
            seen.append(event)

        first = client.add_listener("READY", record)
        second = client.add_listener("*", record)
        with pytest.raises(RuntimeError, match="primary failed"):
            await ingress.accept(ready(1))
        assert ingress.last_sequence is None
        await ingress.accept(ready(2))
        await asyncio.gather(first.queue.join(), second.queue.join())
        assert len(seen) == 3 and seen[0] is seen[1] is seen[2]
        assert client.remove_listener("READY", record) and not second.closed


async def test_raw_listeners_are_isolated_and_wait_outside_primary():
    started, done = asyncio.Event(), asyncio.Event()
    seen = []
    async with Client("app", "fixture-secret") as client:

        @client.event
        async def on_ready(event):
            event.payload["d"]["extra"].clear()
            with pytest.raises(RuntimeError, match="wait_for"):
                await client.wait_for("READY")

        @client.listen("READY")
        async def follow(event):
            if event.payload["s"] == 1:
                seen.append(event.payload["d"]["extra"])
                started.set()
                other = await client.wait_for(
                    "READY", check=lambda e: e.payload["s"] > 2
                )
                seen.append(other.payload["d"]["extra"])
                done.set()

        await client.accept(ready(1))
        await asyncio.wait_for(started.wait(), 2)
        await client.accept(ready(2))
        await client.accept(ready(3))
        await asyncio.wait_for(done.wait(), 2)
        assert seen == [[1], [3]]


async def test_listener_overflow_only_stops_the_slow_subscription():
    started = asyncio.Event()
    errors = asyncio.Queue()
    seen = []
    async with Client("app", "fixture-secret") as client:

        @client.event
        async def on_error(name, error):
            errors.put_nowait((name, error.code))

        async def slow(event):
            started.set()
            await asyncio.Event().wait()

        async def fast(event):
            seen.append(event.payload["s"])

        blocked = client.add_listener("READY", slow, capacity=1)
        other = client.add_listener("READY", fast)
        await client.accept(ready(1))
        await asyncio.wait_for(started.wait(), 2)
        await client.accept(ready(2))
        await client.accept(ready(3))
        assert await asyncio.wait_for(errors.get(), 2) == ("READY", "subscription_gap")
        await other.queue.join()
        assert blocked.closed and blocked.gap == "subscription_gap"
        assert seen == [1, 2, 3] and not other.closed


async def test_waiters_release_capacity_on_timeout_cancellation_and_close():
    client = Client("app", "fixture-secret")
    async with client:
        with pytest.raises(asyncio.TimeoutError):
            await client.wait_for("READY", timeout=0)
        waiters = [asyncio.create_task(client.wait_for("READY")) for _ in range(32)]
        await asyncio.sleep(0)
        with pytest.raises(V2Error) as full:
            await client.wait_for("READY", timeout=0)
        assert full.value.code == "subscription_capacity"
        waiters[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiters[0]
        with pytest.raises(asyncio.TimeoutError):
            await client.wait_for("READY", timeout=0)
    results = await asyncio.wait_for(
        asyncio.gather(*waiters[1:], return_exceptions=True), 2
    )
    assert all(isinstance(e, V2Error) and e.code == "service_stopped" for e in results)


async def test_background_wait_does_not_inherit_the_primary_handler_guard():
    release, waiting = asyncio.Event(), asyncio.Event()
    tasks = []
    async with Client("app", "fixture-secret") as client:

        async def follow_up():
            await release.wait()
            waiting.set()
            return await client.wait_for("READY", timeout=2)

        @client.event
        async def on_ready(event):
            if event.payload["s"] == 1:
                tasks.append(asyncio.create_task(follow_up()))
                await client.accept(ready(2))
            with pytest.raises(RuntimeError, match="wait_for"):
                await client.wait_for("READY", timeout=0)

        await client.accept(ready(1))
        release.set()
        await asyncio.wait_for(waiting.wait(), 2)
        await client.accept(ready(3))
        assert (await tasks[0]).payload["s"] == 3


async def test_busy_error_handlers_do_not_hide_a_listener_gap():
    errors, gap = asyncio.Queue(), asyncio.Event()
    started, blocked = asyncio.Event(), asyncio.Event()
    async with Client("app", "fixture-secret") as client:

        @client.event
        async def on_error(name, error):
            if isinstance(error, V2Error) and error.code == "subscription_gap":
                gap.set()
            else:
                errors.put_nowait(name)
                await blocked.wait()

        async def fail(event):
            raise RuntimeError("busy")

        for _ in range(32):
            client.add_listener("READY", fail)
        await client.accept(ready(1))
        for _ in range(32):
            assert await asyncio.wait_for(errors.get(), 2) == "READY"
        assert client.remove_listener("READY", fail)

        @client.listen("READY", capacity=1)
        async def slow(event):
            started.set()
            await blocked.wait()

        assert client.has_listener("READY", slow)
        await client.accept(ready(2))
        await asyncio.wait_for(started.wait(), 2)
        await client.accept(ready(3))
        await client.accept(ready(4))
        assert not client.has_listener("READY", slow)
        await asyncio.wait_for(gap.wait(), 2)
        blocked.set()
