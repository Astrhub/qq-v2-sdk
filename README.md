# qq-v2-sdk

**English** | [简体中文](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.zh-CN.md)

An async Python SDK for the QQ Bot API v2. Use HTTP to call the API and receive events over WebSocket or Webhook. Requires Python 3.10 or later and runs without AstrBot.

The SDK covers 102 HTTP endpoints and 62 event types, including `READY` and `RESUMED`. The catalog also lists two deprecated endpoints as excluded. QQ determines which endpoints your bot can use.

## Installation

```bash
pip install qq-v2-sdk
```

## Quickstart

[Documentation](https://astrhub.github.io/qq-v2-sdk/) · [Examples](https://github.com/Astrhub/qq-v2-sdk/tree/main/examples/)

Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment. Enable group mentions in the QQ Bot developer console, then run this script and mention the bot in a group.

```python
import os
from qq_v2_sdk import Client, Intents, RawEnvelope

client = Client(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"], intents=Intents.default())


@client.event
async def on_group_at_message_create(event: RawEnvelope) -> None:
    data = event.payload["d"]
    await client.api.post_group_message(data["group_openid"], content="Hello!", msg_id=data["id"])


client.run()
```

Handlers receive a `RawEnvelope`. Use `await client.start()` instead of `client.run()` inside an event loop. See [ws_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/ws_bot.py) for group and C2C replies.

## Low-level transports for framework adapters

Use `QQAPI` directly if your framework manages connections. For WebSocket events, pass the transport, an async receiver and an `IdentifyBudget` to `GatewayGroup`.

```python
import asyncio
import os
from qq_v2_sdk import HTTPTransport, QQAPI, RobotKey, TransportIdentity


async def main():
    identity = TransportIdentity(RobotKey(os.environ["QQ_APP_ID"]))
    http = HTTPTransport(identity, os.environ["QQ_APP_SECRET"])
    try:
        print(await QQAPI(http).me())
    finally:
        await http.close()


asyncio.run(main())
```

## Webhook

Reuse the client and handlers above **without** calling `client.run()`. Register this route as an HTTPS POST endpoint and close the client on shutdown. See [webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py).

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request):
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

The SDK waits for the handler before acknowledging an event. Persist it before returning if needed. The application owns deduplication: `operation_id` correlates errors, and a write with an unknown outcome must not be replayed automatically.

## License

Licensed under [Apache-2.0](https://github.com/Astrhub/qq-v2-sdk/blob/main/LICENSE). See [NOTICE](https://github.com/Astrhub/qq-v2-sdk/blob/main/NOTICE) for trademark terms.
