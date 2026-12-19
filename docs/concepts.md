# Concepts

## Intents

WebSocket subscriptions apply to entire event families. For example, selecting `C2C_MESSAGE_CREATE` also subscribes you to group events because they share the same intent bit. `Intents.default()` includes public guild messages, group and C2C events, and interactions. Connection events (`READY` and `RESUMED`) need no subscription.

Choose event families by setting flags such as `intents.interaction`, or pass event names to `Intents.from_events()`. Set the flags before creating the client, which takes a copy of the mask. `Intents.all()` selects every family but doesn’t grant additional permissions. `Intents.from_raw(mask)` accepts an explicit integer in `0..2**32-1` for bits the SDK does not expose; your bot still needs QQ permission for the events those bits subscribe to. `|` and `&` apply union and intersection across the whole 32-bit mask, including unknown bits, while `~` returns only the complement within the SDK-known event families, so flipping twice does not restore unknown bits. To remove specified subscription bits and keep the remaining unknown bits, use subtraction.

For Webhooks, configure subscriptions in the QQ Bot developer console instead.

~~~python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected - messages
print(int(selected))
~~~

## Dispatch and shards

By default, named handlers such as `on_ready` receive a `RawEnvelope`. Set `event_mode="typed"` on `Client` to receive typed models instead. In either mode, `@client.event` overrides the subclass method of the same name on that instance.

In typed mode, `on_unknown_event` receives a `GenericEvent` for unknown event types and malformed fields. Without a dedicated handler, the SDK validates known events but skips model construction for valid ones. If only a dedicated handler is registered, a field error raises `invalid_typed_event` and the event remains unacknowledged.

If the payload contains a non-finite number or exceeds 32 levels of nesting or 4,096 nodes, `on_unknown_event` receives only the available `op`, `t`, `id` and `s` fields and transport metadata. Check `event.payload_omitted` before reading `event.data`. The SDK acknowledges delivery only after the callback succeeds. Without this fallback, parsing still raises `ValidationError`.

~~~python
from qq_v2_sdk import Client, GenericEvent, GroupMessage


def register(client: Client) -> None:
    @client.event
    async def on_group_at_message_create(event: GroupMessage) -> None:
        print(event.group_openid, event.content)

    @client.event
    async def on_unknown_event(event: GenericEvent) -> None:
        print(event.name, event.schema_missing, event.schema_invalid)
~~~

To observe every `op=0` dispatch, including `READY`, `RESUMED` and unknown future events, register an async `on_raw_event(envelope)` with `@client.event` or as a subclass method. The SDK awaits it before the dedicated handler; it receives a deep copy of the payload, so changes do not affect later handlers, session state or acknowledgements. If it raises an exception or is cancelled, or if you close the client inside the hook, that event is not acknowledged.

The SDK waits for the handler to return successfully before it advances the shard’s sequence number or acknowledges a webhook. Concurrent retries with the same signature share one handler call on the same `Webhook` instance. If you need durable delivery, save the event before returning and process it separately.

Each shard reads control frames independently while one worker delivers events in order. Heartbeats and Resume use the last sequence the receiver accepted. If the queue fills, the SDK reports `gateway_queue_full`, disconnects and discards unacknowledged local events. QQ may redeliver them on Resume, so make handlers idempotent. If QQ invalidates a session, the next connection uses Identify even if a pending READY handler returns later. A fatal close takes precedence over a simultaneous handler failure.

In a single WebSocket shard, an exception from a callback propagates to the caller. With multiple shards, an ordinary exception from a raw or named callback stops only that shard; `GatewayGroup.status()` marks it `handler_failed` and `reload_required`, and the SDK does not automatically replay the event. If every shard fails, the group fails. Cancellation and gateway authentication errors are not isolated.

In automatic mode, the client uses the shard count QQ recommends. If that count exceeds `max_auto_shards` (32 by default), the client raises `shard_capacity` before opening any WebSocket connections. To run a single shard manually, set `shard=(index, count)` with a zero-based index. Each shard tracks its own sequence number, but all shards in the group share QQ’s Identify rate limit.

~~~python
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
~~~

Use `client.run()` in synchronous code or `await client.start()` in a running event loop. Override `setup_hook()` to initialize the client once after the HTTP pool opens and before the gateway or built-in Webhook server starts. Entering `async with` runs setup without starting either server. For an embedded Webhook outside a context manager, setup runs before the first verified dispatch. Setup failure or leaving the context closes the client. Create a new client to restart.

## Event listeners

Register an independent listener with `@client.listen("READY")` or `client.add_listener("READY", handler, capacity=64, timeout=5)`. The latter returns a `Subscription`. Use `await subscription.close()` or `client.remove_listener("READY", handler)` to unsubscribe. Each listener processes accepted events in order without holding up acknowledgement. Raw listeners receive independent copies; typed listeners share a read-only model. Use `"*"` to include unknown or malformed events.

Use `await client.wait_for(name, check=predicate, timeout=seconds)` in a listener, not a blocking primary handler. The predicate is synchronous. The temporary subscription ends on a match, timeout (`asyncio.TimeoutError`), cancellation or shutdown (`service_stopped`). Calling `wait_for` directly in a primary handler or `setup_hook()` raises `RuntimeError`. A separate task can wait for later events, but the handler must return without waiting for that task.

Up to 32 subscriptions, including waits, share a 16 MiB queue budget. Each queue holds up to 64 events. The default listener timeout is 5 seconds (maximum 60). The example allows 45 seconds for a 30-second wait and the reply.

Register `async def on_error(name, error)` with `@client.event` to handle failures. Overflow stops the affected subscription with `subscription_gap`. Ordinary failures and gap notifications each allow 32 concurrent reports. If a limit is reached, the SDK logs further reports instead. Use `client.has_listener(name, callback)` to check whether the exact registration is still active, using `"*"` for a wildcard. Registering again only restores future delivery.

[See the complete listener example.](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py)

## Errors

`V2Error` keeps the fields `code`, `http_status`, `business_code`, `trace_id`, `retry_after` and `as_dict()`. `retry_after_seconds` is a read-only property that converts the `Retry-After` delay or HTTP date to seconds, and returns `None` when the header is missing or unparseable. Its subclasses group common failures:

| Class | Raised for |
| --- | --- |
| `APIError` | QQ business errors not covered by a more specific class. |
| `AuthError`, `ForbiddenError`, `NotFoundError`, `BadRequestError` | HTTP 401, 403, 404 and other 4xx responses. |
| `RateLimitError` | HTTP 429, known rate limit codes and error 50002 from the C2C streaming endpoint. |
| `PassiveReplyError` | Passive reply errors such as 304027 and 304103, including the quota code 40034128 (`code` `passive_quota_exhausted`, `status` 429). It takes precedence over `RateLimitError`. |
| `ServerError` | HTTP 5xx responses. |
| `NetworkError`, `ValidationError` | Connection failures and invalid inputs before sending. |
| `GatewayClosed` | WebSocket closures, with the close code as `business_code`. |

Passive reply errors (304027, 304103, 40034024, 40034025, 40034005, 40034026, 40034027, 40034128) are not ordinary rate limits: retrying the same reply does not restore the reply quota. Handle errors by business code and `phase`, and do not replay writes blindly.

```python
from qq_v2_sdk import PassiveReplyError, RateLimitError, V2Error

try:
    await client.api.post_group_message(group_openid, content="Hello!", msg_id=msg_id)
except PassiveReplyError as exc:
    print("reply not delivered", exc.business_code, exc.phase)
except RateLimitError as exc:
    print("slow down", exc.retry_after_seconds)
except V2Error as exc:
    print(exc.code, exc.phase, exc.operation_id)
```

Token error 100001 raises `RateLimitError`. If the initial token request returns HTTP 200 with this code, `http_status` is 200 while the legacy fields remain `code="qq_api_error"` and `status=502`. A failed refresh after HTTP 401 keeps `code="token_refresh_failed"`. Codes 100007 and 100016 indicate authentication failures.

## Errors and idempotency

When a call raises `V2Error`, use `code` to identify the SDK error and `http_status`, `business_code` and `trace_id` to investigate the response from QQ. An explicit HTTP 401 lets the SDK refresh the access token once and retry. For other failures, check `phase` before deciding whether to retry a write:

- `not_sent`: The request never went out. Check the parameters and connection before retrying.
- `rejected`: QQ refused the request. Check the business code and follow `retry_after` if you hit a rate limit.
- `partial`: Some operations succeeded. Inspect `details` rather than retrying the entire batch.
- `result_unknown`: The write may have succeeded. The SDK won’t retry it automatically. Check the outcome with QQ before sending another request.

Use `operation_id` to match a write error to an operation in your application. Reusing the ID won’t prevent duplicate writes. If you need idempotency, keep a record of the operation ID, target, payload digest and outcome.

For multiple replies to the same message, keep `msg_id` the same and use a different `msg_seq` for each reply.
