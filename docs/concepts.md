# Concepts

## Intents

WebSocket subscriptions select whole families. `Intents.default()` enables public guild messages, group and C2C events, and interactions. `READY` and `RESUMED` need no bit. `Intents.all()` does not grant API permissions.

Group and C2C events share one bit. Set lowercase family flags or select events by name before creating the client. The client copies the mask at construction. Configure Webhook subscriptions in the QQ Bot developer console.

~~~python
from qq_v2_sdk import Intents

messages = Intents.from_events("C2C_MESSAGE_CREATE")
extra = Intents.none()
extra.interaction = True
selected = messages | extra
without_messages = selected & ~messages
print(int(selected))
~~~

## Dispatch and shards

Each async `on_<event_lower>` receives one `RawEnvelope`. A decorator replaces the matching subclass handler on that instance. Keep callbacks short: the SDK waits for them before advancing the sequence or acknowledging the Webhook. Store events before returning if you need durable delivery.

Automatic mode follows QQ’s recommended shard count, up to 32 by default. If the count exceeds the limit, `shard_capacity` is raised before any connections open. In manual mode, pass `shard=(index, count)` with a zero-based index. Shards track separate sequences and share one Identify budget.

~~~python
import os
from qq_v2_sdk import Client, RawEnvelope


class Bot(Client):
    async def on_ready(self, event: RawEnvelope) -> None:
        print(event.shard)


async def serve():
    async with Bot(os.environ["QQ_APP_ID"], os.environ["QQ_APP_SECRET"],
                   shard_mode="manual", shard=(0, 1)) as bot:
        await bot.start()
~~~

Use `run()` for a synchronous entry point or `await start()` in an existing event loop. Entering the context opens HTTP only. Closing the client also stops its Webhook. Create a new client after shutdown.

## Errors and idempotency

`V2Error.code` identifies the SDK error. Inspect `http_status`, `business_code`, `trace_id` and `phase` separately. An explicit HTTP 401 permits one token refresh. A write with an unknown outcome is not automatically replayed.

- `not_sent`: The request was not sent. Check parameters and connectivity before retrying.
- `rejected`: QQ rejected the request. Check the business code and respect `retry_after` for rate limits.
- `partial`: Only some changes succeeded. Inspect `details` instead of replaying the batch.
- `result_unknown`: Delivery is uncertain. Check the result with QQ before considering another write.

`operation_id` correlates write errors; it does not persist requests or deduplicate them. Track the target, payload and outcome in your application. For distinct replies to one message, keep the same `msg_id` and choose different `msg_seq` values.
