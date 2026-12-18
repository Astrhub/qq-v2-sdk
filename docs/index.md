# qq-v2-sdk

`qq-v2-sdk` brings the QQ Bot API v2 to Python 3.10 and later, with async access to 102 HTTP endpoints and 62 event types.

For a new bot, start with `Client`: it manages connections and calls your handlers when events arrive. If you’re integrating with a framework that already manages connections, use `QQAPI` with `HTTPTransport` directly.

- [Quickstart](quickstart.md) — Reply to group mentions and direct messages, receive webhooks, and send images and cards.
- [Concepts](concepts.md) — Choose events, configure shards and decide when it’s safe to retry a request.
- [API reference](api.md) — Look up parameters and return types for the client, QQ endpoints and transports.
- [Changelog](changelog.md) — See what changed in each version.

[README](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.md) · [QQ Bot API v2](https://bot.q.qq.com/wiki/develop/api-v2/)
