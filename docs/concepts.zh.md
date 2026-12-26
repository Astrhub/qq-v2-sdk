# 核心概念

## 事件订阅

WebSocket 按事件族订阅，而不是按单个事件名独立开关。例如，群聊和单聊事件共用同一个订阅位，因此传入 `C2C_MESSAGE_CREATE` 时也会一并订阅群聊事件。`Intents.default()` 默认启用公开频道消息、群聊与单聊事件以及互动事件；连接事件（`READY` 和 `RESUMED`）无需订阅即可接收。

你可以设置 `intents.interaction` 等布尔属性启用对应的事件族，也可以把事件名传给 `Intents.from_events()`。请在实例化 `Client` 之前完成配置，因为客户端在初始化时会复制当时的订阅掩码。`Intents.all()` 会选中所有已知事件族，但不会为机器人开通平台侧权限。

如果需要订阅 SDK 尚未命名的订阅位，可以向 `Intents.from_raw(mask)` 传入 `0..2**32-1` 范围内的整数（机器人仍需在 QQ 开放平台具备相应权限）。按位或 `|` 与按位与 `&` 会作用于完整的 32 位掩码并保留未知位；按位取反 `~` 只在 SDK 已知事件族范围内求补，因此连续取反两次不会恢复未知位。若要移除指定订阅位并保留其余未知位，请使用减法 `-`。

使用 Webhook 接入时，事件订阅直接在 QQ 开放平台后台配置，不通过 `Intents` 控制。

```python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected - messages
print(int(selected))
```

## 事件分发与分片

默认情况下，`on_ready` 等具名回调会收到 `RawEnvelope`；创建 `Client` 时传入 `event_mode="typed"` 后，具名回调会收到类型化事件模型。在这两种模式下，通过 `@client.event` 注册的函数都会覆盖当前实例上的同名子类方法。

在类型化模式下，未知事件名或字段校验未通过的已知事件会封装为 `GenericEvent`，交给 `on_unknown_event` 处理。如果只注册了 `on_unknown_event`，SDK 会校验已知事件的字段，但不会为校验通过的事件构造具体模型；如果只注册了具名回调而未注册 `on_unknown_event`，字段异常会抛出 `invalid_typed_event`，且该事件不会被确认。

如果事件载荷包含非有限数值、嵌套超过 32 层或节点总数超过 4,096 个，`on_unknown_event` 会收到 `payload_omitted=True` 的 `GenericEvent`，其中仅保留合法的信封头字段（`op`、`t`、`id`、`s`）和传输元数据；读取 `event.data` 前请先检查 `event.payload_omitted`。未注册 `on_unknown_event` 时，超限载荷会直接抛出 `ValidationError` 并保持未确认状态。

```python
from qq_v2_sdk import Client, GenericEvent, GroupMessage


def register(client: Client) -> None:
    @client.event
    async def on_group_at_message_create(event: GroupMessage) -> None:
        print(event.group_openid, event.content)

    @client.event
    async def on_unknown_event(event: GenericEvent) -> None:
        print(event.name, event.schema_missing, event.schema_invalid)
```

如果需要在具名回调执行前观察每一条 `op=0` 分发事件（含 `READY`、`RESUMED` 及未来新增事件），可以通过 `@client.event` 或子类方法定义异步的 `on_raw_event(envelope)`。该钩子接收独立的载荷深拷贝，就地修改不会影响后续回调、会话状态或投递确认。一旦该钩子抛出异常、被取消或在内部关闭了客户端，当前事件就不会被确认。

只有主回调正常返回后，SDK 才会推进对应分片的事件序号或向 Webhook 返回成功确认。同一个 `Webhook` 实例收到签名相同的并发重投时，会合并等待同一次回调执行。如果需要可靠投递，请在回调返回前将事件持久化，再异步执行耗时任务。

在 WebSocket 连接上，每个分片独立收发控制帧和心跳，并由单个消费任务按到达顺序串行处理分发事件；心跳与 `RESUME` 始终上报主回调最后一次成功处理的序号。如果分片队列已满，SDK 会报告 `gateway_queue_full`、断开该分片并丢弃本地尚未确认的事件；恢复连接后 QQ 可能重投这些事件，业务回调应保持幂等。如果 QQ 宣告会话失效，即使此前挂起的 `READY` 回调稍后才返回，下次重连仍会重新发起 `IDENTIFY`。当终止性网关关闭与回调异常同时发生时，SDK 优先报告网关关闭码。

单分片运行时，回调抛出的异常会直接向上传播。多分片运行时，原始钩子或具名回调抛出的普通异常只会停止故障分片：`GatewayGroup.status()` 会将该分片标记为 `handler_failed` 和 `reload_required`，不会自动重放故障事件，其余健康分片继续运行；只有全部分片都失败时，整个分片组才会报错退出。任务取消与网关鉴权错误不在分片隔离范围内。

在默认的 `auto` 分片模式下，客户端使用 QQ 建议的分片数；若建议数超过 `max_auto_shards`（默认 32），客户端会在建立 WebSocket 连接前抛出 `shard_capacity`。在 `manual` 模式下，通过从 0 开始的 `shard=(index, count)` 指定单个分片。各分片独立维护事件序号，同一分片组共享 QQ 的 `IDENTIFY` 建连频控配额。

```python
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
```

同步入口可调用 `client.run()`，已有事件循环时请调用 `await client.start()`。在子类中覆写异步方法 `setup_hook()`，即可在 HTTP 连接池就绪后、网关或内置 Webhook 服务启动前执行一次初始化。进入 `async with client:` 只会完成初始化，不会自动启动网关或服务器；未进入上下文管理器而直接嵌入外部 Webhook 时，客户端会在首条验签通过的分发事件进入回调前执行 `setup_hook()`。初始化失败或退出上下文都会关闭客户端，如需重启请创建新的 `Client` 实例。

## 运行诊断

`client.diagnostics()` 可以在初始化前、关闭中或网关分片组尚未创建分片时调用。这个同步快照只读取内存中的冻结 HTTP 和网关状态，不会打开连接或访问网络；它包含有界活动计数、各分片状态、连接和会话 ID 存在标志、可计算时的心跳 ACK 年龄，以及 code、status、phase、trace ID、operation ID 等安全错误元数据。快照不会包含 secret、Token、OpenID、消息原文、请求正文或上传内容。

## 独立监听

使用 `@client.listen("READY")` 或 `client.add_listener("READY", handler, capacity=64, timeout=5)` 可注册独立监听器。`add_listener()` 返回 `Subscription`，可通过 `await subscription.close()` 或 `client.remove_listener("READY", handler)` 取消订阅。每个监听器在各自的有界队列中按顺序消费已确认接收的事件，不会阻塞主回调的投递确认。原始模式下各监听器获得独立的载荷副本，类型化模式下共享只读模型；传入 `"*"` 可同时监听未知或字段异常的事件。

在独立监听器中（或主回调创建但不等待的后台任务中），可以调用 `await client.wait_for(name, check=predicate, timeout=seconds)` 等待下一条匹配的事件，其中 `check` 为同步判断函数。命中事件、超时（`asyncio.TimeoutError`）、任务取消或客户端关闭（`service_stopped`）时，临时订阅都会自动清理。在阻塞投递确认的主回调或 `setup_hook()` 内直接调用 `wait_for()` 会抛出 `RuntimeError`。

单个客户端最多同时保留 32 个订阅（含 `wait_for()` 等待项），共享 16 MiB 队列字节预算；每个订阅最多缓存 64 条事件，单条回调默认超时 5 秒（上限 60 秒）。在 [listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py) 示例中，监听器将 `timeout` 设为 45 秒，用来容纳最长 30 秒的 `wait_for()` 等待及后续回复请求。

通过 `@client.event` 注册 `async def on_error(name, error)` 可接收监听器异常通知。如果监听器队列满或总字节预算耗尽，SDK 会关闭受影响的订阅并上报 `subscription_gap`。普通回调异常与缺口通知各自最多并发运行 32 个通知任务，超出上限的通知改为记录日志。调用 `client.has_listener(name, callback)`（通配订阅传入 `"*"`）可查询订阅是否仍然有效；重新注册后只接收新到达的事件。

## 异常

`V2Error` 提供 `code`、`http_status`、`business_code`、`trace_id`、`retry_after` 属性和 `as_dict()` 方法。只读属性 `retry_after_seconds` 会把 `Retry-After` 的秒数或 HTTP 日期解析为非负秒数，响应头缺失或无法解析时返回 `None`。常见故障按语义细分为以下子类：

| 异常类 | 触发条件 |
| --- | --- |
| `APIError` | 未归入更具体子类的 QQ 业务错误。 |
| `AuthError`、`ForbiddenError`、`NotFoundError`、`BadRequestError` | HTTP 401、403、404 及其他 4xx 响应。 |
| `RateLimitError` | HTTP 429、已知频控错误码，以及单聊流式接口返回的业务码 50002。 |
| `PassiveReplyError` | 被动回复被拒错误（304027、304103、40034005、40034024–40034027），含配额或时效耗尽码 40034128（`code="passive_quota_exhausted"`，`status=429`），判定优先级高于 `RateLimitError`。 |
| `ServerError` | HTTP 5xx 响应。 |
| `NetworkError`、`ValidationError` | 网络传输故障，以及请求发出前的本地参数校验失败。 |
| `GatewayClosed` | WebSocket 连接关闭，关闭码保存在 `business_code` 中。 |

被动回复错误不同于普通频控：消息或事件一旦过期或回复次数耗尽，等待后重发同一条被动回复也不会恢复配额。请结合 `business_code` 和 `phase` 分支处理，不要盲目重放写请求。

```python
from qq_v2_sdk import PassiveReplyError, RateLimitError, V2Error

try:
    await client.api.post_group_message(group_openid, content="你好", msg_id=msg_id)
except PassiveReplyError as exc:
    print("回复未送达", exc.business_code, exc.phase)
except RateLimitError as exc:
    print("触发频控，等待秒数：", exc.retry_after_seconds)
except V2Error as exc:
    print(exc.code, exc.phase, exc.operation_id)
```

获取 Access Token 时遇到业务码 100001 会抛出 `RateLimitError`：若首次取令牌收到 HTTP 200 携带该业务码，`http_status` 为 200，同时保留兼容字段 `code="qq_api_error"` 和 `status=502`；若业务请求返回业务码 `40011027` 后刷新令牌失败，则保留 `code="token_refresh_failed"`。业务码 100007 和 100016 会抛出 `AuthError`。

## 错误与幂等

当调用抛出 `V2Error` 时，可通过 `code` 识别 SDK 错误类型，并结合 `http_status`、`business_code` 和 `trace_id` 排查上游响应。只有 QQ 返回业务码 `40011027` 时，SDK 才会刷新一次 Access Token 并重试原请求，写请求也不例外。单独的 HTTP 401 不会触发重试。对于其他写入失败，请先检查 `phase` 再决定是否重试：

- `not_sent`：请求尚未发出。修正参数或恢复网络后可以安全重试。
- `rejected`：QQ 已明确拒绝该请求。请按 `business_code` 处理，遇到限流时遵守 `retry_after_seconds`。
- `partial`：批量操作中有部分条目已成功。请先检查 `details`，不要整批重跑。
- `result_unknown`：写请求可能已在 QQ 侧生效。SDK 不会自动重放结果未知的写入，请先核实状态再决定是否补发。

传入 `operation_id` 可将写入异常与业务操作关联起来，但在 QQ 侧复用同一个 `operation_id` 并不会自动去重。如果业务需要严格幂等，请在应用侧记录操作 ID、发送目标、请求摘要与执行结果。

针对同一条入站消息发送多条被动回复时，请保持 `msg_id` 不变，并为每条回复分配不同的 `msg_seq`。
