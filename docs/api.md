# API reference

::: qq_v2_sdk
    options:
      members: false

## Client

::: qq_v2_sdk.Client

## Intents

::: qq_v2_sdk.Intents

## QQAPI

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true

## Transport configuration

`Client`, `HTTPTransport` and `Webhook` accept an immutable `TransportConfig` as `transport_config`. Validation errors are raised when the configuration is created. A `Client` passes its own configuration to the HTTP transport and Webhook it creates, so both share the same configuration. The connection pool serves outbound HTTP only, and inbound Webhooks use their own concurrency limit.

`proxy` defaults to `None` and accepts an HTTP(S) proxy URL for the Token, OpenAPI, WebSocket and presigned upload connections the SDK creates itself. Presigned uploads send no QQ credentials or cookies and do not follow redirects; their pool is separate from the shared HTTP pool and reuses its TLS context and connection limit. WebSocket connections use the `ssl_context` passed to `GatewayGroup`, which is shared when you use `Client`. Inbound Webhooks are not affected by `proxy`.

`max_concurrency` and `max_pending` limit `HTTPTransport.request()` only. Presigned PUT uploads use a separate pool and are still bounded by `connector_limit`; `close()` cancels and waits for uploads in progress.

A custom `session_factory` and a `ws_session` you pass in configure their proxy and TLS themselves, and `HTTPTransport` still closes sessions created by the factory.

| Field | Default | Meaning |
| --- | --- | --- |
| `max_concurrency` | 6 | `HTTPTransport.request()` calls in progress at the same time. |
| `connector_limit` | 8 | Size of the default HTTP connection pool; must be greater than `max_concurrency`. |
| `proxy` | `None` | HTTP or HTTPS proxy URL for connections the SDK creates. |
| `max_pending` | 32 | `HTTPTransport.request()` calls waiting or in progress; at least `max_concurrency`. |
| `webhook_max_concurrency` | 16 | In-flight tasks and HTTP callback requests handled by the Webhook, each limited to this many at a time. |
| `body_timeout` | 5.0 | Seconds allowed for reading an inbound Webhook request body. |
| `handler_timeout` | 5.0 | Seconds allowed for the shared Webhook receive task; retries do not extend it. |

The per-request `timeout` of HTTP calls is unchanged. All duration fields must be positive finite numbers.

```python
from qq_v2_sdk import Client, TransportConfig

transport = TransportConfig(
    max_concurrency=4, connector_limit=8, proxy="http://127.0.0.1:8080"
)
client = Client(app_id, app_secret, transport_config=transport)
```

## Transports

::: qq_v2_sdk.transport
    options:
      members: [TransportConfig, HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
