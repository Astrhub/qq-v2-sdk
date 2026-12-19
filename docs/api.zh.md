# 接口参考

以下类都可以从 `qq_v2_sdk` 直接导入。接口签名由 SDK 源码生成，可用于查阅参数名、默认值和返回类型。

::: qq_v2_sdk
    options:
      members: false
      show_docstring_description: false

## 客户端

每个 `Client` 实例负责一个机器人的 HTTP 连接池和 WebSocket 分片，也可以为同一个机器人创建 Webhook。

| 参数 | 用途 |
| --- | --- |
| `app_id`、`app_secret` | QQ 开放平台分配的应用 ID 和密钥。请将应用 ID 作为字符串传入。 |
| `intents` | 指定要通过 WebSocket 订阅的事件，默认使用 `Intents.default()`。 |
| `shard_mode`、`shard` | 默认自动分片。选择手动模式时，用 `(index, count)` 指定分片编号和总数。 |
| `max_auto_shards` | 自动分片数量的上限，默认为 32。 |
| `ssl_context` | HTTP 和 WebSocket 共用的 TLS 上下文。 |
| `environment` | 默认使用生产环境 `production`。当前版本不支持沙箱请求，选择 `sandbox` 后发起连接会抛出 `unsupported_environment`。 |
| `transport_config` | 传给该客户端的传输配置，默认使用 `TransportConfig()`。客户端的 HTTP 传输和 Webhook 共用这份配置。 |

你可以用 `@client.event` 注册异步回调，也可以在子类中覆写对应的 `on_*` 方法。默认情况下，专用回调接收 `RawEnvelope`，可通过 `event.payload` 读取原始事件。设置 `event_mode="typed"` 后，专用回调会收到类型化模型。关于客户端的启动和关闭，请参阅[核心概念](concepts.md)。

::: qq_v2_sdk.Client
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false

## 解析事件

`parse_event(envelope, client.api)` 可以把 `op=0` 事件解析为模型。模型的 `author.id` 在群聊中取自 `author.member_openid`，在单聊中取自 `author.user_openid`，频道和频道私信则使用原始的 `author.id`。`event.raw` 的每一层都只读。需要修改时，用 `event.to_dict()` 或 `event.envelope.payload` 获取独立副本。未知事件或结构异常的事件返回 `GenericEvent`，可通过 `schema_missing` 和 `schema_invalid` 查看字段问题。

事件含有非有限数值或超过结构上限时，独立调用 `parse_event(envelope, client.api)` 仍会抛出 `ValidationError`。回调收到的 `payload_omitted=True` 对象通过 `raw`、`to_dict()` 和 `envelope.payload` 只能取得信封头；普通字段异常的事件保留原始载荷。

```python
from qq_v2_sdk import GroupMessage, parse_event

event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    print(event.group_openid, event.author.id, event.content)
```

## 回复消息

调用 `await message.reply(text)` 可回复原会话。如果要私聊回复群消息，请把原发送者的单聊 OpenID 传给 `await message.reply_private(user_openid, text)`。对方必须是机器人好友。频道回复使用 `channel_id`，频道私信使用 `guild_id`，两者都不传 `msg_seq`。

同一 `QQAPI` 实例及其 `with_options()` 视图按机器人、环境和原始 `msg_id` 分配序号。群内回复和转私聊共用同一序列。序号从 1 开始，显式传入的序号必须递增，否则会报 `sequence_conflict`。发送失败后不回收序号。QQ 的回复额度另行计算。

自定义存储必须返回 1 到 2,147,483,647 之间的整数。
`ReplySequencer` 默认最多记录 32,768 个来源，从首次预留序号起保留一小时。容量用尽时，只有新来源会在发送前返回 `reply_capacity`，阶段为 `not_sent`。可向 `Client` 或 `QQAPI` 传入 `reply_sequencer=ReplySequencer(capacity=...)` 或共享的 `ReplySequenceStore`。直接调用底层接口时，序号由调用方管理。

`SentMessage.id` 是刚发出的回复 ID，`ref_idx` 用于引用这条回复。调用 `await sent.recall()` 可撤回回复。群聊和单聊的撤回时限为 2 分钟。

```python
event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    sent = await event.reply("你好")
```

## 单聊流式回复

`await message.reply_stream(content)` 发送索引为 0 的单聊首片。返回的 `StreamReply` 在后续分片中沿用同一个流式消息 ID 和 `msg_seq`。默认的 `append` 模式会追加文本。使用 `input_mode="replace"` 时，请传入全文并保留 QQ 已经下发的前缀。发送 Markdown 时设置 `content_type="markdown"`。

请等待 `stream.send(content)` 返回后再发下一片，并发发送会报 `stream_busy`。只有收到成功回执，`stream.index` 才会递增。如果在请求发出前或被明确拒绝后取消，可以手动重试同一片。结束片发送成功或发送结果未知时，流会关闭，后续调用会报 `stream_closed`。

```python
stream = await message.reply_stream("你好")
await stream.send("，世界")
await stream.send("！", final=True)
```

## 发送媒体

使用 `api.send_group_media()` 或 `api.send_c2c_media()` 上传并发送文件。QQ 负责下载 URL 指向的资源。SDK 直接上传不超过 5 MiB 的字节数据，较大的字节数据和本地文件使用分片上传。

```python
from qq_v2_sdk import MediaInput

image = MediaInput.from_url("https://example.org/a.png")
sent = await api.send_group_media(group_openid, image)
reply = await message.reply(file=MediaInput.from_bytes(data, name="photo.png"))
```

回复群聊和单聊的消息、通知或互动时，文本与文件二选一。`reply_private()` 也支持文件。只有按 `msg_id` 回复时，SDK 才在上传成功后预留序号。`msg_id` 和 `event_id` 不能同时传入，主动发送时两者都不传。

两个发送方法都返回 `SentMessage`。仍可从 `qq_v2_sdk`、`qq_v2_sdk.models` 或 `qq_v2_sdk.models.sent` 导入这个类。

`SentMessage.upload` 保留上传回执，`raw` 保留消息发送回执。第二步失败时，可以查看 `V2Error.upload` 和 `phase`，结果未知时不要重发。底层接口仍返回字典，类型标注见 `qq_v2_sdk.responses` 中的 `MessageResponse` 和 `FileResponse`。

如果回执在等待回复序号、HTTP 并发名额或令牌时过期，SDK 会报 `media_expired`。首次发送前的阶段为 `not_sent`，收到 401 后为 `rejected`。SDK 会保留上传回执，不自动重新上传，也不复用已经预留的序号。

### 复用已上传的媒体

设置 `TransportConfig(media_cache_capacity=128)` 后，同一个 HTTP 传输实例最多缓存 128 条上传回执，默认不启用。只有机器人、环境、场景、目标、媒体类型、文件名和内容都相同时，多个 API 视图才会复用上传结果。URL 按完整地址匹配，资源变化时请更换地址。同一路径、同一版本的文件可以共享正在计算的摘要，计算完成后不保留摘要缓存。

SDK 从上传成功时开始计算 `ttl`（秒），等待调用方恢复执行不会延长有效期。`0` 表示没有时间限制，容量满时仍会淘汰最久未使用的回执。并发请求只合并上传，每条消息单独发送。取消一个等待者不会影响其他调用方，最后一个等待者取消后才停止上传。上传失败时立即释放名额，不缓存失败结果。关闭传输实例时清空缓存。

如果传输实例关闭导致共享上传中止，仍在等待的调用方会收到 `V2Error`，错误码为 `stale_generation`，状态码为 409。可通过 `phase` 判断上传阶段。主动取消等待的调用方仍会收到 `CancelledError`。

## 预签名上传

本地文件用 `MediaInput.from_path()`。调用 `begin_upload()` 时，`Path` 默认使用原文件名，字节缓冲区默认使用 `upload`。显式传入 `name` 时使用指定的名称。传入 `MediaInput` 时使用它自带的名称。上传期间请保持文件不变。SDK 在线程中分块读取文件并计算校验值，每次最多读取 256 KiB。文件大小须为 1 至 200,000,000 字节。

`MediaInput.from_bytes()` 和 `begin_upload()` 接受 `bytes`、`bytearray` 和 `memoryview`。SDK 复用不可变字节，为其他缓冲区创建快照。手动创建 `NativeUploadHandle` 时，构造器会立即保存快照。媒体发送接口拒绝流对象，不会读取或关闭它们。

每个传输实例最多接纳 `max_pending` 个正在准备或排队等待的调用。超过上限时，SDK 会在访问文件前返回 `media_busy`。取消后不再读取后续块，正在执行的文件操作完成后才释放名额。如果文件操作在关闭时等待一秒后仍未结束，`close()` 会报告 `http_cleanup_incomplete`。

可以调用 `upload_all()`，也可以逐片调用 `put_part()` 和 `finish_part()`。全部分片确认后，再调用 `complete()` 合并。批量上传失败或取消时，SDK 会关闭上传句柄，不会合并分片。

```python
from qq_v2_sdk import MediaInput

file = MediaInput.from_path("report.pdf", kind="file")
async with await api.begin_upload("group", group_openid, file) as upload:
    await upload.upload_all()
    receipt = await upload.complete()
```

## 消息构造器

对应字段可以直接传入构造器，也可以调用 `.to_dict()` 取得普通字典；字典仍然可用。字段不合法时抛出 `ValidationError('invalid_message', ...)`。

- `Markdown(content=None, *, template_id=None, custom_template_id=None, params=None, force_verify_image_resource=None)`：群聊和单聊需要设置 `msg_type=2`。QQ 已废弃这两种场景下的模板，建议使用原生 Markdown。`content` 不能与 `template_id`、`custom_template_id` 或 `params` 同时使用。使用模板时，`template_id` 和 `custom_template_id` 必须二选一。`params` 仅用于模板，将参数名映射到非空的字符串序列。
- `TuwenCard(title, description, url, pic_url)`：用于类型 8 的图文卡片。
- `Embed(title, *, prompt=None, thumbnail=None, fields=None)` 和 `Ark(template_id, kv)`：在频道和频道私信中使用 Embed 和 Ark。
  `fields` 接受字符串序列，`kv` 的值可以是字符串，也可以是由字符串键值映射组成的序列。需要序列时，可以传入列表、元组等，不能直接传入字符串或字节缓冲区。
- `Button(label, data, *, type, id=None, style=0, visited_label=None, enter=None, reply=None, permission=None, unsupport_tips=None)`：类型 0、1、2 分别为跳转、回调和指令按钮。`enter=True` 仅适用于单聊。可以用非空字符串 `unsupport_tips` 设置旧版客户端不支持该操作时的提示。省略时，SDK 不发送这个字段。
- `KeyboardBuilder(*, id=None).row(*buttons)`：链式添加行，最多 5 行、每行 5 个按钮。默认权限类型为 2，支持自定义权限字典。身份组权限仅适用于子频道。

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

await api.post_group_message(
    group_openid,
    msg_type=2,
    markdown=Markdown("..."),
    keyboard=KeyboardBuilder().row(Button("Next", "/next", type=2)),
)
```

## Webhook 服务

```python
host, port = await client.start_webhook()
```

`start_webhook()` 返回实际绑定的 `(host, port)`，`port=0` 会选择空闲端口。服务端 TLS 上下文通过 `ssl_context` 单独传入。同一个客户端不能同时启动 Webhook 服务和网关的 `start()`。`run_webhook()` 接受相同参数并阻塞运行，不能在已运行的事件循环中调用。`await client.close()` 会释放内置服务；嵌入外部应用时继续使用 `create_webhook()`，它不会关闭调用方的服务器。

## 互动应答

`GROUP_ADD_ROBOT`、`GROUP_MSG_RECEIVE`、`FRIEND_ADD`、`C2C_MSG_RECEIVE` 以及群聊和单聊互动支持 `reply()`。回复使用外层 `id` 作为 `event_id`，不占用消息序号。如果缺少外层 ID，`Interaction.reply()` 会报 `invalid_source`，`ack()` 仍可使用 `d.id` 应答。

Webhook 的 `op=12` 只确认投递。类型为 11 或 12 的互动还需要单独调用 `ack()`，使用 `d.id` 应答，结果码为 0 到 5。收到指令回调后，请在 3 秒内应答，再做耗时操作。

```python
from qq_v2_sdk import Client, Interaction

client = Client(app_id, app_secret, event_mode="typed")


@client.event
async def on_interaction_create(event: Interaction) -> None:
    if event.requires_ack:
        await event.ack()
```

同一 `QQAPI` 实例及其 `with_options()` 视图共享应答记录，结果保留 300 秒。成功后用相同结果码重复应答不会再次发送，改用其他结果码会报 `interaction_conflict`。前一次应答尚未完成时会报 `interaction_in_progress`。应答结果未知时，后续调用会报 `interaction_ack_unknown`。取消后，只有确定请求尚未发出或已被明确拒绝时，才可手动重试。

## 事件订阅

从 `Intents.none()`、`Intents.default()` 或 `Intents.all()` 开始，按需把下列属性设为 `True` 或 `False`。如果已经知道要处理的 QQ 事件名，也可以直接调用 `Intents.from_events()` 来选择对应的事件族。

| 事件族属性 | 订阅内容 |
| --- | --- |
| `group_and_c2c_event` | 群聊、单聊和机器人关系变更 |
| `group_member_event` | 群成员变动和入群申请 |
| `interaction` | 互动回调 |
| `public_guild_messages` | 公开频道中的 @ 消息和消息删除 |
| `guilds`、`guild_members` | 频道、子频道及成员变更 |
| `guild_messages`、`guild_message_reactions` | 频道消息与表情回应 |
| `direct_message` | 频道私信 |
| `open_forum_event`、`forums_event` | 论坛主题、帖子和回复 |
| `audio_or_live_channel_member`、`audio_action` | 成员进出音视频频道、音频控制和麦克风事件 |
| `message_audit` | 消息审核结果 |

`Intents.from_raw(mask)` 可以用 `0..2**32-1` 范围内的整数显式构造订阅掩码；`|` 和 `&` 按整个 32 位掩码做并集或交集，其中也包括未知位；`~` 只返回 SDK 已知事件族中的补集，因此两次取反不会恢复未知位。要移除指定订阅位并保留其余未知位，请用减法。其他构造函数仍会拒绝未知位。

::: qq_v2_sdk.Intents
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_attributes: false
      show_docstring_raises: false

## 异常

`V2Error` 及其子类可以从 `qq_v2_sdk` 直接导入：`APIError`、`AuthError`、`ForbiddenError`、`NotFoundError`、`BadRequestError`、`RateLimitError`、`PassiveReplyError`、`ServerError`、`NetworkError` 和 `ValidationError`。原先捕获 `V2Error` 的代码也能捕获这些新子类。Token 错误的新子类不会改写旧的 `code` 和 `status`。各类别对应的场景见[核心概念](concepts.md)。`retry_after_seconds` 是只读属性，把 `Retry-After` 的秒数或 HTTP 日期转换为秒，响应头缺失或无法解析时返回 `None`；`retry_after` 保留原始响应头值。

## 原生接口

通过 `client.api` 可以直接调用 QQ 接口。如果应用已经创建了 `HTTPTransport`，也可以把它传给 `QQAPI`。调用异步方法时用 `await` 等待结果，遍历分页结果时用 `async for`。

~~~python
async def reply(client, event):
    data = event.payload["d"]
    return await client.api.post_group_message(
        data["group_openid"],
        content="收到",
        msg_id=data["id"],
        msg_seq=1,
    )
~~~

上例用 `msg_id` 指定要回复的消息。如果要发送多条回复，请为每条回复指定不同的 `msg_seq`。`operation_id` 仅用于追踪写入错误，应用仍需自行去重。上传媒体和发送图文卡片的示例见[快速开始](quickstart.md)。

尚未封装成方法的 QQ OpenAPI 接口可以用 `QQAPI.request(method, path, *, params=None, json_body=None, multipart=None, operation_id=None)` 调用。`method` 使用大写的 HTTP 方法，`path` 必须以 `/` 开头，表示相对 QQ OpenAPI 的路径。调用时的鉴权、并发限制、超时和写入语义与其他方法一致，返回 `HTTPResult`。传输层会在等待并发名额或令牌之前保存查询参数、普通 JSON 请求体和表单字段的快照。收到 401 后重试时沿用这份快照。请求结束前，请确保 `FilePart` 引用的媒体仍可读取。

```python
from urllib.parse import quote

result = await client.api.request(
    "GET",
    f"/v2/groups/{quote(group_openid, safe='')}/announces",
    params={"limit": 10},
)
print(result.data, result.status, result.trace_id)
```

`post_group_message`、`post_c2c_message`、`post_c2c_stream_message`、`post_message`、`post_dms` 和 `post_keyboard_message` 可以用 `extra_body` 补充请求体字段，`get_group_announces` 可以用 `extra_query` 补充查询参数。

只传入 QQ 已经为该接口开放的字段；其他接口和字段改用 `request()`。扩展键如果与方法的任一标准参数同名（包括未传入、仍取默认值的参数），会在发送前抛出 `V2Error`，错误码为 `invalid_request`。覆盖鉴权、身份、回复来源或受校验字段的扩展键同样会被拒绝。

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_yields: false

`HTTP_TARGETS` 中每个 `Endpoint.source` 是 QQ 文档或官方 botpy 的 URL，`Endpoint.since` 是 SDK 引入该接口的版本，`Endpoint.deprecated` 表示 QQ 已废弃该接口；这些字段与权限和实测状态相互独立。

## 底层传输

- `HTTPTransport` 管理 Access Token 和 HTTP 连接池。调用 `request()` 后，可以从返回的 `HTTPResult` 中读取响应数据、HTTP 状态码和跟踪号。如果自行创建了 `HTTPTransport`，请在使用完毕后调用 `await http.close()`。
- `GatewayGroup` 管理一组 WebSocket 连接。`IdentifyBudget` 负责并发建连频控（Identify 速率限制），`ShardIngress` 则记录各分片最近一次成功处理的事件序号。
- `Webhook.handle(request)` 用原始请求体验签，分发事件后返回响应体和 HTTP 状态码。请将请求直接传入，不要预先读取或改写请求体。

`Client`、`HTTPTransport` 和 `Webhook` 都可以通过 `transport_config` 参数接收不可变的 `TransportConfig`。配置不合法时会在创建对象时抛出错误。`Client` 会把自己的配置传给由它创建的 HTTP 传输和 Webhook，两者共用同一份配置。连接池仅供出站 HTTP 使用，入站 Webhook 的并发上限各自独立。

可选的 `proxy` 字段默认为 `None`，可填写 HTTP 或 HTTPS 代理地址，SDK 会把它用于自建的 Token、OpenAPI、WebSocket 和预签名上传连接。预签名上传不发送 QQ 凭据或 Cookie，也不跟随重定向；上传连接池独立于共享 HTTP 连接池，并复用它的 TLS 上下文和连接上限。WebSocket 连接使用传给 `GatewayGroup` 的 `ssl_context`，通过 `Client` 创建时两者共享同一个上下文。Webhook 入站请求不受 `proxy` 影响。

`max_concurrency` 和 `max_pending` 只限制 `HTTPTransport.request()`。预签名 PUT 上传使用独立连接池，仍受 `connector_limit` 限制；调用 `close()` 时会取消并等待在途上传结束。

自定义的 `session_factory` 和传入的 `ws_session` 由提供方自行配置代理和 TLS，`HTTPTransport` 仍会关闭 factory 创建的会话。

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `max_concurrency` | 6 | 同时进行的 `HTTPTransport.request()` 请求数。 |
| `connector_limit` | 8 | 默认 HTTP 连接池的大小，必须大于 `max_concurrency`。 |
| `proxy` | `None` | SDK 自建连接使用的 HTTP 或 HTTPS 代理地址。 |
| `max_pending` | 32 | 排队中与进行中的 `HTTPTransport.request()` 请求总数，至少为 `max_concurrency`。 |
| `gateway_queue_size` | 64 | 正整数，每个 WebSocket 分片可等待处理的 Dispatch 数，不含正在接收的那条。 |
| `webhook_max_concurrency` | 16 | Webhook 同时处理的 HTTP 回调数和独立在途任务数，两者分别受此上限限制。 |
| `upload_concurrency` | 3 | 每个实例分别限制文件元数据检查、摘要计算、分片读取和预签名 PUT 的并发数。每次 `upload_all()` 再取该值与服务端 `upload_config.concurrency`（默认 1）的较小值。 |
| `media_cache_capacity` | 0 | 上传回执缓存条数。设为 0 时不缓存也不合并上传。启用后，同时上传的不同资源数受 `max_pending` 限制。 |
| `body_timeout` | 5.0 | 读取 Webhook 入站请求体的超时秒数。 |
| `handler_timeout` | 5.0 | 共享 Webhook 接收任务的超时秒数，重试不会延长这个时间。 |

HTTP 请求自身的 `timeout` 保持不变。所有时长字段都必须是正的有限数值。

```python
from qq_v2_sdk import Client, TransportConfig

transport = TransportConfig(
    max_concurrency=4, connector_limit=8, proxy="http://127.0.0.1:8080"
)
client = Client(app_id, app_secret, transport_config=transport)
```

::: qq_v2_sdk.transport
    options:
      members: [TransportConfig, HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_raises: false
