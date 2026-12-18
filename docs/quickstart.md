# Quickstart · 快速开始

Install with `pip install qq-v2-sdk` or run `pip install -e .` from a checkout. Set `QQ_APP_ID` and `QQ_APP_SECRET` in your environment. Enable the corresponding events in the QQ Bot developer console.

安装后设置以上两个环境变量，并在 QQ 开放平台开通所需事件。下列示例各自独立，在仓库根目录选择一个运行。

## WebSocket · 群聊与单聊

Run `python examples/ws_bot.py`. Mention the bot in a group or send a direct message. The reply uses the incoming message ID, not the outer event ID.

在群里 @ 机器人或发送单聊消息。回复用 `d.id`；群聊目标是 `d.group_openid`，单聊目标是 `d.author.user_openid`。

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Webhook · 回调接入

Run `python examples/webhook_aiohttp.py` behind an HTTPS proxy forwarding POST requests to `http://127.0.0.1:8080/qq`. Register the public HTTPS address in the console. Preserve headers and raw request bytes for verification.

将公网 HTTPS 地址转发到本地路由，保留请求头和原始请求体。使用 Webhook 时不需要调用 `client.run()`。签名校验成功后的 HTTP 确认不能代替互动事件的业务应答。

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## Media and cards · 媒体和图文卡片

Set `QQ_IMAGE_URL` to a publicly accessible HTTPS PNG or JPEG URL. Run `python examples/media_and_cards.py` and mention the bot with `/demo`. Your bot needs permission to send both message types.

把 `QQ_IMAGE_URL` 设为 QQ 可访问的 HTTPS 图片地址。示例先发送图文卡片，再让 QQ 转存图片，最后用返回的 `file_info` 回复图片。两条回复共用原消息 ID，序号不同。

~~~python
--8<-- "examples/media_and_cards.py"
~~~
