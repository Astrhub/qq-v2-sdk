"""Compare direct media sends with and without cached upload receipts."""

import asyncio
import base64
import time

from _loopback import MappedSession, upstream
from _measure import arguments, measure
from aiohttp import web

from qq_v2_sdk import QQAPI, MediaInput, TransportConfig
from qq_v2_sdk.protocol import RobotKey, TransportIdentity
from qq_v2_sdk.transport.http import HTTPTransport


async def scenario(args, cached):
    data = b"x" * (128 * 1024)
    file = MediaInput.from_bytes(data, name="sample.png")
    uploads = sends = 0
    now = 0

    async def serve(request):
        nonlocal uploads, sends
        body = await request.json()
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path == "/v2/groups/group/files":
            if body["srv_send_msg"] or base64.b64decode(body["file_data"]) != data:
                raise web.HTTPBadRequest()
            uploads += 1
            return web.json_response({"file_info": "local", "ttl": 60})
        if request.path != "/v2/groups/group/messages":
            raise web.HTTPNotFound()
        if body["msg_type"] != 7 or body["media"]["file_info"] != "local":
            raise web.HTTPBadRequest()
        sends += 1
        return web.json_response({"id": str(sends)})

    async def run(count, record):
        nonlocal uploads, sends, now
        now += 61
        uploads = sends = 0
        for i in range(count):
            start = time.perf_counter()
            message = await api.send_group_media("group", file)
            record(time.perf_counter() - start)
            if message.id != str(i + 1):
                raise RuntimeError("unexpected message receipt")
        if sends != count or uploads != (1 if cached else count):
            raise RuntimeError(f"uploads={uploads}, sends={sends}")
        return {"uploads": uploads, "sends": sends, "bytes": len(data)}

    async with upstream(serve) as base:
        transport = HTTPTransport(
            TransportIdentity(RobotKey("app")),
            "fixture-secret",
            clock=lambda: now,
            session_factory=lambda: MappedSession(base),
            transport_config=TransportConfig(media_cache_capacity=int(cached)),
        )
        api = QQAPI(transport)
        try:
            await measure("media_cached" if cached else "media_direct", args, run)
        finally:
            await transport.close()


async def main(args):
    await scenario(args, False)
    await scenario(args, True)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(arguments(100)), 180))
