# qq-v2-sdk

`qq-v2-sdk` 为 Python 3.10 及以上版本提供 QQ 官方机器人 API v2 的异步支持，覆盖 97 个原生 HTTP 接口和 62 种事件。

独立开发机器人时，可以从 `Client` 开始：它统一管理 HTTP、WebSocket 和 Webhook 的生命周期，并在收到事件时调用你注册的处理函数。如果要接入自行管理连接的宿主框架，可以直接组合使用 `QQAPI` 和 `HTTPTransport`。

- [快速开始](quickstart.md)：通过 WebSocket 回复群聊 @ 消息与单聊消息，运行或嵌入 Webhook 服务，发送图片和图文卡片。
- [核心概念](concepts.md)：配置事件订阅与分片，注册非阻塞监听器，并根据错误类型和写入阶段安全处理重试。
- [接口参考](api.md)：查阅事件模型、回复与流式消息、媒体上传与缓存、消息构造器、`QQAPI` 及底层传输配置。
- [更新记录](changelog.md)：按版本查看新增功能与问题修复。

[中文说明](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.zh-CN.md) · [QQ 机器人官方文档](https://bot.q.qq.com/wiki/develop/api-v2/)
