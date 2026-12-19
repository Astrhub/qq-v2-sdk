# 快速开始

使用 `pip install qq-v2-sdk` 安装 SDK。如果从本地源码目录开发，请在仓库根目录执行 `pip install -e .` 进行可编辑安装。

运行示例前，请先设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，并在 QQ 开放平台开通对应事件。以下示例彼此独立，在仓库根目录任选一个运行即可。

## WebSocket 群聊与单聊回复

运行 `python examples/ws_bot.py`，随后在群聊中 @ 机器人，或向机器人发送单聊消息。

启用 `event_mode="typed"` 后，调用 `await event.reply(text)` 即可回复原群聊或单聊用户；SDK 会自动把 `d.id` 作为 `msg_id` 传入，并按消息分配递增的 `msg_seq`。

```python
--8<-- "examples/ws_bot.py"
```

## 内置 Webhook 服务

在同步入口中调用 `client.run_webhook()` 可启动内置 HTTP 服务并阻塞运行；如果已有事件循环，请调用 `await client.start_webhook()` 获取实际绑定的 `(host, port)`。内置服务默认在 `http://127.0.0.1:8080/qq` 接收 POST 回调。

公网接入时请通过反向代理提供 HTTPS，或向服务端传入 `ssl_context`。QQ 要求公网回调端口为 80、443、8080 或 8443，本地监听地址和端口不受此限制。

```python
--8<-- "examples/webhook_bot.py"
```

## 嵌入现有 Web 应用

运行 `python examples/webhook_aiohttp.py`，配置反向代理将公网 HTTPS POST 请求转发至 `http://127.0.0.1:8080/qq`，并在 QQ 开放平台登记公网地址。反向代理必须原样保留签名请求头和原始请求体，以便 SDK 完成 Ed25519 验签。

由于外部 Web 服务器直接接收请求，无需再调用 `client.run()`，在服务器退出时调用 `await client.close()` 即可。HTTP 响应只确认事件投递成功；对于类型 11 或 12 的互动事件，还需在类型化模式下调用 `await event.ack()`，或在原始模式下调用 `await client.api.on_interaction_result(event.payload["d"]["id"], 0)` 单独应答。

```python
--8<-- "examples/webhook_aiohttp.py"
```

## 媒体和图文卡片

确认机器人具备富媒体和图文卡片发送权限后，将环境变量 `QQ_IMAGE_URL` 设为公网可访问的 PNG 或 JPEG HTTPS 图片地址，再运行 `python examples/media_and_cards.py`。在群里 @ 机器人并在消息末尾带上 `/demo`。

机器人会先回复一张图文卡片，再调用群聊富媒体上传接口取得 `file_info`，并用它发出第二条图片回复。两条被动回复共用原消息的 `msg_id`，各自使用不同的 `msg_seq`。

```python
--8<-- "examples/media_and_cards.py"
```
