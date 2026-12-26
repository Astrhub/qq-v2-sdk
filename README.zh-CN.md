# qq-v2-sdk

[English](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.md) | **简体中文**

`qq-v2-sdk` 是面向 Python 3.10 及以上版本的 QQ 官方机器人 API v2 异步开发库。

- **协议覆盖与向前兼容**：内置 QQ 官方机器人 API v2 的 97 个原生 HTTP 接口和 62 种事件，并提供 `QQAPI.request()`、`extra_body`、`extra_query` 和 `Intents.from_raw()`，便于在 SDK 发版前接入新开放的接口、字段和订阅位。
- **多种接入与传输方式**：支持异步 HTTP 连接池、WebSocket 自动或手动分片、内置 Webhook 服务（[webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py)），以及可嵌入现有 HTTP 应用的 Ed25519 验签处理器（[webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py)）。
- **清晰的分层接口**：既可以用高层 `Client` 注册事件回调，也可以在宿主框架中直接组合 `QQAPI` 和 `HTTPTransport`。
- **类型化事件与独立监听**：支持通过 `event_mode="typed"` 或 `parse_event()` 获取不可变事件模型，提供 `on_raw_event` 与 `on_unknown_event` 钩子，并支持非阻塞的 `client.listen()` 和 `client.wait_for()` 监听（[listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py)）。
- **回复、构造器与富媒体**：支持自动分配 `msg_seq` 的被动回复、单聊流式回复（`reply_stream()`）、类型化消息构造器（`Markdown`、`TuwenCard`、`Embed`、`Ark`、`Button`、`KeyboardBuilder`），以及支持 URL、字节缓冲区和本地路径的两段式媒体发送、有界分片上传与可选回执缓存。
- **交互按钮**：用 [`Button`](https://github.com/Astrhub/qq-v2-sdk/blob/main/docs/api.zh.md#二次确认互斥分组与选图) 为操作添加二次确认（`modal`），将互斥回调放入同一组（`group_id`），或让单聊指令唤起手机 QQ 选图器（`anchor=1`）。
- **类型标注、异常分类与传输调优**：附带完整类型标注与 `py.typed` 标记，提供保留写入阶段的 `V2Error` 异常子类，并可通过不可变的 `TransportConfig` 配置连接池、并发上限、超时和 HTTP(S) 代理。

## 安装

```bash
pip install qq-v2-sdk
```

## 快速开始

[文档站](https://qq-v2-sdk.astrhub.org/zh/) · [示例](https://github.com/Astrhub/qq-v2-sdk/tree/main/examples/)

下面的机器人在群聊中有人 @ 它时自动回复。运行脚本前，请先设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，并在 QQ 开放平台开通群聊 @ 事件。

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

事件回调默认接收包含原始载荷的 `RawEnvelope`；设置 `event_mode="typed"` 后，专用回调会收到类型化事件模型。如果宿主应用已经有正在运行的事件循环，请改用 `await client.start()`。同时处理群聊 @ 消息、单聊消息并观察原始事件的完整示例见 [ws_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/ws_bot.py)。

## Webhook 接入

如果通过 HTTPS 回调而不是 WebSocket 接收事件，可以直接调用 `client.run_webhook()` 启动内置服务，也可以调用 `client.create_webhook()` 接入现有 Web 应用并在应用退出时关闭客户端。完整示例见 [webhook_bot.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_bot.py) 和 [webhook_aiohttp.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/webhook_aiohttp.py)。

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request: web.BaseRequest) -> web.Response:
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

HTTP 响应仅确认事件投递成功。收到类型 11 或 12 的互动事件时，还需在时限内单独调用 `await event.ack()` 应答。关于事件确认顺序、异常子类以及写入重试边界，请参阅[核心概念](https://qq-v2-sdk.astrhub.org/zh/concepts/)。

## 底层传输直连（适合框架适配器）

如果框架自行调度消息发送，可以用 `build_group_message_request` 等[消息请求构造函数](https://github.com/Astrhub/qq-v2-sdk/blob/main/docs/api.zh.md#独立构造消息请求)生成 `RequestSpec`。构造时无需凭据，也不会访问网络。

如果框架自行管理连接与生命周期，可以把 `HTTPTransport` 实例传给 `QQAPI` 直接调用接口。如果还需要脱离 `Client` 接收 WebSocket 事件，可以把同一个传输实例、异步事件接收器和 `IdentifyBudget` 传给 `GatewayGroup`。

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

`qq-v2-sdk` 由 Astrhub 社区维护，不绑定特定框架，可用于任何基于 asyncio 的 Python 项目。

## 许可

本项目采用 [Apache-2.0](https://github.com/Astrhub/qq-v2-sdk/blob/main/LICENSE) 许可。商标使用说明见 [NOTICE](https://github.com/Astrhub/qq-v2-sdk/blob/main/NOTICE)。
