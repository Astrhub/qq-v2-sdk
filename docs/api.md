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

`Client`, `HTTPTransport` and `Webhook` accept an immutable `TransportConfig` as `transport_config`. A `Client` passes its own configuration to the HTTP transport and Webhook it creates, so both share the same configuration. The connection pool serves outbound HTTP only, and inbound Webhooks use their own concurrency limit. Validation errors are raised when the configuration is created.

| Field | Default | Meaning |
| --- | --- | --- |
| `max_concurrency` | 6 | HTTP requests in progress at the same time. |
| `connector_limit` | 8 | Size of the default HTTP connection pool; must be greater than `max_concurrency`. |
| `max_pending` | 32 | Requests waiting or in progress; at least `max_concurrency`. |
| `webhook_max_concurrency` | 16 | In-flight tasks and HTTP callback requests handled by the Webhook, each limited to this many at a time. |
| `body_timeout` | 5.0 | Seconds allowed for reading an inbound Webhook request body. |
| `handler_timeout` | 5.0 | Seconds allowed for the shared Webhook receive task; retries do not extend it. |

The per-request `timeout` of HTTP calls is unchanged. All duration fields must be positive finite numbers.

```python
from qq_v2_sdk import TransportConfig

transport = TransportConfig(max_concurrency=4, connector_limit=8)
```

## Transports

::: qq_v2_sdk.transport
    options:
      members: [TransportConfig, HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
