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

你可以用 `@client.event` 注册异步回调，也可以在子类中覆写对应的 `on_*` 方法。回调接收一个 `RawEnvelope`，通过 `event.payload` 即可读取原始事件。关于客户端的启动和关闭，请参阅[核心概念](concepts.md)。

::: qq_v2_sdk.Client
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false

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

::: qq_v2_sdk.Intents
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_attributes: false
      show_docstring_raises: false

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

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_yields: false

## 底层传输

- `HTTPTransport` 管理 Access Token 和 HTTP 连接池。调用 `request()` 后，可以从返回的 `HTTPResult` 中读取响应数据、HTTP 状态码和跟踪号。如果自行创建了 `HTTPTransport`，请在使用完毕后调用 `await http.close()`。
- `GatewayGroup` 管理一组 WebSocket 连接。`IdentifyBudget` 负责并发建连频控（Identify 速率限制），`ShardIngress` 则记录各分片最近一次成功处理的事件序号。
- `Webhook.handle(request)` 用原始请求体验签，分发事件后返回响应体和 HTTP 状态码。请将请求直接传入，不要预先读取或改写请求体。

::: qq_v2_sdk.transport
    options:
      members: [HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_raises: false
