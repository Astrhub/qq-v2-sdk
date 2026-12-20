"""Measure envelope parsing and dispatch with mixed group and C2C messages."""

import asyncio
import json
import time

from _measure import arguments, measure

from qq_v2_sdk.client import Client
from qq_v2_sdk.protocol import RawEnvelope


def sample(seq: int) -> bytes:
    """Encode a synthetic message with a unique sequence and an extra field."""
    group = seq % 2 == 1
    body = {
        "id": f"m-{seq}",
        "content": "你好，世界",
        "author": {"member_openid" if group else "user_openid": "u"},
        "extra": {"nested": [1, 2, 3]},
    }
    if group:
        body["group_openid"] = "g"
    name = "GROUP_AT_MESSAGE_CREATE" if group else "C2C_MESSAGE_CREATE"
    frame = {"op": 0, "s": seq, "t": name, "id": f"e-{seq}", "d": body}
    return json.dumps(frame, ensure_ascii=False).encode()


async def dispatch(args, frames, mode, fanout=False):
    """Wait for the primary callback and any independent listeners per event."""
    client = Client("app", "fixture-secret", event_mode=mode)
    primary = None
    ready = asyncio.Event()
    listeners = []

    async def accept(event):
        nonlocal primary
        primary = event

    async def observe(event):
        listeners.append(event)
        if len(listeners) == 2:
            ready.set()

    async def run(count, record):
        nonlocal primary
        for i in range(count):
            primary = None
            ready.clear()
            listeners.clear()
            start = time.perf_counter()
            await client.accept(RawEnvelope.parse(frames[i]))
            if fanout:
                await ready.wait()
            record(time.perf_counter() - start)
            payload = primary.payload if mode == "raw" else primary.raw
            if fanout and len(listeners) != 2:
                raise RuntimeError("unexpected listener count")
            if payload["s"] != i + 1 or any(x is not primary for x in listeners):
                raise RuntimeError("reordered event or unshared typed payload")
        return {"accepted": count, "listeners": len(listeners)}

    try:
        client.on_group_at_message_create = client.on_c2c_message_create = accept
        if fanout:
            client.add_listener("*", observe)
            client.add_listener("*", observe)
        await measure("typed_fanout" if fanout else mode, args, run)
    finally:
        await client.close()


async def main(args):
    frames = [sample(i + 1) for i in range(max(args.warmup, args.count))]

    async def parse(count, record):
        for i in range(count):
            start = time.perf_counter()
            event = RawEnvelope.parse(frames[i])
            record(time.perf_counter() - start)
            if event.payload["s"] != i + 1:
                raise RuntimeError("wrong sequence")
        return {"accepted": count}

    await measure("parse", args, parse)
    if hasattr(Client, "add_listener"):
        await dispatch(args, frames, "raw")
        await dispatch(args, frames, "typed")
        await dispatch(args, frames, "typed", fanout=True)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(arguments(5000)), 180))
