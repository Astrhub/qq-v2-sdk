# qq-v2-sdk

使用 `qq-v2-sdk`，你可以在 Python 3.10 及以上版本中通过 asyncio 调用 QQ 官方机器人 API v2。SDK 覆盖 102 个 HTTP 接口和 62 种事件。

从头开发机器人时，可以先用 `Client`。它会管理连接，并在收到事件时调用你注册的处理函数。如果已有框架负责管理连接，可以直接使用 `QQAPI` 和 `HTTPTransport`。

- [快速开始](quickstart.md)：回复群聊中的 @ 消息和单聊消息，接收 Webhook 回调，发送图片和图文卡片。
- [核心概念](concepts.md)：订阅事件、配置分片，判断请求失败后能否重试。
- [接口参考](api.md)：查阅客户端、QQ 接口和底层传输的参数及返回类型。
- [更新记录](changelog.md)：按版本查看变更。

[中文说明](https://github.com/Astrhub/qq-v2-sdk/blob/main/README.zh-CN.md) · [QQ 机器人官方文档](https://bot.q.qq.com/wiki/develop/api-v2/)
