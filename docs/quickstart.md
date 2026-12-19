# Quickstart

Install the SDK with `pip install qq-v2-sdk`. If you’re working from a local checkout, run `pip install -e .` in the repository root instead.

Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment, then enable the events you need in the QQ Bot developer console. Each example runs independently from the repository root.

## WebSocket replies

Run `python examples/ws_bot.py`, then mention the bot in a group or send it a direct message.

With `event_mode="typed"`, `await event.reply(text)` sends a reply to the original group or user. It uses `d.id` as `msg_id` and assigns `msg_seq` automatically.

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Built-in Webhook server

Run `client.run_webhook()` to serve until shutdown. In an existing event loop, `await client.start_webhook()` returns the bound `(host, port)`. By default the server accepts POST requests at `http://127.0.0.1:8080/qq`.

Publish it over HTTPS through a reverse proxy, or pass a server `ssl_context`. QQ requires the public callback port to be 80, 443, 8080 or 8443; the local bind address is not restricted.

~~~python
--8<-- "examples/webhook_bot.py"
~~~

## Webhook

Run `python examples/webhook_aiohttp.py` and configure a reverse proxy to forward HTTPS POST requests to `http://127.0.0.1:8080/qq`. Register the public HTTPS URL in the QQ Bot developer console. The proxy must preserve the headers and raw request body so the SDK can verify the signature.

The web server receives events directly, so you don’t need `client.run()`. An HTTP acknowledgement confirms delivery only. For interaction types 11 and 12, use `await event.ack()` in typed mode or `await client.api.on_interaction_result(event.payload["d"]["id"], 0)` in raw mode.

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## Media and cards

Make sure the bot can send both images and cards. Set `QQ_IMAGE_URL` to a public HTTPS URL for a PNG or JPEG image, then run `python examples/media_and_cards.py`. Mention the bot in a group and include `/demo` in your message.

The bot replies with a card, uploads the image through QQ’s rich media API and uses the returned `file_info` to send the image as a second reply. Both replies refer to the same `msg_id`, but each has its own `msg_seq`.

~~~python
--8<-- "examples/media_and_cards.py"
~~~
