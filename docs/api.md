# API reference

::: qq_v2_sdk
    options:
      members: false

## Client

`Client` manages one bot's HTTP connection pool, WebSocket shards, and optional Webhook transport. Handlers registered with `@client.event` or as subclass `on_*` methods receive `RawEnvelope` by default, or typed event models when `event_mode="typed"` is set. See [Concepts](concepts.md) for lifecycle hooks, shard isolation, and listener behavior.

::: qq_v2_sdk.Client

## Event parsing

`parse_event(envelope, client.api)` decodes an `op=0` dispatch into a typed event model. The sender's `author.id` is normalized from `author.member_openid` in groups, `author.user_openid` in C2C chats, and `author.id` in guild channels and direct messages. Every nested mapping and sequence under `event.raw` is read-only; call `event.to_dict()` or read `event.envelope.payload` when you need a detached mutable copy. `GROUP_BOT_RECV_SCOPE_CHANGE` becomes a reply-capable `GroupNotification` with `group_openid` and the outer `event_id`. Messages with `message_type=104` expose the read-only `message.nudge` mapping while retaining unknown fields in `event.raw`.

Unknown event types and known events with missing or invalid fields return `GenericEvent` with `schema_missing` and `schema_invalid` diagnostics. Calling `parse_event()` directly still raises `ValidationError` when a payload contains non-finite numbers or exceeds structural limits. Inside typed client dispatch, an `on_unknown_event` handler receives a `GenericEvent` with `payload_omitted=True` exposing only the valid envelope header fields through `raw`, `to_dict()`, and `envelope.payload`, while ordinary field errors keep their original payload.

```python
from qq_v2_sdk import GroupMessage, parse_event

event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    print(event.group_openid, event.author.id, event.content)
```

## Replying

Call `await message.reply(text)` to reply in the originating conversation, or `await message.reply_private(user_openid, text)` on a `GroupMessage` to message the sender privately (the sender must be a friend of the bot). Guild channels reply via `channel_id` and guild direct messages via `guild_id`; neither uses `msg_seq`.
For C2C text or Markdown replies, pass `suggest_prompt=[{"text": "..."}]` to `C2CMessage.reply()`; group replies do not accept this parameter.

Group and C2C replies share one sequence counter per bot, environment, and source `msg_id` across the same `QQAPI` instance and its `with_options()` views. Sequences start at 1, explicit numbers must strictly increase (otherwise `sequence_conflict` is raised), and failed sends do not release their reserved numbers. QQ enforces passive reply quotas separately.

Custom `ReplySequenceStore` implementations must return an integer in `1..2,147,483,647`. By default, `ReplySequencer` tracks up to 32,768 sources for one hour from the first reservation; when full, only new sources fail before sending with `reply_capacity` and `phase="not_sent"`. Pass `reply_sequencer=ReplySequencer(capacity=...)` or a custom `ReplySequenceStore` to `Client` or `QQAPI`. Low-level `post_*_message()` calls manage `msg_seq` manually.

Use `SentMessage.id` to identify the reply, `SentMessage.ref_idx` to quote it, and `await sent.recall()` to recall it. QQ allows two minutes to recall group and C2C messages.

```python
event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    sent = await event.reply("Hello!")
```

## C2C streams

Call `await message.reply_stream(content)` to send the opening C2C stream fragment at index 0. The returned `StreamReply` reuses the assigned stream ID and `msg_seq` for subsequent fragments. The default `input_mode="append"` appends text, whereas `input_mode="replace"` expects the full text including the prefix QQ has already delivered. In replace mode, every later fragment must keep the most recently accepted body as its prefix; an invalid prefix raises `ValidationError` locally without sending a request. Set `content_type="markdown"` for Markdown fragments. The low-level C2C stream request also accepts `input_state=11` while suggestions are being generated.

Await each `stream.send(content)` before sending the next fragment; overlapping calls fail with `stream_busy`. Only a successful receipt increments `stream.index`. If a send is cancelled before dispatch or explicitly rejected, you can retry the same fragment manually. Sending the final fragment (`final=True`) or encountering an uncertain outcome closes the stream (`stream_closed`). To finish with automatic suggestions, pass `suggest_prompt=[{"text": "..."}]`; the SDK sends `input_state=20` and closes the stream without repeating the completed body. QQ accepts one to three nonempty suggestions of up to 20 characters each.

```python
stream = await message.reply_stream("Hello")
await stream.send(", world")
await stream.send("!", final=True)
```

## Sending media

Use `api.send_group_media()` or `api.send_c2c_media()` to upload a resource and send it as a separate `msg_type=7` message. QQ downloads URL sources directly; the SDK uploads byte buffers up to 5 MiB directly and splits larger buffers and local files into presigned parts.

```python
from qq_v2_sdk import MediaInput

image = MediaInput.from_url("https://example.org/a.png")
sent = await api.send_group_media(group_openid, image)
reply = await message.reply(file=MediaInput.from_bytes(data, name="photo.png"))
```

When replying to a group or C2C message, notification, or interaction, pass either text or `file`, not both (`reply_private()` also supports `file`). Only `msg_id` replies reserve a sequence number, and they do so after the upload succeeds. Do not combine `msg_id` and `event_id`; omit both for proactive sends.

Both media send methods return `SentMessage`, which can be imported from `qq_v2_sdk`, `qq_v2_sdk.models`, `qq_v2_sdk.models.sent`, or `qq_v2_sdk.responses`. `SentMessage.upload` stores the `MediaUpload` receipt and `SentMessage.raw` stores the message response. If the message write fails after upload succeeds, inspect `V2Error.upload` and `phase`, and do not replay an uncertain write. Low-level `post_*` methods continue returning plain dictionaries typed as `MessageResponse` and `FileResponse` in `qq_v2_sdk.responses`.

If an uploaded media reference expires while waiting for a reply sequence, an HTTP slot, or an Access Token, the call fails with `code="media_expired"` (`phase="not_sent"` before the first attempt, or `phase="rejected"` if QQ has already rejected the first attempt with business code `40011027`). The SDK attaches the receipt to the error and does not reupload or reuse a reserved sequence number.

### Reusing uploaded media

Set `TransportConfig(media_cache_capacity=128)` to cache up to 128 upload receipts per `HTTPTransport` instance (disabled by default when set to 0). Receipts are shared across `QQAPI` views only when the bot, environment, scene, destination, media kind, filename, and content all match. URLs are matched verbatim, so change the URL when remote content changes. Concurrent requests for the same path and file version share in-progress checksum work, though checksums are not cached after completion.

Receipt `ttl` (in seconds) is measured from upload completion rather than when waiting callers resume. A `ttl` of `0` imposes no time limit, though LRU eviction still applies at capacity. Only concurrent uploads are coalesced; each message is sent independently. Cancelling one waiter leaves other waiters running, while cancelling the last waiter stops the upload. Failed uploads release their slots immediately and are never cached. Closing the transport clears the cache.

If transport shutdown stops a shared upload, waiting callers receive `V2Error` with `code="stale_generation"`, `status=409`, their own `operation_id`, and the upload `phase`. A caller that cancels its own wait still receives `CancelledError`.

## Presigned uploads

Construct local inputs with `MediaInput.from_path()` for files or `MediaInput.from_bytes()` for byte buffers. When calling `begin_upload()`, a `Path` defaults `name` to its basename and a byte buffer defaults to `"upload"`, unless `name` is passed explicitly; a `MediaInput` always uses its own name. Keep local files unchanged for the entire upload. Worker threads read and hash files in chunks of up to 256 KiB, and file sizes must be between 1 and 200,000,000 bytes.

`MediaInput.from_bytes()` and `begin_upload()` accept `bytes`, `bytearray`, and `memoryview`, reusing immutable `bytes` and snapshotting mutable buffers. A manually constructed `NativeUploadHandle` takes its buffer snapshot at construction. Media send and upload APIs reject stream objects without reading or closing them.

Each transport admits up to `max_pending` local file preparations, including queued callers; additional calls fail with `media_busy` before touching the filesystem. Cancelling a preparation stops subsequent blocks, while an active file operation retains its concurrency slot until the thread finishes. During `close()`, the transport waits up to one second for in-flight tasks and then closes its HTTP sessions; if tasks or file operations remain unfinished afterwards, `close()` raises `http_cleanup_incomplete`.

Use either `upload_all()` for bounded concurrent uploads or manual `put_part()` and `finish_part()` calls, then call `complete()` once every part is confirmed. A failed or cancelled `upload_all()` closes the handle without merging.

```python
from qq_v2_sdk import MediaInput

file = MediaInput.from_path("report.pdf", kind="file")
async with await api.begin_upload("group", group_openid, file) as upload:
    await upload.upload_all()
    receipt = await upload.complete()
```

## Message builders

Pass a builder directly to the corresponding message parameter or call `.to_dict()` to obtain a plain dictionary. Invalid builder options raise `ValidationError("invalid_message", ...)`.

- `Markdown(content=None, *, template_id=None, custom_template_id=None, params=None, force_verify_image_resource=None)`: Requires `msg_type=2` in group and C2C messages. Prefer native Markdown there because QQ has deprecated templates for those scenes. Do not combine `content` with `template_id`, `custom_template_id`, or `params`. In template mode, specify exactly one of `template_id` and `custom_template_id`; only templates accept `params`, which maps each key to a non-empty sequence of strings.
- `TuwenCard(title, description, url, pic_url)`: Builds a `msg_type=8` image-text card validated by `official_tuwen_card()`.
- `Embed(title, *, prompt=None, thumbnail=None, fields=None)` and `Ark(template_id, kv)`: Valid in guild channels and guild direct messages. `fields` accepts a sequence of strings; `kv` maps keys to strings or sequences of string mappings. Wherever a sequence is required, pass a collection such as a list or tuple rather than a bare string or byte buffer.
- `Button(label, data, *, type, id=None, style=0, visited_label=None, enter=None, reply=None, permission=None, unsupport_tips=None, group_id=None, anchor=None, modal=None)`: Types `0`, `1`, and `2` represent link, callback, and command buttons. `enter=True` is allowed only in C2C chats. Set `unsupport_tips` to a non-empty string for clients that do not support the action, or omit it to exclude the field.
- `KeyboardBuilder(*, id=None).row(*buttons)`: Chains up to 5 rows of up to 5 buttons each. Default permission type is `2`, and custom permission dictionaries are accepted. Role-based permissions (`type=3`) apply only to guild channels.

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

await api.post_group_message(
    group_openid,
    msg_type=2,
    markdown=Markdown("..."),
    keyboard=KeyboardBuilder().row(Button("Next", "/next", type=2)),
)
```

### Confirmation, callback groups and image selection

Pass a `KeyboardBuilder` directly to a send method to validate the keyboard for the target chat. Calling `.to_dict()` checks the builder’s own fields only. Raw dictionaries pass through unchanged, so callers must check chat restrictions themselves.

#### Confirmation

Supply 1 to 40 characters in `modal.content`, including at least one letter, number, punctuation mark or symbol. Keep URLs out of the prompt. The SDK checks for `://`, `www.`, and `mailto:`, `tel:` or `sms:` links. Both `confirm_text` and `cancel_text` allow up to four characters. Omit them or pass empty strings for the default labels.

```python
from qq_v2_sdk import Button, KeyboardBuilder

confirm = KeyboardBuilder().row(
    Button(
        "Delete",
        "delete",
        type=1,
        id="delete",
        modal={"content": "Delete this record?"},
    )
)
```

#### Mutually exclusive callbacks

Assign the same `group_id` to callback buttons (`type=1`). QQ clients may leave the other buttons active after a click. Enforce a single choice per message and group in your callback handler. By default, `Button` sends the original label as `visited_label` to keep the button readable after a click. Set `visited_label` to override it. The SDK accepts 1 to 512 characters and requires visible text without control characters. Prompts and group IDs made up entirely of whitespace or formatting characters are rejected. Joiners in emoji sequences are preserved.

```python
from qq_v2_sdk import Button, KeyboardBuilder

choices = KeyboardBuilder().row(
    Button("Accept", "accept", type=1, id="accept", group_id="invite"),
    Button("Decline", "decline", type=1, id="decline", group_id="invite"),
)
```

#### C2C image selection

Use `anchor=1` on a C2C command button (`type=2`) to open the image picker in supported mobile QQ clients. The SDK does not read or upload images. The [QQ button reference](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/trans/msg-btn.html) says the client ignores `enter` when `anchor` is set. The SDK rejects `anchor=1` with `enter=True` to make this conflict explicit.

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

picker = KeyboardBuilder().row(Button("Photo", "/photo", type=2, id="photo", anchor=1))
await api.post_c2c_message(
    openid, msg_type=2, markdown=Markdown("Choose a photo"), keyboard=picker
)
```

## Webhook server

```python
host, port = await client.start_webhook()
```

`start_webhook()` binds the built-in server and returns `(host, port)`, using `port=0` to pick an ephemeral port. Pass a server-side `ssl_context` for direct TLS, or terminate HTTPS at a reverse proxy. A client cannot run the built-in Webhook server and the WebSocket gateway (`start()`) at the same time. `run_webhook()` accepts the same arguments, blocks until shutdown, and must be called outside a running event loop. Call `await client.close()` to stop the server. To embed Webhook handling inside an existing web framework, use `create_webhook()` instead; closing the client will not stop your server.

## Interaction acknowledgement

Group and C2C interactions, along with `GROUP_ADD_ROBOT`, `GROUP_BOT_RECV_SCOPE_CHANGE`, `FRIEND_ADD`, and `C2C_MSG_RECEIVE`, support passive `reply()`. `GROUP_MSG_RECEIVE` and `GROUP_MSG_REJECT` are retained only for compatibility with historical payloads. These replies use the outer envelope `id` as `event_id` and do not allocate a `msg_seq`. If an interaction lacks an outer `id`, `Interaction.reply()` raises `invalid_source`, while `ack()` continues to work using `d.id`.

Webhook HTTP `op=12` responses confirm delivery only. For interaction types 11 and 12, call `await event.ack(code)` separately with a result code from `0` to `5` (using `d.id`). Acknowledge command callbacks within three seconds, before running slow work.

```python
from qq_v2_sdk import Client, Interaction

client = Client(app_id, app_secret, event_mode="typed")


@client.event
async def on_interaction_create(event: Interaction) -> None:
    if event.requires_ack:
        await event.ack()
```

Each `QQAPI` instance and its `with_options()` views remember interaction outcomes for 300 seconds. Repeating an acknowledgement with the same successful code returns without sending a duplicate request; a different code raises `interaction_conflict`, an overlapping call raises `interaction_in_progress`, and a prior uncertain outcome blocks further calls with `interaction_ack_unknown`. After cancellation, retry manually only when the request was never sent or was explicitly rejected.


## Official v2 compatibility

The five channel schedule methods remain import-compatible but raise `V2Error(code="unsupported", status=501)` locally because QQ has retired those endpoints. `GROUP_MSG_RECEIVE` and `GROUP_MSG_REJECT` remain recognized for historical payloads and are marked as replaced by `GROUP_BOT_RECV_SCOPE_CHANGE`; all three events use `GROUP_AND_C2C_EVENT`.

For OpenAPI requests, `HTTPTransport` checks the business code before the HTTP status when deciding whether to retry. HTTP 429 alone, rate-limit codes, passive reply errors and legacy one-time retry codes do not trigger retries.

- Only business code `40011027` triggers an Access Token refresh and one retry of the original request, including writes. The SDK never replays a write with an unknown outcome.
- For `GET` and `HEAD`, `HTTPTransport` retries business codes `50000000`–`59999999` even on HTTP 429. It also retries connection failures and HTTP 500, 502, 503 or 504 responses without a business code. These retries are subject to backoff and the attempt limit.

Built-in Access Token requests follow a separate rule: the SDK can retry on HTTP 429 without a business code or on business code `100001`, subject to backoff and the attempt limit.

## Intents

Use `Intents.from_raw(mask)` to build a subscription from an explicit integer in `0..2**32-1`. Bitwise `|` and `&` operate on the full 32-bit mask, including unknown bits, whereas `~` complements only known event families so inverting twice does not restore unknown bits. Use subtraction (`-`) to remove specific bits while keeping unknown bits. All other constructors continue rejecting unknown bits.

::: qq_v2_sdk.Intents

## Errors

`V2Error` and its subclasses are exported from `qq_v2_sdk`: `APIError`, `AuthError`, `ForbiddenError`, `NotFoundError`, `BadRequestError`, `RateLimitError`, `PassiveReplyError`, `WakeupError`, `ServerError`, `NetworkError`, and `ValidationError`. Existing handlers catching `V2Error` continue to catch every subclass, and Access Token error subclasses preserve legacy `code` and `status` values. See [Concepts](concepts.md) for the full category table.
QQ business codes `40034122` and `40034123` raise `WakeupError` with stable codes `wakeup_quota_exhausted` and `wakeup_unsupported`; the original response body is not included in the error message.

The read-only `retry_after_seconds` property converts `Retry-After` delays or HTTP dates into nonnegative seconds (or `None` when absent or unparseable), while `retry_after` preserves the raw header string.

## QQAPI

Call QQ endpoints through `client.api`, or pass your own `HTTPTransport` to `QQAPI`. Await single-request methods and iterate paginated helpers with `async for`.

### Building message requests

Use these synchronous functions when your application schedules writes itself. They apply the same message checks as the corresponding `QQAPI` methods and return a `RequestSpec` without creating a client, fetching a token or sending a request.

```python
from qq_v2_sdk import build_group_message_request

spec = build_group_message_request("group/42", content="OK", msg_id="m1", msg_seq=2)
assert spec.method == "POST"
assert spec.path == "/v2/groups/group%2F42/messages"
assert spec.json_body == {"msg_type": 0, "content": "OK", "msg_id": "m1", "msg_seq": 2}
```

| Function exported by `qq_v2_sdk` | Corresponding `QQAPI` method |
| --- | --- |
| `build_group_message_request` | `post_group_message` |
| `build_c2c_message_request` | `post_c2c_message` |
| `build_c2c_stream_message_request` | `post_c2c_stream_message` |
| `build_channel_message_request` | `post_message`, `post_keyboard_message` |
| `build_dm_message_request` | `post_dms` |

Pass the message arguments you would use for the corresponding method. The keyword-only `environment` defaults to `"production"`. URL validation still happens when the transport resolves `spec.url`. Supply a distinct `msg_seq` for each passive reply. Building a request reserves no sequence number. Pass `operation_id` only when sending through `QQAPI`.

Use a target ID other than `.` or `..` because HTTP clients can remove those path segments. For group and C2C messages with `msg_type=2`, pass `markdown` even when the message includes a keyboard.

Builders snapshot structured message fields and `extra_body` as JSON. These values and structured fields in channel image forms must be JSON-serializable and contain only finite numbers. Encoding failures raise `ValidationError` with code `invalid_request` and phase `not_sent`. When sending through `QQAPI`, the error carries the call’s `operation_id` or the default ID from the API view.

For channel images, `file_image` produces `spec.multipart` instead of `spec.json_body`. Keep any `FilePart` source open until the send finishes. Guild direct messages accept an image URL only. If you dispatch a spec directly through a transport, your application must check the message receipt and handle uncertain outcomes without blindly retrying.

### Raw API access and extensions

For QQ OpenAPI endpoints without a typed method, call `QQAPI.request(method, path, *, params=None, json_body=None, multipart=None, operation_id=None)` with an uppercase HTTP method and a relative path starting with `/`. It shares the same authentication, concurrency limits, timeouts, and write-safety semantics as typed methods and returns an `HTTPResult` with `data`, `status`, and `trace_id`.

The transport snapshots query parameters, ordinary JSON bodies, and form fields before waiting for a request slot or Access Token, and reuses that snapshot when retrying the request after a token refresh triggered by business code `40011027`. Keep every `FilePart` source readable until the request completes. Its `blob` must expose the byte count `size`, a `closed` flag, and a `chunks()` method returning an async iterator of bytes.

```python
from urllib.parse import quote

result = await client.api.request(
    "GET",
    f"/v2/groups/{quote(group_openid, safe='')}/announces",
    params={"limit": 10},
)
print(result.data, result.status, result.trace_id)
```

Selected typed methods accept newly opened QQ fields via keyword extensions: `post_group_message`, `post_c2c_message`, `post_c2c_stream_message`, `post_message`, `post_dms`, and `post_keyboard_message` accept `extra_body`, while `get_group_announces` accepts `extra_query`. Pass only fields documented for that endpoint. Any key colliding with a standard parameter (even one left at its default), or attempting to override authentication, identity, reply source, or validated fields, raises `V2Error` with `code="invalid_request"` before sending.

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true

In `HTTP_TARGETS`, each `Endpoint.source` stores the official QQ documentation or `botpy` reference URL, `Endpoint.since` records the SDK version that introduced the target, and `Endpoint.deprecated` marks deprecated endpoints. These metadata fields are independent of bot permissions and live verification results.

## Transports

- `HTTPTransport` manages Access Token refreshes and outbound HTTP connection pooling. `request()` returns an `HTTPResult` containing the decoded payload, HTTP status, and trace ID. When you create `HTTPTransport` directly, call `await http.close()` on shutdown.
- `GatewayGroup` manages a set of WebSocket shards. `IdentifyBudget` enforces QQ's `IDENTIFY` rate limit across shards, and `ShardIngress` tracks the last accepted dispatch sequence per shard.
- `Webhook.handle(request)` verifies Ed25519 signatures against the raw request body, dispatches the event, and returns `(body, status)`. Pass the original `aiohttp.web.BaseRequest` (including `web.Request`) or a `StreamingRequest` without reading or modifying the body first.

### Runtime diagnostics

`client.diagnostics()` returns a frozen, synchronous snapshot containing the client lifecycle, `HTTPTransport` counters and state, and the `GatewayGroup` state with one snapshot per shard. `HTTPTransport.diagnostics()`, `Gateway.diagnostics()`, and `GatewayGroup.diagnostics()` are also synchronous and never make network calls. Snapshots expose only bounded counters, state flags, shard assignments, session-ID presence, heartbeat ACK age, and sanitized error metadata; they omit secrets, tokens, OpenIDs, messages, request bodies, and upload content.

### Transport configuration

`Client`, `HTTPTransport`, and `Webhook` accept an immutable `TransportConfig` via `transport_config` and validate all fields on construction. A `Client` passes its configuration to both the `HTTPTransport` and `Webhook` instances it creates. Outbound HTTP pools and inbound Webhook concurrency are bounded independently.

`proxy` defaults to `None` and accepts an HTTP or HTTPS proxy URL for SDK-created Access Token, OpenAPI, WebSocket, and presigned upload connections. Presigned uploads use a dedicated connection pool without QQ credentials, cookies, or redirects, reusing the shared TLS context and `connector_limit`. WebSocket connections use the `ssl_context` passed to `GatewayGroup` (shared automatically when using `Client`). Inbound Webhooks ignore `proxy`.

`max_concurrency` limits concurrent `HTTPTransport.request()` calls, while `max_pending` caps queued and active `HTTPTransport.request()` calls and also bounds local file preparations and distinct in-flight cached uploads separately. Presigned PUT uploads use their own pool bounded by `upload_concurrency` and `connector_limit`; `close()` cancels and waits for active uploads. A custom `session_factory` or externally supplied `ws_session` configures its own proxy and TLS, though `HTTPTransport` still closes sessions created by `session_factory`.

| Field | Default | Meaning |
| --- | --- | --- |
| `max_concurrency` | 6 | Concurrent `HTTPTransport.request()` calls in progress. |
| `connector_limit` | 8 | Default outbound HTTP connection pool size; must exceed `max_concurrency`. |
| `max_pending` | 32 | Queued and in-progress `HTTPTransport.request()` calls (at least `max_concurrency`); also used separately to bound pending local file preparations and distinct in-flight cached uploads. |
| `gateway_queue_size` | 64 | Positive integer; queued Dispatch events per WebSocket shard, excluding the event currently being received. |
| `webhook_max_concurrency` | 16 | Separate caps for active inbound Webhook HTTP requests and shared in-flight handler tasks. |
| `upload_concurrency` | 3 | Separate per-instance limits for file metadata checks, checksums, part reads, and presigned PUTs. Each `upload_all()` further caps concurrency to the smaller of this value and the server's `upload_config.concurrency` (default 1). |
| `media_cache_capacity` | 0 | Maximum cached upload receipts per transport. Zero disables receipt caching and upload sharing. |
| `body_timeout` | 5.0 | Seconds allowed to read an inbound Webhook request body. |
| `handler_timeout` | 5.0 | Seconds allowed for a shared Webhook receive task; retries do not extend this limit. |
| `proxy` | `None` | HTTP or HTTPS proxy URL for SDK-created outbound connections. |

The per-request HTTP `timeout` argument on `HTTPTransport` is unchanged. All duration fields must be positive finite numbers.

```python
from qq_v2_sdk import Client, TransportConfig

transport = TransportConfig(
    max_concurrency=4, connector_limit=8, proxy="http://127.0.0.1:8080"
)
client = Client(app_id, app_secret, transport_config=transport)
```

::: qq_v2_sdk.transport
    options:
      members: [TransportConfig, HTTPTransport, HTTPResult, GatewayGroup, IdentifyBudget, ShardIngress, Gateway, GatewayClosed, Webhook]
