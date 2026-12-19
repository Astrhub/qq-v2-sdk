# 快速开始

使用 `pip install qq-v2-sdk` 安装 SDK。如果已经下载源码，也可以在仓库根目录运行 `pip install -e .` 进行可编辑安装。

请先设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，再到 QQ 开放平台开通所需的事件。下面的示例相互独立，在仓库根目录选择一个运行即可。

## WebSocket 群聊与单聊

运行 `python examples/ws_bot.py` 后，在群里 @ 机器人，或给它发一条单聊消息。

使用 `event_mode="typed"` 时，调用 `await event.reply(text)` 就能回复原群或单聊用户。SDK 会把 `d.id` 作为 `msg_id`，并自动分配 `msg_seq`。

~~~python
--8<-- "examples/ws_bot.py"
~~~

## 内置 Webhook 服务

用 `client.run_webhook()` 启动服务并阻塞运行。如果已有事件循环，请用 `await client.start_webhook()`，绑定成功后会返回 `(host, port)`。服务默认在 `http://127.0.0.1:8080/qq` 接收 POST 请求。

请通过反向代理公开 HTTPS 地址，或传入服务端 `ssl_context`。QQ 的公网回调端口只支持 80、443、8080 或 8443，内网绑定地址不受此限制。

~~~python
--8<-- "examples/webhook_bot.py"
~~~

## Webhook 回调接入

运行 `python examples/webhook_aiohttp.py`，通过反向代理把公网 HTTPS 地址收到的 POST 请求转发到 `http://127.0.0.1:8080/qq`，再到 QQ 开放平台登记公网地址。为了让 SDK 正确验签，代理需要保留请求头和原始请求体。

Web 服务器直接接收事件，因此不需要调用 `client.run()`。HTTP 响应只确认收到了事件。类型为 11 或 12 的互动还需要单独应答。类型化模式下调用 `await event.ack()`，原始模式下调用 `await client.api.on_interaction_result(event.payload["d"]["id"], 0)`。

~~~python
--8<-- "examples/webhook_aiohttp.py"
~~~

## 媒体和图文卡片

先确认机器人有发送图片和图文卡片的权限，再将 `QQ_IMAGE_URL` 设为 QQ 可访问的 HTTPS 图片地址。图片格式须为 PNG 或 JPEG。运行 `python examples/media_and_cards.py` 后，在群里 @ 机器人并发送 `/demo`。

机器人先回复一张图文卡片，再调用 QQ 富媒体接口上传图片，获取 `file_info` 后用它发送图片。两条回复共用原消息的 `msg_id`，但各自的 `msg_seq` 不同。

~~~python
--8<-- "examples/media_and_cards.py"
~~~
