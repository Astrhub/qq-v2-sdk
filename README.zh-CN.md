# qq-v2-sdk

[English](README.md) | **简体中文**

QQ 官方机器人 API v2 的异步 Python SDK，支持 Python 3.10 及以上版本，不依赖 AstrBot。
协议目录覆盖 102 个 HTTP 目标（另有 2 个废弃接口标记为排除）和 62 种事件（60 种业务事件、READY、RESUMED）。实际权限以 QQ 返回为准。

## 安装

```bash
pip install qq-v2-sdk
```

## 快速开始

[文档站](https://astrhub.github.io/qq-v2-sdk/zh/) · [示例](examples/)

设置环境变量 `QQ_APP_ID` 和 `QQ_APP_SECRET`，在 QQ 开放平台开通群聊 @ 事件。运行下面的脚本，然后在群里 @ 机器人。

```python
import os
from qq_v2_sdk import Client, Intents, RawEnvelope

client = Client(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"], intents=Intents.default())


@client.event
async def on_group_at_message_create(event: RawEnvelope) -> None:
    data = event.payload["d"]
    await client.api.post_group_message(data["group_openid"], content="Hello!", msg_id=data["id"])


client.run()
```

回调接收 `RawEnvelope`。如果已有事件循环，请用 `await client.start()` 代替 `client.run()`。群聊与单聊回复见 [ws_bot.py](examples/ws_bot.py)。

## 底层传输直连（适合框架适配器）

如果框架自行管理连接，可以直接使用 `QQAPI`。接收 WebSocket 事件时，把传输实例、异步接收器和 `IdentifyBudget` 传给 `GatewayGroup`。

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

复用上面的客户端和回调，去掉 `client.run()`。把此路由注册为 HTTPS POST 回调，退出时关闭客户端。完整示例见 [webhook_aiohttp.py](examples/webhook_aiohttp.py)。

```python
from aiohttp import web

hook = client.create_webhook()


async def callback(request):
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)
```

SDK 等回调成功返回后才确认事件。需要持久化时，请在返回前保存事件。应用自行管理去重和发送账本；`operation_id` 用于关联错误，遇到 `result_unknown` 不要自动重发。

## 许可

采用 [Apache-2.0](LICENSE) 许可。商标使用说明见 [NOTICE](NOTICE)。
