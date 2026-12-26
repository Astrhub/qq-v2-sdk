# 接口参考

以下类均可以直接从 `qq_v2_sdk` 导入。各节末尾的接口签名由 SDK 源码自动生成，便于查阅参数名、默认值与返回类型。

::: qq_v2_sdk
    options:
      members: false
      show_docstring_description: false

## 客户端

每个 `Client` 实例管理一个机器人的 HTTP 连接池、WebSocket 分片以及可选的 Webhook 传输。

| 参数 | 用途 |
| --- | --- |
| `app_id`、`app_secret` | QQ 开放平台分配的应用 ID 和密钥。请将应用 ID 作为字符串传入。 |
| `intents` | 通过 WebSocket 订阅的事件族，默认使用 `Intents.default()`。 |
| `shard_mode`、`shard` | 分片模式，默认为 `auto`。选择 `manual` 时，用从 0 开始的 `(index, count)` 指定分片编号和总数。 |
| `max_auto_shards` | 自动分片数量上限，默认为 32。 |
| `ssl_context` | HTTP 和 WebSocket 共用的 TLS 上下文。 |
| `environment` | 运行环境，默认使用 `production`。当前 SDK 不支持沙箱请求，选择 `sandbox` 后发起连接会抛出 `unsupported_environment`。 |
| `transport_config` | 传输配置，默认使用 `TransportConfig()`。客户端创建的 HTTP 传输与 Webhook 共用这份配置。 |
| `event_mode` | 回调参数模式，默认为 `raw`（传入 `RawEnvelope`）；设为 `typed` 后，具名回调接收类型化事件模型。 |
| `reply_sequencer` | 共享的回复序号分配器（`ReplySequenceStore`），默认使用内存实现 `ReplySequencer()`。 |

你可以使用 `@client.event` 注册异步回调，也可以在子类中覆写对应的 `on_*` 方法。关于生命周期钩子、分片隔离和独立监听，请参阅[核心概念](concepts.md)。

::: qq_v2_sdk.Client
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_raises: false

## 解析事件

`parse_event(envelope, client.api)` 将 `op=0` 分发事件解析为类型化模型。模型的 `author.id` 在群聊中取自 `author.member_openid`，在单聊中取自 `author.user_openid`，在频道和频道私信中沿用原始 `author.id`。`event.raw` 及其内部所有嵌套容器都是只读的；需要修改数据时，请调用 `event.to_dict()` 或读取 `event.envelope.payload` 获取独立的可变副本。`GROUP_BOT_RECV_SCOPE_CHANGE` 会解析为可回复的 `GroupNotification`，并提供 `group_openid` 和外层 `event_id`。`message_type=104` 的消息通过只读的 `message.nudge` 提供戳一戳数据，同时保留 `event.raw` 中的未知字段。

未知事件或缺少必需字段、字段类型异常的已知事件会返回 `GenericEvent`，并把字段诊断结果记录在 `schema_missing` 和 `schema_invalid` 中。独立调用 `parse_event()` 时，遇到非有限数值或超过结构上限的载荷仍会抛出 `ValidationError`。在类型化客户端分发中，注册 `on_unknown_event` 后会收到 `payload_omitted=True` 的 `GenericEvent`，此时 `raw`、`to_dict()` 和 `envelope.payload` 仅包含合法的信封头字段；普通字段异常的事件仍保留完整原始载荷。

```python
from qq_v2_sdk import GroupMessage, parse_event

event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    print(event.group_openid, event.author.id, event.content)
```

## 回复消息

调用 `await message.reply(text)` 即可回复原会话；如果要私聊回复一条群消息，请把发送者的单聊 OpenID 传给 `await message.reply_private(user_openid, text)`（对方须与机器人互为好友）。频道回复使用 `channel_id`，频道私信回复使用 `guild_id`，两者均不使用 `msg_seq`。
单聊文本或 Markdown 回复可以在 `C2CMessage.reply()` 中传入 `suggest_prompt=[{"text": "..."}]`；群聊回复不接受该参数。

同一个 `QQAPI` 实例及其 `with_options()` 视图按机器人、环境和原始 `msg_id` 共享回复序号，群内回复和转私聊回复共用同一序列。自动分配的序号从 1 开始，显式传入的序号必须严格递增（否则会报 `sequence_conflict`），发送失败后不会回收已预留的序号。QQ 平台侧的被动回复次数额度另行计算。

自定义 `ReplySequenceStore` 必须返回 `1` 到 `2,147,483,647` 之间的整数。默认内存实现 `ReplySequencer` 最多记录 32,768 个来源，并在首次预留后保留 1 小时；容量用尽时，只有新来源会在发送前失败，错误码为 `reply_capacity`、阶段为 `not_sent`。向 `Client` 或 `QQAPI` 传入 `reply_sequencer=ReplySequencer(capacity=...)` 或自定义存储即可调整容量或跨进程共享。直接调用底层 `post_*_message()` 接口时，序号由调用方自行管理。

`SentMessage.id` 表示已发送回复的消息 ID，`SentMessage.ref_idx` 可用于引用该回复，调用 `await sent.recall()` 可以撤回消息。QQ 允许在 2 分钟内撤回群聊和单聊消息。

```python
event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    sent = await event.reply("你好")
```

## 单聊流式回复

调用 `await message.reply_stream(content)` 发送索引为 0 的单聊流式首片。返回的 `StreamReply` 会在后续分片中沿用同一个流式消息 ID 和 `msg_seq`。默认的 `input_mode="append"` 模式会向后追加文本；使用 `input_mode="replace"` 模式时，请传入完整正文并保留 QQ 已经下发的前缀，后续每片也必须保留最近一次成功正文作为前缀，否则 SDK 会在本地抛出 `ValidationError`，不会发送请求。需要输出 Markdown 时，请将 `content_type` 设为 `"markdown"`。底层单聊流式请求还支持在生成建议期间使用 `input_state=11`。

每次调用 `stream.send(content)` 后都应等待其返回再发下一片，并发调用会报 `stream_busy`。只有收到成功回执后，`stream.index` 才会递增。如果请求在发出前取消或被平台明确拒绝，可以手动重试同一分片。发送完结束片（`final=True`）或写入结果未知时，流会关闭，后续调用将报 `stream_closed`。正文完成后，可以传入 `suggest_prompt=[{"text": "..."}]`；SDK 会发送 `input_state=20` 并关闭流，不会再次发送已经完成的正文。QQ 接受 1 到 3 条建议，每条必须非空且不超过 20 个字符。

```python
stream = await message.reply_stream("你好")
await stream.send("，世界")
await stream.send("！", final=True)
```

## 发送媒体

调用 `api.send_group_media()` 或 `api.send_c2c_media()` 可完成两段式媒体发送：先上传资源，再用返回的 `file_info` 单独发出一条 `msg_type=7` 消息。URL 来源交由 QQ 平台下载；字节缓冲区不超过 5 MiB 时由 SDK 直接上传，更大的字节缓冲区和本地文件则走预签名分片上传。

```python
from qq_v2_sdk import MediaInput

image = MediaInput.from_url("https://example.org/a.png")
sent = await api.send_group_media(group_openid, image)
reply = await message.reply(file=MediaInput.from_bytes(data, name="photo.png"))
```

回复群聊或单聊的消息、通知或互动事件时，文本与 `file` 二选一（`reply_private()` 同样支持 `file`）。只有按 `msg_id` 回复时，SDK 才会在上传成功后预留序号；`msg_id` 与 `event_id` 不能同时传入，主动发送时两者都不传。

这两个发送方法都返回 `SentMessage`，该类可从 `qq_v2_sdk`、`qq_v2_sdk.models`、`qq_v2_sdk.models.sent` 或 `qq_v2_sdk.responses` 导入。`SentMessage.upload` 保存上传回执（`MediaUpload`），`SentMessage.raw` 保存消息发送回执。如果第二步发送消息失败，请检查 `V2Error.upload` 和 `phase`，不要重放结果未知的写请求。底层 `post_*` 方法仍返回原始字典，对应类型标注见 `qq_v2_sdk.responses` 中的 `MessageResponse` 和 `FileResponse`。

如果上传回执在等待回复序号、HTTP 并发名额或 Access Token 期间过期，发送会失败并抛出 `code="media_expired"`（首次尝试前 `phase` 为 `not_sent`，如果 QQ 已经以业务码 `40011027` 拒绝首次请求，则为 `rejected`）。SDK 会把上传回执保留在异常上，不会自动重新上传，也不会复用已预留的序号。

### 复用已上传的媒体

设置 `TransportConfig(media_cache_capacity=128)` 后，同一个 `HTTPTransport` 实例最多缓存 128 条上传回执（默认值为 `0`，不启用）。只有当机器人、环境、场景、发送目标、媒体类型、文件名和内容标识完全一致时，多个 `QQAPI` 视图才会复用上传回执。URL 按完整字符串匹配，远程资源更新后请更换 URL。同一路径且同一版本的本地文件会共享正在进行的摘要计算，计算完成后不保留摘要缓存。

SDK 从上传成功时刻开始按 `ttl`（秒）计算过期时间，等待调用方恢复调度不会延长有效期；`ttl` 为 `0` 时不做时间过期限制，但在缓存满时仍会按 LRU 策略淘汰。缓存仅合并并发上传，每条消息仍各自独立发送。取消单个等待者不会中断其他等待者的上传，只有最后一个等待者取消后才会中止上传。失败的上传会立即释放名额且不写入缓存，关闭传输实例时会清空缓存。

如果传输实例关闭导致共享上传中止，仍在等待的调用方会收到 `V2Error`（错误码为 `stale_generation`，状态码为 `409`，保留各自的 `operation_id` 和上传 `phase`）；主动取消等待的调用方仍会收到 `CancelledError`。

## 预签名上传

构造本地上传输入时，本地文件请使用 `MediaInput.from_path()`，字节缓冲区请使用 `MediaInput.from_bytes()`。调用 `begin_upload()` 时，如果未显式传入 `name`，`Path` 默认取原文件名，字节缓冲区默认使用 `"upload"`；如果直接传入 `MediaInput`，则沿用其自带的文件名。上传期间请保持本地文件不变。工作线程会以每次最多 256 KiB 的分块读取文件并计算校验值，文件大小须在 1 到 200,000,000 字节之间。

`MediaInput.from_bytes()` 和 `begin_upload()` 接受 `bytes`、`bytearray` 和 `memoryview`，其中不可变 `bytes` 直接复用，其余可变缓冲区会生成字节快照。手动实例化 `NativeUploadHandle` 时，构造器会立即保存缓冲区快照。媒体发送和上传接口会直接拒绝流对象，不会读取或关闭调用方传入的流。

每个传输实例最多接纳 `max_pending` 个本地文件准备请求（含排队中的调用），超出上限时会在访问文件系统前返回 `media_busy`。调用取消后不会继续读取后续分块，已经进入线程的文件操作会在结束后才释放并发名额。调用 `close()` 时，传输层会等待在途任务最多 1 秒并关闭 HTTP 会话；如果此后仍有任务或文件操作未完成，`close()` 会抛出 `http_cleanup_incomplete`。

取得上传句柄后，可以调用 `upload_all()` 按并发上限自动上传并确认所有分片，也可以手动逐片调用 `put_part()` 和 `finish_part()`，全部分片确认后再调用 `complete()` 合并。如果批量上传失败或被取消，SDK 会关闭句柄而不会发起合并。

```python
from qq_v2_sdk import MediaInput

file = MediaInput.from_path("report.pdf", kind="file")
async with await api.begin_upload("group", group_openid, file) as upload:
    await upload.upload_all()
    receipt = await upload.complete()
```

## 消息构造器

可以将消息构造器直接传给发送方法的对应参数，也可以调用 `.to_dict()` 生成普通字典。构造器校验失败时会抛出 `ValidationError("invalid_message", ...)`。

- `Markdown(content=None, *, template_id=None, custom_template_id=None, params=None, force_verify_image_resource=None)`：群聊和单聊发送时必须设置 `msg_type=2`。QQ 已废弃这两种场景下的模板，建议优先使用原生 Markdown。`content` 不能与 `template_id`、`custom_template_id` 或 `params` 同时使用；模板模式下必须在 `template_id` 和 `custom_template_id` 中二选一，且只有模板模式接受 `params`（将参数名映射到非空字符串序列）。
- `TuwenCard(title, description, url, pic_url)`：构造 `msg_type=8` 图文卡片，并复用 `official_tuwen_card()` 完成校验。
- `Embed(title, *, prompt=None, thumbnail=None, fields=None)` 和 `Ark(template_id, kv)`：用于频道和频道私信。`fields` 接受字符串序列，`kv` 的值可以是字符串，也可以是由字符串键值映射组成的序列。需要序列参数时，可以传入列表、元组等集合，不能直接传入字符串或字节缓冲区。
- `Button(label, data, *, type, id=None, style=0, visited_label=None, enter=None, reply=None, permission=None, unsupport_tips=None, group_id=None, anchor=None, modal=None)`：类型 `0`、`1`、`2` 分别对应跳转、回调和指令按钮。`enter=True` 仅适用于单聊。可通过非空字符串 `unsupport_tips` 为旧版客户端提供提示文案，省略时不发送该字段。
- `KeyboardBuilder(*, id=None).row(*buttons)`：支持链式添加按钮行，最多 5 行、每行最多 5 个按钮。默认权限类型为 `2`，也接受自定义权限字典。身份组权限（`type=3`）仅适用于子频道。

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

await api.post_group_message(
    group_openid,
    msg_type=2,
    markdown=Markdown("..."),
    keyboard=KeyboardBuilder().row(Button("Next", "/next", type=2)),
)
```

### 二次确认、互斥分组与选图

直接传入 `KeyboardBuilder` 时，发送方法会按会话类型检查键盘。调用 `.to_dict()` 只校验构造器自身的字段。传入原生字典时，SDK 保留原始字段，调用方需要自行检查会话限制。

#### 二次确认

`modal.content` 需要 1 至 40 个字符，至少包含一个字母、汉字、数字、标点或符号，不能包含网址。SDK 会检查带 `://` 或 `www.` 的文本，以及 `mailto:`、`tel:` 和 `sms:` 链接。`confirm_text` 和 `cancel_text` 各最多 4 个字符，省略或留空可使用默认文案。

```python
from qq_v2_sdk import Button, KeyboardBuilder

confirm = KeyboardBuilder().row(
    Button(
        "删除", "delete", type=1, id="delete", modal={"content": "确认删除这条记录？"}
    )
)
```

#### 回调互斥分组

为同组回调按钮（`type=1`）设置相同的 `group_id`。部分 QQ 客户端仍允许点击同组的其他按钮。请在回调处理端按消息和分组限制为只能选择一次。`Button` 默认将原标签作为 `visited_label` 发送，避免点击后文字消失。也可以显式传入 `visited_label` 自定义点击后的文字。SDK 限制分组标识为 1 至 512 个字符，至少需要一个可见字符，不能包含控制字符。只含空白、零宽空格或格式字符的提示和标识会被拒绝，组合表情中的连接符会保留。

```python
from qq_v2_sdk import Button, KeyboardBuilder

choices = KeyboardBuilder().row(
    Button("接受", "accept", type=1, id="accept", group_id="invite"),
    Button("拒绝", "decline", type=1, id="decline", group_id="invite"),
)
```

#### 单聊选图

在单聊指令按钮（`type=2`）上设置 `anchor=1`，点击后会在支持此功能的手机 QQ 上打开选图器。SDK 不会读取或上传图片。[QQ 按钮文档](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/trans/msg-btn.html)说明设置 `anchor` 后客户端会忽略 `enter`。为避免误以为指令会自动发送，SDK 拒绝同时设置 `anchor=1` 和 `enter=True`。

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

picker = KeyboardBuilder().row(
    Button("选择图片", "/photo", type=2, id="photo", anchor=1)
)
await api.post_c2c_message(
    openid, msg_type=2, markdown=Markdown("请选择图片"), keyboard=picker
)
```

## Webhook 服务

```python
host, port = await client.start_webhook()
```

`start_webhook()` 启动内置服务器并返回实际绑定的 `(host, port)`，传入 `port=0` 时由系统分配空闲端口。直连 HTTPS 时请传入服务端 `ssl_context`，也可以由反向代理终结 TLS。同一个客户端不能同时运行内置 Webhook 服务和 WebSocket 网关（`start()`）。`run_webhook()` 接受相同参数并阻塞运行，须在尚未运行事件循环的同步入口中调用。调用 `await client.close()` 会关闭内置服务；若要嵌入外部 Web 框架，请改用 `create_webhook()`，关闭客户端不会停止外部服务器。

## 互动应答

群聊和单聊互动，以及 `GROUP_ADD_ROBOT`、`GROUP_BOT_RECV_SCOPE_CHANGE`、`FRIEND_ADD`、`C2C_MSG_RECEIVE` 事件均支持被动 `reply()`。`GROUP_MSG_RECEIVE` 和 `GROUP_MSG_REJECT` 仅为兼容历史 payload 保留。这类回复使用外层信封 `id` 作为 `event_id`，不占用回复序号。如果互动事件缺少外层 `id`，`Interaction.reply()` 会抛出 `invalid_source`，而 `ack()` 仍使用 `d.id` 正常应答。

Webhook 返回 `op=12` 仅确认回调投递。对于类型为 11 或 12 的互动事件，还需要单独调用 `await event.ack(code)`（结果码 `0` 到 `5`，使用 `d.id`）。收到指令回调后请在 3 秒内先应答，再执行耗时操作。

```python
from qq_v2_sdk import Client, Interaction

client = Client(app_id, app_secret, event_mode="typed")


@client.event
async def on_interaction_create(event: Interaction) -> None:
    if event.requires_ack:
        await event.ack()
```

同一个 `QQAPI` 实例及其 `with_options()` 视图会缓存互动应答结果 300 秒。用相同的成功结果码重复应答会直接返回而不再发请求；改用不同结果码会报 `interaction_conflict`，并发重叠调用会报 `interaction_in_progress`，前一次应答结果未知时后续调用会报 `interaction_ack_unknown`。任务取消后，只有在确认请求尚未发出或被明确拒绝时才可手动重试。


## 官方 v2 适配

五个频道日程方法仍保留以兼容导入，但 QQ 已下线这些接口，调用时会在本地抛出 `V2Error(code="unsupported", status=501)`。`GROUP_MSG_RECEIVE` 和 `GROUP_MSG_REJECT` 仍会识别历史载荷，并标记为由 `GROUP_BOT_RECV_SCOPE_CHANGE` 替代；三个事件都使用 `GROUP_AND_C2C_EVENT`。

对于业务请求，SDK 优先根据业务码判断是否重试，不会仅因 HTTP 429 而重试。限流码、被动回复错误和旧版一次性重试码也不会触发重试。

- 只有收到业务码 `40011027` 时，SDK 才会刷新 Access Token 并重试一次原请求，写请求也不例外。SDK 不会自动重放结果未知的写请求。
- 对于 `GET` 和 `HEAD` 请求，只要业务码在 `50000000` 至 `59999999` 之间，即使收到 HTTP 429，`HTTPTransport` 也会按退避策略和次数上限重试。连接失败或收到不含业务码的 HTTP 500、502、503、504 响应时，同样适用这一规则。

SDK 自行获取 Access Token 时采用不同的重试规则。如果 HTTP 429 响应不含业务码，或 QQ 返回业务码 `100001`，SDK 可以按退避策略和次数上限重试。

## 事件订阅

从 `Intents.none()`、`Intents.default()` 或 `Intents.all()` 开始，按需把下列布尔属性设为 `True` 或 `False`；如果已知具体事件名，也可以直接调用 `Intents.from_events()` 选中对应事件族。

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

`Intents.from_raw(mask)` 支持用 `0..2**32-1` 范围内的整数显式构造 32 位订阅掩码。`|` 和 `&` 作用于整个 32 位掩码并保留未知位，`~` 只对 SDK 已知事件族求补，因此两次取反不会恢复未知位；移除特定订阅位并保留其余未知位时请使用减法 `-`。其他构造方法仍会拒绝未知位。

::: qq_v2_sdk.Intents
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_attributes: false
      show_docstring_raises: false

## 异常

`V2Error` 及其全部子类均从 `qq_v2_sdk` 导出：`APIError`、`AuthError`、`ForbiddenError`、`NotFoundError`、`BadRequestError`、`RateLimitError`、`PassiveReplyError`、`WakeupError`、`ServerError`、`NetworkError` 和 `ValidationError`。原有捕获 `V2Error` 的代码会自动覆盖所有子类，且 Access Token 错误子类保持原有的 `code` 和 `status` 字段。完整分类表见[核心概念](concepts.md)。
业务码 `40034122` 和 `40034123` 会抛出 `WakeupError`，错误码分别为 `wakeup_quota_exhausted` 和 `wakeup_unsupported`；错误信息不包含 QQ 原始响应正文。

只读属性 `retry_after_seconds` 会把 `Retry-After` 响应头中的秒数或 HTTP 日期解析为非负秒数（缺失或无法解析时返回 `None`），`retry_after` 保留原始响应头字符串。

## 原生接口

通过 `client.api` 可以直接调用 QQ 接口；如果应用自行创建了 `HTTPTransport`，也可以直接传给 `QQAPI`。单次接口用 `await` 调用，分页辅助方法用 `async for` 遍历。

```python
async def reply(client, event):
    data = event.payload["d"]
    return await client.api.post_group_message(
        data["group_openid"],
        content="收到",
        msg_id=data["id"],
        msg_seq=1,
    )
```

上例在低层接口中手动传入 `msg_id` 与 `msg_seq`。对同一条消息发送多条回复时请使用不同的 `msg_seq`；`operation_id` 仅用于关联写入错误，业务去重仍由应用负责。媒体上传与图文卡片示例见[快速开始](quickstart.md)。

### 独立构造消息请求

框架如果自行排队和调度发送，可以用下列同步函数生成 `RequestSpec`。它们与对应的 `QQAPI` 方法共用消息校验逻辑，构造时无需创建客户端，也不会获取令牌或发送请求。

```python
from qq_v2_sdk import build_group_message_request

spec = build_group_message_request("group/42", content="OK", msg_id="m1", msg_seq=2)
assert spec.method == "POST"
assert spec.path == "/v2/groups/group%2F42/messages"
assert spec.json_body == {"msg_type": 0, "content": "OK", "msg_id": "m1", "msg_seq": 2}
```

| 从 `qq_v2_sdk` 导入的函数 | 对应的 `QQAPI` 方法 |
| --- | --- |
| `build_group_message_request` | `post_group_message` |
| `build_c2c_message_request` | `post_c2c_message` |
| `build_c2c_stream_message_request` | `post_c2c_stream_message` |
| `build_channel_message_request` | `post_message`, `post_keyboard_message` |
| `build_dm_message_request` | `post_dms` |

消息参数沿用对应发送方法的定义。仅限关键字传入的 `environment` 默认为 `"production"`，传输层读取 `spec.url` 时才会校验地址。构造请求不会预留回复序号，对同一条消息被动回复多次时，请为每次回复指定不同的 `msg_seq`。仅在调用 `QQAPI` 发送时传入 `operation_id`。

目标 ID 不能是单独的 `.` 或 `..`，以免 HTTP 客户端折叠路径。发送群聊或单聊消息时，`msg_type=2` 必须提供 `markdown`，即使已经传入键盘。

构造函数会保存结构化消息字段和 `extra_body` 的 JSON 快照。这些字段和频道图片表单中的结构化字段必须能编码为 JSON，且数字必须是有限值。编码失败时，SDK 会在发送前抛出 `ValidationError`，错误码为 `invalid_request`，阶段为 `not_sent`。通过 `QQAPI` 发送时，异常会保留本次调用的 `operation_id`，省略时沿用视图的默认值。

频道消息传入 `file_image` 后，请求体放在 `spec.multipart` 中，`spec.json_body` 为空。使用 `FilePart` 时，请保持数据源可读直到发送结束。频道私信只支持图片链接。若直接通过传输层发送，应用需要自行检查消息回执，结果不确定时请勿直接重试。

### 原始请求与字段扩展

对于尚未封装成类型化方法的 QQ OpenAPI 接口，可调用 `QQAPI.request(method, path, *, params=None, json_body=None, multipart=None, operation_id=None)`，传入大写 HTTP 方法和以 `/` 开头的相对路径。该入口复用与类型化方法相同的鉴权、并发限制、超时与写入语义，并返回包含 `data`、`status` 和 `trace_id` 的 `HTTPResult`。

传输层会在等待并发名额或 Access Token 之前对查询参数、普通 JSON 请求体和表单字段做快照。如果 QQ 返回业务码 `40011027`，传输层会在刷新令牌后复用该快照重试请求。使用 `FilePart` 时，请在请求完成前保持底层媒体源可读。它的 `blob` 需要提供字节数 `size`、关闭状态 `closed` 和异步返回字节块的 `chunks()` 方法。

```python
from urllib.parse import quote

result = await client.api.request(
    "GET",
    f"/v2/groups/{quote(group_openid, safe='')}/announces",
    params={"limit": 10},
)
print(result.data, result.status, result.trace_id)
```

部分消息和查询方法支持传入 QQ 新开放的扩展字段：`post_group_message`、`post_c2c_message`、`post_c2c_stream_message`、`post_message`、`post_dms` 和 `post_keyboard_message` 接受 `extra_body`，`get_group_announces` 接受 `extra_query`。请只传入 QQ 已为该接口开放的字段；任何与方法标准参数同名（包括保持默认值的参数），或试图覆盖鉴权、身份、回复来源及受校验字段的扩展键，都会在发送前抛出 `V2Error`（错误码为 `invalid_request`）。

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_raises: false
      show_docstring_yields: false

在 `HTTP_TARGETS` 中，每个 `Endpoint.source` 记录 QQ 官方文档或 `botpy` 源码 URL，`Endpoint.since` 记录引入该接口的 SDK 版本，`Endpoint.deprecated` 标记已废弃接口；这些元数据独立于机器人权限与实测状态。

## 底层传输

- `HTTPTransport` 管理 Access Token 刷新和出站 HTTP 连接池。调用 `request()` 返回包含响应数据、HTTP 状态码与跟踪号的 `HTTPResult`。自行创建 `HTTPTransport` 时，请在退出时调用 `await http.close()`。
- `GatewayGroup` 管理一组 WebSocket 分片。`IdentifyBudget` 协调跨分片的 `IDENTIFY` 建连频控，`ShardIngress` 记录各分片最近一次确认处理的事件序号。
- `Webhook.handle(request)` 对原始请求体做 Ed25519 验签，分发事件后返回 `(body, status)`。可以直接传入 `aiohttp.web.BaseRequest`（包括 `web.Request`）或 `StreamingRequest`，不要预先读取或修改请求体。

### 运行诊断

`client.diagnostics()` 返回冻结的同步快照，包含客户端生命周期、`HTTPTransport` 的计数与状态、`GatewayGroup` 的状态以及每个分片的快照。`HTTPTransport.diagnostics()`、`Gateway.diagnostics()` 和 `GatewayGroup.diagnostics()` 同样同步执行，绝不会发起网络请求。快照只保留有界计数、状态标志、分片分配、会话 ID 是否存在、心跳 ACK 年龄和脱敏错误元数据，不包含 secret、Token、OpenID、消息原文、请求正文或上传内容。

### 传输配置

`Client`、`HTTPTransport` 和 `Webhook` 均可通过 `transport_config` 参数接收不可变的 `TransportConfig`，并在构造配置时立即校验全部字段。`Client` 会把同一份配置传给它创建的 `HTTPTransport` 和 `Webhook`。出站 HTTP 连接池与入站 Webhook 并发上限彼此独立。

`proxy` 默认为 `None`，接受 HTTP 或 HTTPS 代理地址，作用于 SDK 自建的 Access Token、OpenAPI、WebSocket 及预签名上传连接。预签名上传使用独立连接池，不附带 QQ 凭据或 Cookie，也不跟随重定向，同时复用共享的 TLS 上下文和 `connector_limit`。WebSocket 连接使用传给 `GatewayGroup` 的 `ssl_context`（使用 `Client` 时自动共享）。入站 Webhook 不受 `proxy` 影响。

`max_concurrency` 限制同时进行的 `HTTPTransport.request()` 请求数；`max_pending` 限制排队中与进行中的 `HTTPTransport.request()` 总数，并分别复用作本地文件准备以及启用缓存时在途不同上传资源的排队上限。预签名 PUT 使用独立连接池，受 `upload_concurrency` 和 `connector_limit` 限制；调用 `close()` 会取消并等待在途上传结束。自定义的 `session_factory` 和外部传入的 `ws_session` 需自行配置代理和 TLS，`HTTPTransport` 仍负责关闭由 `session_factory` 创建的会话。

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `max_concurrency` | 6 | 同时进行的 `HTTPTransport.request()` 请求数。 |
| `connector_limit` | 8 | 默认出站 HTTP 连接池大小，必须大于 `max_concurrency`。 |
| `max_pending` | 32 | 排队中与进行中的 `HTTPTransport.request()` 请求总数（至少为 `max_concurrency`）；同时分别作为本地文件准备和启用缓存时在途不同上传资源的上限。 |
| `gateway_queue_size` | 64 | 正整数，每个 WebSocket 分片可排队等待处理的 Dispatch 事件数（不含当前正在接收的一条）。 |
| `webhook_max_concurrency` | 16 | Webhook 并发处理的入站 HTTP 请求数和共享在途处理任务数，两者分别受此上限限制。 |
| `upload_concurrency` | 3 | 每个实例分别限制文件元数据检查、摘要计算、分片读取和预签名 PUT 的并发数；每次 `upload_all()` 再取该值与服务端 `upload_config.concurrency`（默认 1）的较小值。 |
| `media_cache_capacity` | 0 | 单个传输实例缓存的上传回执条数。设为 0 时关闭缓存与上传合并。 |
| `body_timeout` | 5.0 | 读取入站 Webhook 请求体的超时秒数。 |
| `handler_timeout` | 5.0 | 共享 Webhook 接收任务的超时秒数，并发重投不会延长该时限。 |
| `proxy` | `None` | SDK 自建出站连接使用的 HTTP 或 HTTPS 代理地址。 |

`HTTPTransport` 上单次 HTTP 请求的 `timeout` 参数保持不变。所有时长字段都必须是正的有限数值。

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
