# 更新记录

本项目采用 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式和[语义化版本](https://semver.org/lang/zh-CN/)。

## 未发布

## 1.1.0 - 2026-12-26

### 新增

- 支持独立构造群聊、单聊、单聊流式消息、频道消息和频道私信的 `RequestSpec`，无需创建客户端或访问网络。
- `Button` 支持二次确认弹窗、回调按钮互斥分组和单聊指令选图。弹窗提示和分组标识都需要可见内容。构造器会拒绝含常见链接的提示，以及超长或含控制字符的分组标识。不同客户端对分组的支持有差异，请在回调处理端保证互斥。
- 单聊消息和流式回复支持通过 `suggest_prompt` 提供建议。`message_type=104` 的消息通过只读属性 `message.nudge` 提供戳一戳数据。
- 支持回复 `GROUP_BOT_RECV_SCOPE_CHANGE` 通知。该事件替代了 `GROUP_MSG_RECEIVE` 和 `GROUP_MSG_REJECT`，SDK 仍能识别这两个旧事件。
- 新增 `Client`、HTTP 传输和 WebSocket 分片组的同步冻结诊断快照；快照不暴露敏感数据，也不会访问网络。

### 修复

- 消息接口拒绝仅为 `.` 或 `..` 的目标标识，群聊和单聊消息指定 `msg_type=2` 时必须提供 `markdown`。
- 消息接口中的消息字段、扩展字段、C2C 流式建议和频道图片表单字段编码失败时，在发送前抛出 `ValidationError`；频道 Markdown 不得与 `file_image` 同时出现。保留编码失败时的操作标识。
- 单聊流式回复在 `replace` 模式下发送前校验正文前缀；不符合最近一次成功正文的分片会在本地失败，不发送请求也不推进流。
- `Button` 默认将原标签作为 `visited_label` 发送，避免点击后按钮文字消失。显式传入的标签和原生字典保持不变。
- 保留已下线的 5 个频道日程方法，调用时在本地抛出 `V2Error(code="unsupported", status=501)`，不再发送请求。
- 对于业务请求，SDK 仅在收到业务码 `40011027` 时刷新令牌并重试一次。业务码 `50000000` 至 `59999999` 仅触发读取请求重试。不含业务码的 HTTP 429 响应和旧版一次性重试码不再触发重试。
- 将 QQ 业务码 `40034122` 和 `40034123` 分类为公开的 `WakeupError`，错误码分别为 `wakeup_quota_exhausted` 和 `wakeup_unsupported`。

## 1.0.1 - 2026-12-23

### 修复

- `EventBus.publish()` 先检查订阅队列容量和字节预算，再绑定订阅者专属客户端视图：因容量不足触发 `subscription_gap` 而被拒绝的事件不再额外创建 `with_options(owner=...)` 视图，已关闭的订阅也不再绑定客户端。

## 1.0.0 - 2026-12-21

### 新增

- 新增 `Client.setup_hook()`、`Client.start_webhook()` 和 `Client.run_webhook()`，用于运行内置 Webhook 服务。
- 新增 `MediaInput` 来源和 `QQAPI.begin_upload()`，支持用 `upload_all()` 并发分片预签名上传，并新增 `TransportConfig.upload_concurrency`（默认 3）。
- 支持先上传再发送媒体，发送失败时保留上传回执。
- 新增可选的有界媒体缓存，合并相同资源的并发上传并遵守 QQ 返回的有效期。
- 新增独立事件监听 `Client.listen()`、`add_listener()`、`remove_listener()` 和 `wait_for()`。
- 新增 `TransportConfig.gateway_queue_size` 和每个 WebSocket 分片的独立分发队列，队列满时报 `gateway_queue_full`。
- 新增 `QQAPI.request()`，用于调用未内置方法的 QQ 接口；消息发送方法接受 `extra_body`、`get_group_announces` 接受 `extra_query` 扩展关键字。
- 新增不可变的 `TransportConfig`，用于配置 HTTP 连接池、并发上限和超时；`Client`、`HTTPTransport` 和 `Webhook` 可以通过 `transport_config` 传入。其可选字段 `proxy` 让 SDK 自建的 Token、OpenAPI、WebSocket 和预签名上传连接经由 HTTP(S) 代理。
- 新增 `Client` 原始事件钩子 `on_raw_event`，在每个 `op=0` 分发事件进入专用回调前调用；新增 `Intents.from_raw()` 显式构造 32 位订阅掩码，并支持用减法移除订阅位。
- 新增 `V2Error` 子类，覆盖 `APIError`、`NetworkError` 和 `ValidationError` 三大分类，并新增只读属性 `retry_after_seconds`。
- 设置 `event_mode="typed"` 后，可使用类型化回调和 `on_unknown_event`。
- 新增 `Markdown`、`TuwenCard`、`Embed`、`Ark`、`Button` 和 `KeyboardBuilder` 消息构造器，消息方法可直接传入或通过 `.to_dict()` 转为字典。
- 新增可选的 `Button.unsupport_tips`，用于提示旧版客户端不支持按钮操作。
- 新增 `tools/protocol_diff.py`，用于比较 SDK 与 QQ 官方 API v2 Markdown 快照；`Endpoint` 新增 `source`、`since` 和 `deprecated` 字段。
- 新增 `parse_event()` 和不可变的高层事件模型（`Event`、`GenericEvent`、`ConnectionEvent`、`Notification`、`Interaction` 及各类消息），用于在客户端之外解析 `op=0` 事件信封。
- 消息模型新增回复方法（`reply`、`reply_private`），配合 `ReplySequencer` 和 `SentMessage.recall` 使用。
- 新增单聊流式回复：`C2CMessage.reply_stream()` 返回 `StreamReply`，用 `await stream.send(content)` 逐片续发。
- 支持事件被动回复，并防止重复应答同一互动。
- 新增事件分发、HTTP 请求、Webhook 验签、网关心跳和媒体发送的本地性能基准，支持反复启停和长时间运行检查。

### 修复

- 修复 `Webhook.handle()` 接收 `aiohttp.web.Server` 传入的 `BaseRequest` 时返回 HTTP 500 的问题。
- 保留 `SentMessage` 的原有导入路径，媒体发送与回复使用同一种回执。
- 为可变上传缓冲区创建快照，在文件准备前拒绝无效来源。
- 传输关闭导致共享上传中止时，向等待者报告 `stale_generation`，不取消等待者。
- 后到请求可以共享正在计算的摘要，文件操作完成后才释放并发名额。
- 消息构造器支持只读映射和序列，缺少 `msg_type=2` 时明确提示 Markdown 的发送要求。
- 保留显式指定的上传文件名，发送前拦截已经过期的媒体回执。
- 限制本地文件准备的并发数，同一文件版本的并发请求共享摘要计算。
- 共享上传结束时立即释放名额，回执有效期从上传成功时开始计算。
- 为订阅缺口通知预留独立容量，新增 `Client.has_listener()` 查询监听器状态。
- 允许事件回调创建的后台任务使用 `wait_for()`。
- 防止尚未结束的 READY 回调恢复失效会话，保留与回调异常同时到达的终止性网关关闭码。
- 取消互动应答或流式续片时，如果请求尚未发出或已被明确拒绝，可以手动重试。
- 只注册通用回调时，已知且有效的事件不再构造模型；含有非有限数值或超过结构上限的载荷在 `GenericEvent` 中省略，并标记 `payload_omitted=True`。
- 互动事件缺少外层 ID 时，明确提示无法被动回复。
- 允许已校验且不超过 5 MiB 的 `file_data` 上传通过请求 JSON 大小检查；直传请求体每次请求只编码一次，Token 刷新重试复用同一份字节。
- 修复请求排队、等待令牌或收到 401 后重试时，请求体随调用方修改而变化的问题。
- Webhook 同签名的并发重试只调用一次事件回调。关闭 Webhook 时会取消慢读体请求，成功投递后即使所有等待者已取消，Webhook 仍保持在线。
- 修复某个 WebSocket 分片的回调报错时其他分片也停止接收事件的问题。
- 不支持能力的提示文案去掉原型字样，沙箱拒绝提示说明当前 SDK 不支持沙箱；在 Python 3.10 至 3.12 上接受 `unittest.mock.create_autospec` 包装的异步回调，在 Python 3.13 及更高版本上避免协程检查的弃用警告。
- 上传准备和分页时收到的无效 ID、上传地址和游标按响应错误处理，调用方输入错误仍抛出 `ValidationError`。
- 去掉事件解析、构建只读视图和导出可修改副本时的重复深拷贝。

## 0.1.0 - 2026-12-18

### 新增

- 支持 QQ 机器人 API v2 的异步 HTTP、WebSocket 和 Webhook 传输，覆盖 102 个 HTTP 接口和 62 种事件。
- 提供 `Client` 事件回调和 `Intents` 订阅配置。应用和框架适配器也可以直接调用 `QQAPI`。
- 支持群聊和单聊回复、媒体上传、图文卡片，以及带类型标注的事件视图。
- 提供适用于 Python 3.10 及以上版本的可运行示例、双语入门指南和接口参考。
