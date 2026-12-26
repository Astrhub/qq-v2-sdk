# qq-v2-sdk

`qq-v2-sdk` brings the QQ Bot API v2 to Python 3.10 and later, with async access to 97 native HTTP endpoints and 62 event types.

For a standalone bot, start with `Client`: it manages HTTP, WebSocket, and Webhook lifecycles and dispatches events to your handlers. If you are integrating with a framework that manages its own connections, pair `QQAPI` with `HTTPTransport` directly.

- [Quickstart](quickstart.md) — Reply to group mentions and C2C messages over WebSocket, serve Webhooks, and send images and cards.
- [Concepts](concepts.md) — Configure event intents and shards, register non-blocking listeners, and handle errors without duplicating writes.
- [API reference](api.md) — Look up event models, reply helpers, media uploads, message builders, `QQAPI` methods, and transport options.
- [Changelog](changelog.md) — Track new features and fixes across releases.

[README](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.md) · [QQ Bot API v2](https://bot.q.qq.com/wiki/develop/api-v2/)
