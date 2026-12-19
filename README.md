# qq-v2-sdk

**English** | [简体中文](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.zh-CN.md)

`qq-v2-sdk` is an asyncio library for building QQ bots with Python 3.10 or later.

- 102 HTTP endpoints and 62 event types from the QQ Bot API v2.
- Fully asynchronous HTTP requests and automatic sharding for WebSocket connections.
- Use the built-in webhook server or plug into an existing HTTP app; the SDK verifies signatures with Ed25519. See [webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py).
- A high-level `Client` for event handlers and direct access to `QQAPI` and `HTTPTransport` for framework integrations.
- Register independent listeners with `client.listen()`, check them with `client.has_listener()` and wait for matching events with `client.wait_for()`. See [listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py).
- Parse typed events with `parse_event()` and handle unknown or malformed events with `on_unknown_event` in typed mode.
- Stream C2C replies with `C2CMessage.reply_stream()`.
- Call new QQ OpenAPI endpoints with `QQAPI.request()` and pass new fields to supported methods with `extra_body` or `extra_query`.
- Inline type hints and a `py.typed` marker for type checkers.
- An immutable `TransportConfig` to tune HTTP connection pooling, concurrency limits, timeouts and an optional HTTP(S) proxy.
- Use typed builders for Markdown, templates, image-text cards, Embed, Ark, buttons and keyboards. Pass them directly or call `.to_dict()`. Buttons can include a hint for older clients.
- Send images, audio, video and files by URL, byte buffer or local path with `send_group_media()`, `send_c2c_media()` or `reply(file=...)`. The SDK snapshots mutable buffers and reads files in bounded chunks.
- Compute the checksum once for concurrent uploads of the same file. Optionally reuse upload receipts for the same destination while sending each message separately.

## Installation

```bash
pip install qq-v2-sdk
```

## Quickstart

[Documentation](https://qq-v2-sdk.astrhub.org/) · [Examples](https://github.com/Astrhub/qq-v2-sdk/tree/main/examples/)

This bot replies when someone mentions it in a group. Set the `QQ_APP_ID` and `QQ_APP_SECRET` environment variables and enable group mentions in the QQ Bot developer console before running the script.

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

By default, each handler receives a `RawEnvelope` containing the original event; `event_mode="typed"` gives dedicated handlers typed objects. If your application already has an event loop, use `await client.start()` instead of `client.run()`. Use `on_raw_event` to inspect every dispatch before event-specific handlers, and `Intents.from_raw()` for an explicit 32-bit mask. For a bot that also replies to direct messages, see [ws_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/ws_bot.py).

## Low-level transports for framework adapters

If your framework manages its own connections, pass an `HTTPTransport` to `QQAPI` to call endpoints directly. The example below fetches the bot’s profile. To receive WebSocket events as well, pass the same transport, an async event receiver and an `IdentifyBudget` to `GatewayGroup`.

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

To receive events over HTTPS instead of WebSocket, reuse the `Client` and handlers from the quickstart but omit `client.run()`. Register the callback below as a POST route and close the client when the server shuts down. See [webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py) for a complete aiohttp application.

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request):
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

See [Concepts](https://qq-v2-sdk.astrhub.org/concepts/) for details on event delivery and retry timing. Errors are grouped into `V2Error` subclasses, so you can handle authentication, rate limits and passive replies separately. An HTTP acknowledgement confirms delivery only. For interaction events of type 11 or 12, call `await event.ack()` separately.

Maintained by the Astrhub community, `qq-v2-sdk` works with any asyncio application and requires no bot framework.

## License

Licensed under [Apache-2.0](https://github.com/Astrhub/qq-v2-sdk/blob/main/LICENSE). See [NOTICE](https://github.com/Astrhub/qq-v2-sdk/blob/main/NOTICE) for trademark terms.
