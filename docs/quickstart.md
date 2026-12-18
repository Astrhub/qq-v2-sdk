# Quickstart

Install the SDK with `pip install qq-v2-sdk`. If you’re working from a local checkout, run `pip install -e .` in the repository root instead.

Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment, then enable the events you need in the QQ Bot developer console. Each example runs independently from the repository root.

## WebSocket replies

Run `python examples/ws_bot.py`, then mention the bot in a group or send it a direct message.

To reply, pass the incoming message ID (`d.id`) as `msg_id`, not the ID of the outer event. Address group replies to `d.group_openid` and direct replies to `d.author.user_openid`.

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Webhook

Run `python examples/webhook_aiohttp.py` and configure a reverse proxy to forward HTTPS POST requests to `http://127.0.0.1:8080/qq`. Register the public HTTPS URL in the QQ Bot developer console. The proxy must preserve the headers and raw request body so the SDK can verify the signature.

The web server receives events directly, so you don’t need `client.run()`. An HTTP acknowledgement confirms delivery only. If the event is an interaction, send a separate response to QQ.

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## Media and cards

Make sure the bot can send both images and cards. Set `QQ_IMAGE_URL` to a public HTTPS URL for a PNG or JPEG image, then run `python examples/media_and_cards.py`. Mention the bot in a group and include `/demo` in your message.

The bot replies with a card, uploads the image through QQ’s rich media API and uses the returned `file_info` to send the image as a second reply. Both replies refer to the same `msg_id`, but each has its own `msg_seq`.

~~~python
--8<-- "examples/media_and_cards.py"
~~~
