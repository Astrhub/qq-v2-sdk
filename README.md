# qq-v2-sdk

**English** | [简体中文](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.zh-CN.md)

`qq-v2-sdk` is an asyncio library for building QQ bots on Python 3.10 and later.

- **Broad API v2 coverage and forward compatibility**: Covers 97 native HTTP endpoints and 62 event types from the QQ Bot API v2, with `QQAPI.request()`, `extra_body`, `extra_query`, and `Intents.from_raw()` for newly opened endpoints, fields, and subscription bits.
- **Flexible transports**: Provides pooled async HTTP requests, automatic or manual WebSocket sharding, a built-in Webhook server ([webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py)), and an embeddable Ed25519 Webhook handler ([webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py)).
- **Layered architecture**: Offers a high-level `Client` for bot applications alongside direct access to `QQAPI` and `HTTPTransport` for framework adapters.
- **Typed events and non-blocking listeners**: Decodes immutable event models via `event_mode="typed"` or `parse_event()`, exposes `on_raw_event` and `on_unknown_event` hooks, and supports independent `client.listen()` and `client.wait_for()` subscriptions ([listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py)).
- **Replies, builders, and rich media**: Supports passive replies with automatic `msg_seq` tracking, streamed C2C replies (`reply_stream()`), typed message builders (`Markdown`, `TuwenCard`, `Embed`, `Ark`, `Button`, `KeyboardBuilder`), and two-step media sends from URLs, byte buffers, or local files with bounded chunk uploads and optional receipt caching.
- **[Interactive buttons](https://github.com/Astrhub/qq-v2-sdk/blob/main/docs/api.md#confirmation-callback-groups-and-image-selection)** let users confirm an action (`modal`), choose one callback from a group (`group_id`), or open the mobile QQ image picker in a C2C chat (`anchor=1`).
- **Static typing, structured errors, and tuning**: Ships inline type annotations (`py.typed`), `V2Error` subclasses with write-phase tracking, and an immutable `TransportConfig` for connection pools, concurrency limits, timeouts, and HTTP(S) proxies.

## Installation

```bash
pip install qq-v2-sdk
```

## Quickstart

[Documentation](https://qq-v2-sdk.astrhub.org/) · [Examples](https://github.com/Astrhub/qq-v2-sdk/tree/main/examples/)

The example below replies when someone mentions the bot in a group. Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment and enable group mentions in the QQ Bot developer console before running the script.

```python
import os
from qq_v2_sdk import Client, GroupMessage, Intents

client = Client(
    os.environ["QQ_APP_ID"],
    os.environ["QQ_APP_SECRET"],
    intents=Intents.default(),
    event_mode="typed",
)


@client.event
async def on_group_at_message_create(event: GroupMessage) -> None:
    await event.reply("Hello!")


client.run()
```

Handlers receive a `RawEnvelope` by default, or typed event models when `event_mode="typed"` is set. Inside an existing event loop, call `await client.start()` instead of `client.run()`. For a bot that replies to both group mentions and C2C messages while observing raw dispatches, see [ws_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/ws_bot.py).

## Webhook

To receive events over HTTPS instead of WebSocket, call `client.run_webhook()` to run the built-in server, or embed `client.create_webhook()` into an existing web application and close the client on shutdown. See [webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py) and [webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py) for complete setups.

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request: web.BaseRequest) -> web.Response:
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

An HTTP response acknowledges callback delivery only. For interaction events of type 11 or 12, call `await event.ack()` separately within the interaction deadline. See [Concepts](https://qq-v2-sdk.astrhub.org/concepts/) for delivery ordering, error subclasses, and write retry safety.

## Low-level transports for framework adapters

If your framework schedules its own writes, use `build_group_message_request` or another [message request builder](https://github.com/Astrhub/qq-v2-sdk/blob/main/docs/api.md#building-message-requests) to prepare a `RequestSpec` without credentials or network access.

If your framework manages its own lifecycle and connections, pass an `HTTPTransport` to `QQAPI` to call endpoints directly. To receive WebSocket events without `Client`, pass the same transport, an async event receiver, and an `IdentifyBudget` to `GatewayGroup`.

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

Maintained by the Astrhub community, `qq-v2-sdk` works with any asyncio application and requires no bot framework.

## License

Licensed under [Apache-2.0](https://github.com/Astrhub/qq-v2-sdk/blob/main/LICENSE). See [NOTICE](https://github.com/Astrhub/qq-v2-sdk/blob/main/NOTICE) for trademark terms.
