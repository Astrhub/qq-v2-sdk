# 快速开始

运行 `pip install qq-v2-sdk` 安装 SDK。如果已经下载源码，可以在仓库根目录运行 `pip install -e .`。

设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，并在 QQ 开放平台开通对应事件。以下示例相互独立，在仓库根目录选择一个运行。

## WebSocket 群聊与单聊

运行 `python examples/ws_bot.py`，然后在群里 @ 机器人或发送单聊消息。回复时使用消息 ID（`d.id`），而不是外层事件 ID。群聊目标是 `d.group_openid`，单聊目标是 `d.author.user_openid`。

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Webhook 回调接入

运行 `python examples/webhook_aiohttp.py`。用反向代理把公网 HTTPS 地址收到的 POST 请求转发到 `http://127.0.0.1:8080/qq`，并在 QQ 开放平台登记公网地址。代理需要保留请求头和原始请求体，以便 SDK 验签。

使用 Webhook 时不需要调用 `client.run()`。HTTP 确认只表示已收到事件，互动事件还需要单独应答。

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## 媒体和图文卡片

把 `QQ_IMAGE_URL` 设为 QQ 可访问的 HTTPS 图片地址，图片格式为 PNG 或 JPEG。运行 `python examples/media_and_cards.py`，然后在群里 @ 机器人并发送 `/demo`。机器人需要有发送图文卡片和图片的权限。

示例先发送图文卡片，再让 QQ 转存图片，最后用返回的 `file_info` 回复图片。两条回复共用原消息 ID，序号不同。

~~~python
--8<-- "examples/media_and_cards.py"
~~~
