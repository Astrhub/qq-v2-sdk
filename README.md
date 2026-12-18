# qq-v2-sdk

QQ 官方机器人 API v2 的异步 Python SDK，支持 Python 3.10 及以上版本，不依赖 AstrBot。
协议目录覆盖 102 个 HTTP 目标（另有 2 个废弃接口标记为排除）和 62 种事件（60 种业务事件、READY、RESUMED）。实际权限以 QQ 返回为准。

```bash
pip install qq-v2-sdk
```

## HTTP 和 WebSocket

导入名为 `qq_v2_sdk`。用环境变量提供应用凭据，在 QQ 开放平台开通对应事件权限。

```python
import asyncio
import os

from qq_v2_sdk import (
    EVENT_INTENTS, GatewayGroup, HTTPTransport, IdentifyBudget,
    QQAPI, RobotKey, TransportIdentity,
)


class Receiver:
    async def accept(self, envelope):
        print(envelope.payload.get("t"))


async def main():
    identity = TransportIdentity(
        RobotKey(os.environ["QQ_APP_ID"]),
        intents=EVENT_INTENTS["GROUP_AT_MESSAGE_CREATE"],
        shard_mode="auto",
    )
    http = HTTPTransport(identity, os.environ["QQ_APP_SECRET"])
    try:
        print(await QQAPI(http).me())
        await GatewayGroup(http, Receiver(), IdentifyBudget()).run()
    finally:
        await http.close()


asyncio.run(main())
```

自动分片默认最多 32 个，可通过 `GatewayGroup(max_auto_shards=...)` 调整。HTTP 和分片连接都可传入 `ssl_context`。默认优先使用已安装的 certifi，否则使用系统 CA。

## Webhook

也可以用 Webhook 接收事件。沿用上面的 `Receiver`，在 QQ 开放平台配置指向此路由的 HTTPS 回调地址。

```python
import os
from aiohttp import web
from qq_v2_sdk import Webhook

hook = Webhook(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"], Receiver())


async def callback(request):
    body, status = await hook.handle(request)
    return web.json_response(body, status=status)


async def cleanup(app):
    await hook.aclose()


app = web.Application()
app.router.add_post("/qq", callback)
app.on_cleanup.append(cleanup)
web.run_app(app)
```

`accept` 成功返回后，SDK 才推进分片序号或确认回调。需要持久化时，请在返回前保存事件。应用自行管理去重和发送账本；`operation_id` 用于关联错误，遇到 `result_unknown` 不要自动重发。

## 许可

采用 [Apache-2.0](LICENSE) 许可。商标使用说明见 [NOTICE](NOTICE)。
