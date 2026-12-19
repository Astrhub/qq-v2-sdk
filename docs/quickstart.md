# Quickstart

Install the SDK with `pip install qq-v2-sdk`. When working from a local checkout, run `pip install -e .` in the repository root instead.

Before running an example, set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment and enable the required events in the QQ Bot developer console. Each script below runs independently from the repository root.

## WebSocket replies

Run `python examples/ws_bot.py`, then mention the bot in a group or send it a direct message.

With `event_mode="typed"`, `await event.reply(text)` replies to the originating group or C2C conversation, passing `d.id` as `msg_id` and allocating `msg_seq` automatically.

```python
--8<-- "examples/ws_bot.py"
```

## Built-in Webhook server

Call `client.run_webhook()` to run the built-in HTTP server until shutdown, or `await client.start_webhook()` inside an existing event loop to obtain the bound `(host, port)`. By default, the server listens for POST callbacks at `http://127.0.0.1:8080/qq`.

Expose the endpoint over HTTPS behind a reverse proxy, or pass a server-side `ssl_context`. QQ requires the public callback port to be 80, 443, 8080, or 8443; the local bind port is unrestricted.

```python
--8<-- "examples/webhook_bot.py"
```

## Embedded Webhook

Run `python examples/webhook_aiohttp.py` behind an HTTPS reverse proxy that forwards POST requests to `http://127.0.0.1:8080/qq`, then register the public HTTPS URL in the QQ Bot developer console. The proxy must preserve the signature headers and raw request body so Ed25519 verification succeeds.

Because your web server receives requests directly, omit `client.run()` and close the client during application shutdown. An HTTP response acknowledges delivery only; for interaction events of type 11 or 12, call `await event.ack()` in typed mode or `await client.api.on_interaction_result(event.payload["d"]["id"], 0)` in raw mode.

```python
--8<-- "examples/webhook_aiohttp.py"
```

## Media and cards

Ensure the bot has permission to send rich media and cards, set `QQ_IMAGE_URL` to a public HTTPS URL for a PNG or JPEG image, and run `python examples/media_and_cards.py`. Mention the bot in a group with `/demo` at the end of the message.

The bot replies first with a `tuwen` image-text card, then uploads the image through QQ's rich media endpoint to obtain `file_info` and sends the image as a second reply. Both replies reference the same incoming `msg_id` with distinct `msg_seq` values.

```python
--8<-- "examples/media_and_cards.py"
```
