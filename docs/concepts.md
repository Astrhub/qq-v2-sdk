# Concepts

## Intents

WebSocket subscriptions apply to entire event families rather than individual event names. Because group and C2C events share one subscription bit, selecting `C2C_MESSAGE_CREATE` also subscribes the bot to group events. `Intents.default()` enables public guild messages, group and C2C events, and interactions. Connection events (`READY` and `RESUMED`) are delivered without a subscription.

Select event families by setting boolean flags such as `intents.interaction`, or pass event names to `Intents.from_events()`. Finish configuring flags before creating `Client`, which copies the mask on initialization. `Intents.all()` selects every known family without granting platform permissions.

To subscribe to bits that the SDK does not yet name, pass an integer in `0..2**32-1` to `Intents.from_raw(mask)`; your bot still requires QQ platform permission for those events. Bitwise `|` and `&` combine the full 32-bit mask, including unknown bits. Bitwise `~` complements only known event families, so inverting twice drops unknown bits; use subtraction (`-`) to clear specific bits while preserving any unknown bits.

For Webhooks, configure event subscriptions in the QQ Bot developer console instead.

```python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected - messages
print(int(selected))
```

## Dispatch and shards

Named handlers such as `on_ready` receive a `RawEnvelope` by default, or typed event models when `event_mode="typed"` is set on `Client`. In either mode, `@client.event` overrides a subclass method of the same name on that instance.

In typed mode, `on_unknown_event` receives a `GenericEvent` for unrecognized event types and payloads with missing or invalid fields. When only `on_unknown_event` is registered, the SDK validates known events without constructing typed models for valid ones. When only a dedicated handler is registered, a field validation failure raises `invalid_typed_event` and leaves the dispatch unacknowledged.

If a payload contains a non-finite number, exceeds 32 nesting levels, or exceeds 4,096 nodes, `on_unknown_event` receives a `GenericEvent` with `payload_omitted=True` containing only the valid `op`, `t`, `id`, and `s` header fields and transport metadata. Check `event.payload_omitted` before reading `event.data`. Without `on_unknown_event`, structural limit violations raise `ValidationError` and remain unacknowledged.

```python
from qq_v2_sdk import Client, GenericEvent, GroupMessage


def register(client: Client) -> None:
    @client.event
    async def on_group_at_message_create(event: GroupMessage) -> None:
        print(event.group_openid, event.content)

    @client.event
    async def on_unknown_event(event: GenericEvent) -> None:
        print(event.name, event.schema_missing, event.schema_invalid)
```

To inspect every `op=0` dispatch—including `READY`, `RESUMED`, and future unknown events—before event-specific handlers run, register an async `on_raw_event(envelope)` with `@client.event` or on a `Client` subclass. It receives a detached deep copy of the payload, so in-place edits do not affect later handlers, session state, or acknowledgements. If the hook raises an exception, is cancelled, or closes the client, the dispatch is not acknowledged.

The SDK advances a WebSocket shard's sequence cursor or acknowledges a Webhook callback only after the primary handler returns normally. On the same `Webhook` instance, concurrent retries with an identical signature share one handler execution. For durable delivery, persist the event before returning from the handler and run slow work in the background.

On WebSocket connections, each shard reads control frames and heartbeats independently while a single worker processes dispatches in arrival order. Heartbeats and `RESUME` report the last sequence number accepted by the handler. If a shard's dispatch queue fills, the SDK reports `gateway_queue_full`, disconnects that shard, and drops unacknowledged local events; because QQ may redeliver them on `RESUME`, handlers should be idempotent. If QQ invalidates a session, the next connection uses `IDENTIFY` even if an earlier `READY` callback finishes later. When a fatal gateway close and a handler failure happen together, the fatal close code takes precedence.

With a single WebSocket shard, a callback exception propagates to the caller. Across multiple shards, an ordinary exception from a raw or named callback stops only that shard: `GatewayGroup.status()` marks it `handler_failed` and `reload_required` without replaying the event, while healthy shards keep running. If every shard fails, the group fails. Task cancellation and gateway authentication errors are never isolated.

In `auto` mode, the client uses the shard count QQ recommends, raising `shard_capacity` before opening any WebSocket connection if that count exceeds `max_auto_shards` (32 by default). To run one shard manually, set `shard_mode="manual"` and `shard=(index, count)` with a zero-based index. Each shard tracks its own sequence cursor, while all shards in the group share QQ's `IDENTIFY` rate limit.

```python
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
```

Call `client.run()` in synchronous code or `await client.start()` inside a running event loop. Override `setup_hook()` to run one-time async initialization after the HTTP pool opens and before the gateway or built-in Webhook server starts. Entering `async with` runs `setup_hook()` without starting either server; for an embedded Webhook used outside `async with`, `setup_hook()` runs before the first verified dispatch. Setup failure or exiting the context closes the client—create a new `Client` instance to start again.

## Runtime diagnostics

Call `client.diagnostics()` at any time, including before setup, during shutdown, or when the gateway group has no shards. The synchronous snapshot contains frozen HTTP and gateway data and does not open a session or make a network request. It includes bounded activity counters, per-shard state, connection and session-ID presence flags, heartbeat ACK age when available, and only safe failure metadata such as codes, statuses, phases, trace IDs, and operation IDs. It never includes secrets, tokens, OpenIDs, messages, request bodies, or upload content.

## Event listeners

Register independent observers with `@client.listen("READY")` or `client.add_listener("READY", handler, capacity=64, timeout=5)`. `add_listener()` returns a `Subscription`; unsubscribe with `await subscription.close()` or `client.remove_listener("READY", handler)`. Each listener processes accepted events sequentially on its own queue without delaying primary acknowledgements. Raw listeners receive detached payload copies, while typed listeners share a read-only model. Pass `"*"` to observe all dispatches, including unknown or malformed events.

Call `await client.wait_for(name, check=predicate, timeout=seconds)` from a listener—or from a background task that a primary handler does not await—using a synchronous `check` predicate. The temporary subscription closes on match, timeout (`asyncio.TimeoutError`), cancellation, or client shutdown (`service_stopped`). Calling `wait_for()` directly inside a blocking primary handler or `setup_hook()` raises `RuntimeError`.

Up to 32 active subscriptions, including `wait_for()` calls, share a 16 MiB queue budget. Each subscription holds up to 64 queued events and defaults to a 5-second callback timeout (maximum 60 seconds). In [listeners.py](https://github.com/Astrhub/qq-v2-sdk/blob/main/examples/listeners.py), the listener sets `timeout=45` to cover a 30-second `wait_for()` window and the subsequent reply.

Register `async def on_error(name, error)` with `@client.event` to handle listener failures. Queue overflow or byte-budget exhaustion stops the affected subscription with `subscription_gap`. Regular failures and gap notifications each allow up to 32 concurrent `on_error` tasks; additional reports are logged instead. Use `client.has_listener(name, callback)` (with `"*"` for wildcard listeners) to check whether a subscription remains active. Re-registering restores future delivery only.

## Errors

`V2Error` exposes `code`, `http_status`, `business_code`, `trace_id`, `retry_after`, and `as_dict()`. The read-only `retry_after_seconds` property parses a `Retry-After` delay or HTTP date into nonnegative seconds, returning `None` when the header is absent or invalid. Subclasses group failures by category:

| Class | Raised for |
| --- | --- |
| `APIError` | QQ business errors not covered by a more specific subclass. |
| `AuthError`, `ForbiddenError`, `NotFoundError`, `BadRequestError` | HTTP 401, 403, 404, and other 4xx responses. |
| `RateLimitError` | HTTP 429, known rate-limit codes, and error 50002 on the C2C streaming endpoint. |
| `PassiveReplyError` | Passive reply rejections (304027, 304103, 40034005, 40034024–40034027), including quota exhaustion 40034128 (`code="passive_quota_exhausted"`, `status=429`). Takes precedence over `RateLimitError`. |
| `ServerError` | HTTP 5xx responses. |
| `NetworkError`, `ValidationError` | Transport failures and local input validation errors before sending. |
| `GatewayClosed` | WebSocket closures, with the close code stored in `business_code`. |

Passive reply errors are not ordinary rate limits: waiting and retrying the same passive reply will not restore an expired or exhausted reply window. Inspect `business_code` and `phase` instead of replaying writes blindly.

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

Access Token error 100001 raises `RateLimitError`. When the initial token request returns HTTP 200 with code 100001, `http_status` is 200 while legacy fields stay `code="qq_api_error"` and `status=502`; a failed refresh after a response carrying business code `40011027` keeps `code="token_refresh_failed"`. Codes 100007 and 100016 raise `AuthError`.

## Errors and idempotency

When a call raises `V2Error`, use `code` to identify the SDK error alongside `http_status`, `business_code`, and `trace_id` from QQ. A response carrying business code `40011027` triggers a single Access Token refresh and retry, even for writes; a plain HTTP 401 without that business code is not retried. For all other write failures, check `phase` before retrying:

- `not_sent`: The request never left the client. Fix invalid parameters or connectivity before retrying.
- `rejected`: QQ explicitly refused the request. Inspect `business_code` and honor `retry_after_seconds` on rate limits.
- `partial`: Part of a batch operation succeeded. Inspect `details` rather than repeating the entire batch.
- `result_unknown`: The write may already have succeeded on QQ. The SDK never replays uncertain writes automatically; verify the state before sending again.

Pass `operation_id` to correlate write exceptions with application operations. Supplying the same `operation_id` does not deduplicate requests on QQ; track the operation ID, destination, payload digest, and outcome in your own store if you require end-to-end idempotency.

When sending multiple passive replies to the same incoming message, keep `msg_id` unchanged and assign a distinct `msg_seq` to each reply.
