# 快速开始

使用 `pip install qq-v2-sdk` 安装 SDK。如果已经下载源码，也可以在仓库根目录运行 `pip install -e .` 进行可编辑安装。

请先设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，再到 QQ 开放平台开通所需的事件。下面的示例相互独立，在仓库根目录选择一个运行即可。

## WebSocket 群聊与单聊

运行 `python examples/ws_bot.py` 后，在群里 @ 机器人，或给它发一条单聊消息。

回复时，把收到的消息 ID（`d.id`）传给 `msg_id`，不要使用外层事件 ID。群聊回复发往 `d.group_openid` 指定的群，单聊回复发给 `d.author.user_openid` 对应的用户。

~~~python
--8<-- "examples/ws_bot.py"
~~~

## Webhook 回调接入

运行 `python examples/webhook_aiohttp.py`，通过反向代理把公网 HTTPS 地址收到的 POST 请求转发到 `http://127.0.0.1:8080/qq`，再到 QQ 开放平台登记公网地址。为了让 SDK 正确验签，代理需要保留请求头和原始请求体。

Web 服务器直接接收事件，因此不需要调用 `client.run()`。HTTP 响应只确认收到了事件。如果收到的是互动事件，还需要向 QQ 单独应答。

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## 媒体和图文卡片

先确认机器人有发送图片和图文卡片的权限，再将 `QQ_IMAGE_URL` 设为 QQ 可访问的 HTTPS 图片地址。图片格式须为 PNG 或 JPEG。运行 `python examples/media_and_cards.py` 后，在群里 @ 机器人并发送 `/demo`。

机器人先回复一张图文卡片，再调用 QQ 富媒体接口上传图片，获取 `file_info` 后用它发送图片。两条回复共用原消息的 `msg_id`，但各自的 `msg_seq` 不同。

~~~python
--8<-- "examples/media_and_cards.py"
~~~
