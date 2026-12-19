# 核心概念

## 事件订阅

WebSocket 按事件族订阅。比如，群聊和单聊共用一个订阅位，所以即使只指定 `C2C_MESSAGE_CREATE`，也会同时订阅群聊事件。`Intents.default()` 包含公开频道消息、群聊和单聊事件，以及互动事件。`READY` 和 `RESUMED` 属于连接事件，无需订阅。

你可以设置 `intents.interaction` 这样的布尔属性来选择事件族，也可以把事件名传给 `Intents.from_events()`。请在创建客户端之前选好要订阅的事件，因为客户端会复制当时的订阅掩码。`Intents.all()` 会选中所有事件族，但不会授予额外权限。`Intents.from_raw(mask)` 接受 `0..2**32-1` 范围内的整数，用于 SDK 未列出的订阅位；订阅这些位对应的事件仍需要机器人具备 QQ 相应权限。`|` 和 `&` 按整个 32 位掩码做并集或交集，其中也包括未知位；`~` 只返回 SDK 已知事件族中的补集，因此两次取反不会恢复未知位。要移除指定订阅位并保留其余未知位，请用减法。

如果使用 Webhook，请在 QQ 开放平台配置事件订阅。

~~~python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected - messages
print(int(selected))
~~~

## 事件分发与分片

默认情况下，`on_ready` 等专用回调会收到 `RawEnvelope`。创建 `Client` 时设置 `event_mode="typed"`，专用回调就会收到类型化模型。两种模式下，`@client.event` 注册的函数都会覆盖当前实例的同名子类方法。

在类型化模式下，SDK 会把未知事件和字段异常的事件封装为 `GenericEvent`，交给 `on_unknown_event`。只注册通用回调时，SDK 会校验已知事件，但不为校验通过的事件构造模型。如果只注册了专用回调，字段校验失败时 SDK 会报 `invalid_typed_event`，不确认该事件。

如果载荷含有非有限数值、嵌套深度超过 32 层或节点数超过 4,096 个，`on_unknown_event` 只能收到信封中已有的 `op`、`t`、`id`、`s` 和传输元数据。读取 `event.data` 前可先检查 `event.payload_omitted`。只有回调成功返回，SDK 才确认投递。没有通用回调时，解析超限载荷仍会抛出 `ValidationError`。

~~~python
from qq_v2_sdk import Client, GenericEvent, GroupMessage


def register(client: Client) -> None:
    @client.event
    async def on_group_at_message_create(event: GroupMessage) -> None:
        print(event.group_openid, event.content)

    @client.event
    async def on_unknown_event(event: GenericEvent) -> None:
        print(event.name, event.schema_missing, event.schema_invalid)
~~~

如果要查看每个 `op=0` 分发事件（包括 `READY`、`RESUMED` 以及未来新增的未知事件），可以用 `@client.event` 注册异步函数，或在子类中定义同名方法 `on_raw_event(envelope)`。SDK 会先等待它完成，再调用专用回调；它收到独立的 `payload` 深拷贝，修改不会影响后续回调、会话状态或确认序号。如果钩子抛出异常、被取消，或在钩子内关闭客户端，SDK 不会确认该事件。

只有当回调成功返回后，SDK 才会更新分片序号或确认收到 Webhook 事件；同一 `Webhook` 实例上同签名的并发重试共用一次回调。如果需要持久化事件，可以在回调返回前保存数据，把耗时的处理留到回调之外。

每个分片都独立读取控制帧，并由一个任务按顺序处理事件。心跳与 Resume 使用最后一次接收成功的序号。队列满时，SDK 会报告 `gateway_queue_full`，断开连接并丢弃本地尚未确认的事件。恢复会话后，QQ 可能再次投递这些事件，处理器应当能识别重复投递。如果 QQ 撤销了会话，即使之前的 READY 回调随后成功返回，下一次连接也会重新 Identify。终止性关闭和回调异常同时发生时，SDK 优先报告关闭原因。

单个 WebSocket 分片上的回调异常会向上抛出。多个分片时，原始回调或具名回调抛出的普通异常只会停止失败的那个分片；`GatewayGroup.status()` 会把它标为 `handler_failed` 和 `reload_required`，该事件不会自动重放。如果所有分片都故障，整个组判定失败。取消异常和网关鉴权错误不在回调隔离范围内。

自动分片时，客户端会采用 QQ 建议的分片数。如果建议值超过 `max_auto_shards`（默认为 32），客户端会抛出 `shard_capacity` 错误，不会打开 WebSocket 连接。

手动模式下，使用 `shard=(index, count)` 指定要运行的分片，编号从 0 开始。每个分片单独记录序号，同一组分片共用 QQ 的并发建连频控（Identify 速率限制）。

~~~python
import os
from qq_v2_sdk import Client, RawEnvelope


class Bot(Client):
    async def on_raw_event(self, event: RawEnvelope) -> None:
        print(event.payload.get("t"))

    async def on_ready(self, event: RawEnvelope) -> None:
        print(event.shard)


async def serve():
    async with Bot(
        os.environ["QQ_APP_ID"],
        os.environ["QQ_APP_SECRET"],
        shard_mode="manual",
        shard=(0, 1),
    ) as bot:
        await bot.start()
~~~

在同步程序中用 `client.run()` 启动网关，已有事件循环时用 `await client.start()`。可以在子类中覆写异步方法 `setup_hook()`。客户端打开 HTTP 连接池后、启动网关或内置 Webhook 服务前会执行一次这个方法。进入 `async with` 时只初始化客户端，不会自动启动服务。如果直接嵌入 Webhook 而没有进入上下文，客户端会在首次投递通过验签后、调用事件回调前完成初始化。初始化失败或退出上下文时，客户端会关闭。重新启动需要新建客户端。

## 独立监听

用 `@client.listen("READY")` 或 `client.add_listener("READY", handler, capacity=64, timeout=5)` 注册独立监听器。后者返回 `Subscription`。用 `await subscription.close()` 或 `client.remove_listener("READY", handler)` 取消订阅。每个监听器按顺序处理已经接收的事件，不阻塞投递确认。原始模式下各监听器拿到独立副本，类型化模式下共用只读模型。用 `"*"` 还可以接收未知或异常事件。

在独立监听器中用 `await client.wait_for(name, check=predicate, timeout=seconds)` 等待下一条匹配事件，条件函数必须是同步函数。匹配成功、超时（`asyncio.TimeoutError`）、取消或客户端关闭（`service_stopped`）时，SDK 会移除临时订阅。在主回调或 `setup_hook()` 中直接调用 `wait_for` 会抛出 `RuntimeError`。可以另起任务等待后续事件，但主回调不能等待这个任务结束。

每个客户端最多有 32 个订阅（含等待项），共用 16 MiB 队列容量，每个订阅最多排队 64 条事件。监听器默认超时 5 秒，最长 60 秒。下面的示例给监听器留出 45 秒，用于等待 30 秒并发送回复。

用 `@client.event` 注册 `async def on_error(name, error)` 可以接收错误通知。队列溢出时，SDK 会关闭对应订阅并报告 `subscription_gap`。普通错误和订阅缺口各自最多同时发送 32 个通知，超出各自上限的通知只记日志。用 `client.has_listener(name, callback)` 可以按注册时的事件名和回调查询订阅是否仍然有效，通配订阅请传 `"*"`。重新注册只能接收后续事件。

[查看完整的监听器示例。](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py)

## 异常

`V2Error` 保留 `code`、`http_status`、`business_code`、`trace_id`、`retry_after` 字段和 `as_dict()` 方法。`retry_after_seconds` 是只读属性，把 `Retry-After` 的秒数或 HTTP 日期转换为秒，响应头缺失或无法解析时返回 `None`。常见错误按类别细分为子类：

| 类 | 触发条件 |
| --- | --- |
| `APIError` | 没有更具体类别的 QQ 业务错误。 |
| `AuthError`、`ForbiddenError`、`NotFoundError`、`BadRequestError` | HTTP 401、403、404 和其他 4xx 响应。 |
| `RateLimitError` | HTTP 429、已知限流错误码，以及单聊流式接口的业务码 50002。 |
| `PassiveReplyError` | 被动回复错误，如 304027、304103，包括额度耗尽码 40034128（`code` 为 `passive_quota_exhausted`，`status` 为 429）。它优先于 `RateLimitError`。 |
| `ServerError` | HTTP 5xx 响应。 |
| `NetworkError`、`ValidationError` | 连接失败和发送前的参数校验失败。 |
| `GatewayClosed` | WebSocket 关闭，关闭码保存在 `business_code` 中。 |

被动回复错误（304027、304103、40034024、40034025、40034005、40034026、40034027、40034128）不属于一般限流，重发同一条回复不会恢复回复额度。请按业务码和 `phase` 处理错误，不要盲目重放写入操作。

```python
from qq_v2_sdk import PassiveReplyError, RateLimitError, V2Error

try:
    await client.api.post_group_message(group_openid, content="你好", msg_id=msg_id)
except PassiveReplyError as exc:
    print("回复未送达", exc.business_code, exc.phase)
except RateLimitError as exc:
    print("稍后重试", exc.retry_after_seconds)
except V2Error as exc:
    print(exc.code, exc.phase, exc.operation_id)
```

Token 接口返回业务码 100001 时，SDK 抛出 `RateLimitError`。如果首次获取令牌时收到 HTTP 200 和这个业务码，`http_status` 为 200，旧字段仍为 `code="qq_api_error"` 和 `status=502`。收到 HTTP 401 后刷新令牌失败时，SDK 保留 `code="token_refresh_failed"`。业务码 100007 和 100016 表示鉴权失败。

## 错误与幂等

如果调用抛出 `V2Error`，可以用 `code` 判断 SDK 错误类型，再结合 HTTP 状态码 `http_status`、QQ 业务错误码 `business_code` 和跟踪号 `trace_id` 排查原因。收到明确的 HTTP 401 响应时，SDK 会刷新一次 Access Token 并重试。遇到其他错误时，请根据 `phase` 判断能否重试写入操作：

- `not_sent`：请求还没有发出。请先检查参数和网络连接。
- `rejected`：QQ 拒绝了请求。请根据业务错误码处理，如果触发限流，请按 `retry_after` 指定的时间等待。
- `partial`：部分操作已经成功。请先查看 `details`，不要重试整个批次。
- `result_unknown`：写入可能已经成功。SDK 不会自动重试，请先向 QQ 确认结果，再决定是否重新发送。

应用可以用 `operation_id` 查找写入错误对应的操作，但重复使用同一个 ID 不会阻止重复写入。如果需要保证幂等，请在应用中保存操作 ID、目标、请求内容摘要和执行结果。

对同一条消息发送多条回复时，请沿用原消息的 `msg_id`，并为每条回复指定不同的 `msg_seq`。
