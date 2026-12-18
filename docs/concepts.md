# Concepts · 核心概念

## Intents · 事件订阅

WebSocket subscriptions select whole families. `Intents.default()` enables public guild messages, group and C2C events, and interactions. `READY` and `RESUMED` need no bit. `Intents.all()` does not grant API permissions.

群聊和单聊共用一个订阅位。用小写事件族名切换布尔属性，也可以从事件名创建掩码。先设置订阅再构造客户端，之后修改原对象不会改变客户端。Webhook 的事件订阅由 QQ 开放平台管理。

~~~python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected & ~messages
print(int(selected))
~~~

## Dispatch and shards · 分发与分片

Each async `on_<event_lower>` receives one `RawEnvelope`. A decorator replaces the matching subclass handler on that instance. Keep callbacks short: the SDK waits for them before advancing the sequence or acknowledging the Webhook. Store events before returning if you need durable delivery.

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

Use `run()` for a synchronous entry point or `await start()` in an existing event loop. Entering the context opens HTTP only. Closing the client also stops its Webhook. Create a new client after shutdown.

## Errors and idempotency · 错误与幂等

`V2Error.code` identifies the SDK error. Inspect `http_status`, `business_code`, `trace_id` and `phase` separately. An explicit HTTP 401 permits one token refresh. A write with an unknown outcome is not automatically replayed.

- `not_sent`: The request was not sent. 修正参数或连接问题后再决定是否重试。
- `rejected`: QQ rejected the request. 按业务错误码处理，限流时参考 `retry_after`。
- `partial`: Only some changes succeeded. 先核对 `details`，不要重放整个批次。
- `result_unknown`: Delivery is uncertain. 先核对上游结果，不要自动重发。

`operation_id` correlates write errors; it does not persist requests or deduplicate them. Track the target, payload and outcome in your application. For distinct replies to one message, keep the same `msg_id` and choose different `msg_seq` values.

应用需要自行保存操作标识、目标、请求摘要和结果。相同的 `operation_id` 不会阻止再次发送，不能替代 QQ 的回复序号。
