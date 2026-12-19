# qq-v2-sdk

[English](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.md) | **简体中文**

`qq-v2-sdk` 是一个基于 asyncio 的 QQ 机器人开发库，适用于 Python 3.10 及以上版本。

- 覆盖 QQ 官方机器人 API v2 的 102 个 HTTP 接口和 62 种事件。
- HTTP 请求全程异步，WebSocket 连接支持自动分片。
- 可使用内置 Webhook 服务或接入现有 HTTP 应用，SDK 使用 Ed25519 校验签名，示例见 [webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py)。
- 可以用 `Client` 注册事件回调，也可以在框架中直接使用 `QQAPI` 和 `HTTPTransport`。
- 用 `client.listen()` 注册独立监听器，用 `client.has_listener()` 查询订阅状态，用 `client.wait_for()` 等待匹配的事件。示例见 [listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py)。
- 用 `parse_event()` 解析事件，在类型化模式下用 `on_unknown_event` 处理未知或异常事件。
- 用 `C2CMessage.reply_stream()` 发送单聊流式回复。
- 可以用 `QQAPI.request()` 调用尚未封装的 QQ OpenAPI 接口，也可以用 `extra_body` 或 `extra_query` 给已有方法传入 QQ 新开放的字段。
- 用类型化构造器创建 Markdown、模板、图文卡片、Embed、Ark、按钮和键盘。可以直接传给消息方法，也可以用 `.to_dict()` 转为字典。按钮还可以设置旧版客户端的提示文案。
- 使用 `send_group_media()`、`send_c2c_media()` 或 `reply(file=...)` 发送图片、音视频和文件。支持 URL、字节缓冲区和本地路径。SDK 会为可变缓冲区创建快照，按块读取文件。
- 同一文件的并发请求共享摘要计算，也可以为同一目标缓存上传回执。每条消息仍单独发送。
- 源码自带类型标注，包内包含供类型检查器识别的 `py.typed` 标记。
- 用不可变的 `TransportConfig` 调整 HTTP 连接池、并发上限、超时和可选的 HTTP(S) 代理。

## 安装

```bash
pip install qq-v2-sdk
```

## 快速开始

[文档站](https://qq-v2-sdk.astrhub.org/zh/) · [示例](https://github.com/Astrhub/qq-v2-sdk/tree/main/examples/)

下面的机器人会在群里有人 @ 它时回复消息。运行脚本前，请设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，并在 QQ 开放平台开通群聊 @ 事件。

```python
import os
from qq_v2_sdk import Client, GroupMessage, Intents

client = Client(
    os.environ["QQ_APP_ID"],
    os.environ["QQ_APP_SECRET"],
    intents=Intents.default(),
    event_mode="typed",
)


@client.event
async def on_group_at_message_create(event: GroupMessage) -> None:
    await event.reply("你好！")


client.run()
```

默认情况下，每个回调都会收到一个包含原始事件的 `RawEnvelope`；设置 `event_mode="typed"` 后，专用回调会收到类型化对象。如果应用已经有事件循环，请用 `await client.start()` 代替 `client.run()`。用 `on_raw_event` 可在专用回调前查看每个分发事件，用 `Intents.from_raw()` 可显式传入 32 位订阅掩码。同时回复群聊和单聊消息的示例见 [ws_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/ws_bot.py)。

## 底层传输直连（适合框架适配器）

如果框架自行管理连接，可以像下面这样把 `HTTPTransport` 实例传给 `QQAPI`，直接获取机器人的资料。要同时接收 WebSocket 事件，请把同一个传输实例、异步事件接收器和 `IdentifyBudget` 传给 `GatewayGroup`。

```python
import asyncio
import os
from qq_v2_sdk import HTTPTransport, QQAPI, RobotKey, TransportIdentity


async def main():
    identity = TransportIdentity(RobotKey(os.environ["QQ_APP_ID"]))
    http = HTTPTransport(identity, os.environ["QQ_APP_SECRET"])
    try:
        print(await QQAPI(http).me())
    finally:
        await http.close()


asyncio.run(main())
```

## Webhook 接入

如果希望通过 HTTPS 回调接收事件，可以沿用快速开始中的 `Client` 和事件处理函数，去掉 `client.run()`。把下面的回调注册为 POST 路由，并在服务器退出时关闭客户端。完整的 aiohttp 示例见 [webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py)。

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request):
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

关于事件确认和重试时机，请参阅[核心概念](https://qq-v2-sdk.astrhub.org/zh/concepts/)。SDK 用 `V2Error` 的子类区分错误类别，你可以分别处理鉴权、限流和被动回复错误。HTTP 响应只确认收到了事件。类型 11 和 12 的互动事件还需要另调用 `await event.ack()` 应答。

`qq-v2-sdk` 由 Astrhub 社区维护，不绑定特定框架，可用于任何基于 asyncio 的 Python 项目。

## 许可

本项目采用 [Apache-2.0](https://github.com/Astrhub/qq-v2-sdk/blob/main/LICENSE) 许可。商标使用说明见 [NOTICE](https://github.com/Astrhub/qq-v2-sdk/blob/main/NOTICE)。
