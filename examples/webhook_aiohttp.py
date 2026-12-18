"""Serve QQ Webhook callbacks behind an HTTPS reverse proxy."""

import os

from aiohttp import web

from qq_v2_sdk import Client, RawEnvelope, Webhook

client = Client(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"])
hook: Webhook = client.create_webhook()


@client.event
async def on_group_at_message_create(event: RawEnvelope) -> None:
    print("Group mention received:", event.message_id)


async def callback(request: web.Request) -> web.Response:
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)


async def cleanup(app: web.Application) -> None:
    await client.close()


app = web.Application()
app.router.add_post("/qq", callback)
app.on_cleanup.append(cleanup)

if __name__ == "__main__":
    web.run_app(app, host="127.0.0.1", port=8080)
