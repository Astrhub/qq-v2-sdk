# Quickstart

Install with `pip install qq-v2-sdk` or run `pip install -e .` from a checkout. Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment. Enable the corresponding events in the QQ Bot developer console.

Run one example at a time from the repository root.

## WebSocket replies

Run `python examples/ws_bot.py`. Mention the bot in a group or send a direct message. The reply uses the incoming message ID, not the outer event ID.

Use `d.id` to reply. The target is `d.group_openid` in a group and `d.author.user_openid` in a direct message.

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Webhook

Run `python examples/webhook_aiohttp.py` behind an HTTPS proxy forwarding POST requests to `http://127.0.0.1:8080/qq`. Register the public HTTPS address in the console. Preserve headers and raw request bytes for verification.

Do not call `client.run()` in Webhook mode. The HTTP acknowledgement confirms receipt, not the business result of an interaction.

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## Media and cards

Set `QQ_IMAGE_URL` to a publicly accessible HTTPS PNG or JPEG URL. Run `python examples/media_and_cards.py` and mention the bot with `/demo`. Your bot needs permission to send both message types.

The bot sends a card, uploads the image through QQ, then sends the returned `file_info` in a second reply. The two replies use the same message ID with different sequence numbers.

~~~python
--8<-- "examples/media_and_cards.py"
~~~
