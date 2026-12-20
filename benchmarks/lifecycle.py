"""Exercise repeated startup or a sustained signed Webhook and reply workload."""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import aiohttp
from _loopback import MappedSession, upstream
from aiohttp import web
from parse import sample

from qq_v2_sdk import Client
from qq_v2_sdk.transport.webhook import signing_key

SECRET = "fixture-secret"
KEY = signing_key(SECRET)


def resources():
    """Report live resources, including Linux resident memory and open descriptors."""
    tasks = asyncio.all_tasks()
    result = {
        "tasks": len(tasks),
        "sdk_tasks": sum(t.get_name().startswith("qq-v2-") for t in tasks),
    }
    if sys.platform == "linux":
        pages = Path("/proc/self/statm").read_text().split()[1]
        result["rss_bytes"] = int(pages) * os.sysconf("SC_PAGE_SIZE")
        result["fds"] = len(os.listdir("/proc/self/fd"))
    return result


async def deliver(session, url, seq, confirmed):
    body = sample(seq)
    stamp = str(int(time.time()))
    headers = {
        "X-Bot-Appid": "app",
        "X-Signature-Timestamp": stamp,
        "X-Signature-Ed25519": KEY.sign(stamp.encode() + body).hex(),
    }

    async def post():
        async with session.post(url, data=body, headers=headers) as response:
            if response.status != 200 or await response.json() != {"op": 12}:
                raise RuntimeError(f"Webhook rejected event {seq}: {response.status}")
            if confirmed() != seq:
                raise RuntimeError("delivery acknowledged before reply completed")

    await asyncio.gather(post(), post())


async def main(args):
    started = time.monotonic()
    deadline = started + (args.seconds or 0)
    requests = confirmed = tokens = 0
    peak_lag = 0.0

    async def serve(request):
        nonlocal tokens, requests
        data = await request.json()
        if request.path == "/app/getAppAccessToken":
            tokens += 1
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        requests += 1
        expected = "groups/g" if requests % 2 else "users/u"
        if (
            request.path != f"/v2/{expected}/messages"
            or data["msg_id"] != f"m-{requests}"
            or data["msg_seq"] != 1
        ):
            raise web.HTTPBadRequest()
        return web.json_response({"id": f"reply-{requests}"})

    async def reply(event):
        nonlocal confirmed
        sent = await event.reply("ok")
        confirmed += 1
        if sent.id != f"reply-{confirmed}":
            raise RuntimeError("reply out of order")

    def report(stage, **extras):
        row = {
            "stage": stage,
            "seconds": round(time.monotonic() - started, 3),
            "replies": confirmed,
            "tokens": tokens,
            "max_lag_ms": round(peak_lag * 1000, 3),
            **resources(),
            **extras,
        }
        print(json.dumps(row), flush=True)

    report("start")
    async with upstream(serve) as base:
        for cycle in range(1, (args.cycles or 1) + 1):
            client = Client("app", SECRET, event_mode="typed")
            client.http._factory = lambda: MappedSession(base)
            client.on_group_at_message_create = client.on_c2c_message_create = reply
            try:
                host, port = await client.start_webhook(port=0)
                url = f"http://{host}:{port}/qq"
                async with aiohttp.ClientSession() as session:
                    while True:
                        seq = confirmed + 1
                        await asyncio.wait_for(
                            deliver(session, url, seq, lambda: confirmed), 10
                        )
                        if requests != seq or confirmed != seq:
                            raise RuntimeError("duplicate or missing reply")
                        if args.cycles:
                            break
                        if seq == 1 or seq % 60 == 0:
                            report("running", slots=len(client.api.reply_sequencer))
                        target = min(started + seq, deadline)
                        await asyncio.sleep(max(0, target - time.monotonic()))
                        peak_lag = max(peak_lag, time.monotonic() - target)
                        if time.monotonic() >= deadline:
                            break
            finally:
                await client.close()
            if args.cycles and (cycle == 1 or cycle % 100 == 0):
                report("closed", cycle=cycle)
    if resources()["sdk_tasks"] or tokens < (args.cycles or 1):
        raise RuntimeError("incomplete shutdown or missing token request")
    report("finished")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument("--cycles", type=int)
    duration.add_argument("--seconds", type=int)
    options = parser.parse_args()
    if (options.cycles or options.seconds or 0) <= 0:
        parser.error("duration must be positive")
    asyncio.run(main(options))
