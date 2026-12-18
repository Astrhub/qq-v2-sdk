# 接口参考

从 `qq_v2_sdk` 导入所需的类。下面的签名由 SDK 源码生成，参数名和返回类型与英文版一致。

::: qq_v2_sdk
    options:
      members: false
      show_docstring_description: false

## 客户端

`Client` 管理 HTTP 连接池、WebSocket 分片和可选的 Webhook。每个实例只绑定一个机器人。

| 参数 | 用途 |
| --- | --- |
| `app_id`、`app_secret` | QQ 开放平台分配的应用 ID 和密钥。应用 ID 使用字符串。 |
| `intents` | WebSocket 订阅掩码，省略时使用 `Intents.default()`。 |
| `shard_mode`、`shard` | 默认自动分片。手动模式下用 `(index, count)` 指定分片编号和总数。 |
| `max_auto_shards` | 自动分片上限，默认为 32。 |
| `ssl_context` | HTTP 和 WebSocket 共用的 TLS 上下文。 |
| `environment` | 默认为生产环境 `production`，沙箱使用 `sandbox`。 |

使用 `@client.event` 注册异步回调，也可以在子类中覆写同名方法。回调接收 `RawEnvelope`，原始数据在 `event.payload` 中。启动和关闭方式见[核心概念](concepts.md)。

::: qq_v2_sdk.Client
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false

## 事件订阅

用 `none()`、`default()` 或 `all()` 创建订阅，也可以把 QQ 事件名传给 `from_events()`。以下属性都可以设置为 `True` 或 `False`。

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
| `audio_or_live_channel_member`、`audio_action` | 音视频成员进出、音频控制和麦克风事件 |
| `message_audit` | 消息审核结果 |

::: qq_v2_sdk.Intents
    options:
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_attributes: false
      show_docstring_raises: false

## 原生接口

通过 `client.api` 调用原生接口，或将已有的 `HTTPTransport` 传给 `QQAPI`。普通异步方法使用 `await`，分页迭代器使用 `async for`。

~~~python
async def reply(client, event):
    data = event.payload["d"]
    return await client.api.post_group_message(
        data["group_openid"], content="收到", msg_id=data["id"], msg_seq=1,
    )
~~~

`msg_id` 是被回复的消息 ID，`msg_seq` 区分对它的多次回复。`operation_id` 用于关联错误，不能代替去重。媒体上传和图文卡片示例见[快速开始](quickstart.md)。

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_yields: false

## 底层传输

- `HTTPTransport` 管理令牌和连接池，`request()` 返回含响应数据、HTTP 状态和跟踪号的 `HTTPResult`。自行创建的传输需要调用 `await http.close()` 关闭。
- `GatewayGroup` 管理一组 WebSocket 连接。`IdentifyBudget` 协调建连额度，`ShardIngress` 记录各分片成功处理的序号。
- `Webhook.handle(request)` 验签并分发事件，返回响应体和 HTTP 状态码。请求体必须保留原始字节。

::: qq_v2_sdk.transport
    options:
      members: [HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
      show_docstring_description: false
      show_docstring_parameters: false
      show_docstring_returns: false
      show_docstring_raises: false
