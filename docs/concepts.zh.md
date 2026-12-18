# 核心概念

## 事件订阅

WebSocket 按事件族订阅。群聊和单聊共用一个订阅位。`Intents.default()` 默认订阅公开频道消息、群聊和单聊事件，以及互动事件。`READY` 和 `RESUMED` 不需要订阅位。`Intents.all()` 选中所有事件族，但不会授予额外的接口权限。

可以用小写事件族名设置布尔属性，也可以从事件名创建掩码。先设置订阅再构造客户端，之后修改原对象不会改变客户端。Webhook 的事件订阅由 QQ 开放平台管理。

~~~python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected & ~messages
print(int(selected))
~~~

## 事件分发与分片

每个 `on_<事件名小写>` 异步回调接收一个 `RawEnvelope`。在实例上用 `@client.event` 注册回调后，该实例会优先使用注册的函数，不再调用子类的同名方法。

SDK 等回调成功返回后才推进分片序号或确认 Webhook 事件。需要持久化时，请在回调返回前保存事件，避免在回调中执行耗时工作。

自动模式按 QQ 建议的数量建连，默认上限为 32。超出上限时抛出 `shard_capacity`，不会只启动部分分片。手动模式用 `shard=(index, count)` 指定一个从 0 开始的分片。每个分片有自己的序号，同一组共享 Identify 预算。

~~~python
import os
from qq_v2_sdk import Client, RawEnvelope


class Bot(Client):
    async def on_ready(self, event: RawEnvelope) -> None:
        print(event.shard)


async def serve():
    async with Bot(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"],
                   shard_mode="manual", shard=(0, 1)) as bot:
        await bot.start()
~~~

同步程序用 `run()` 启动，已有事件循环时用 `await start()`。进入异步上下文时只打开 HTTP 连接池。关闭客户端时会一并停止它的 Webhook。如果需要重新启动，请新建客户端。

## 错误与幂等

`V2Error.code` 表示 SDK 错误。排查时请分别查看 HTTP 状态码 `http_status`、QQ 业务错误码 `business_code`、请求跟踪号 `trace_id` 和执行阶段 `phase`。明确收到 HTTP 401 时，SDK 可以刷新一次令牌。

- `not_sent`：请求尚未发出。修正参数或连接问题后再决定是否重试。
- `rejected`：QQ 拒绝了请求。按业务错误码处理，限流时参考 `retry_after`。
- `partial`：只有部分操作成功。先核对 `details`，不要重放整个批次。
- `result_unknown`：发送结果不确定。先核对 QQ 端的结果，不要自动重发。

`operation_id` 用于关联写入错误，不能阻止重复发送。应用需要自行保存操作标识、目标、请求摘要和结果。对同一条消息发送不同回复时，保留相同的 `msg_id`，并分别指定不同的 `msg_seq`。
