# API reference

::: qq_v2_sdk
    options:
      members: false

## Client

::: qq_v2_sdk.Client

## Raw API access

`QQAPI` covers the endpoints and fields the SDK ships typed methods for. For any other QQ OpenAPI endpoint, call `QQAPI.request(method, path, *, params=None, json_body=None, multipart=None, operation_id=None)`. `method` is an uppercase HTTP method such as `GET` or `POST`, and `path` must be a QQ OpenAPI relative path starting with `/`. The call uses the same authentication, concurrency limits, timeouts and write semantics as the typed methods, and returns an `HTTPResult` with `data`, `status` and `trace_id`.

The transport snapshots query parameters, ordinary JSON bodies and form fields before waiting for a request slot or token. It reuses them on a 401 retry. Keep each `FilePart` source readable until the request finishes.

```python
from urllib.parse import quote

result = await client.api.request(
    "GET",
    f"/v2/groups/{quote(group_openid, safe='')}/announces",
    params={"limit": 10},
)
print(result.data, result.status, result.trace_id)
```

Some typed methods accept additional QQ fields through keyword arguments: `post_group_message`, `post_c2c_message`, `post_c2c_stream_message`, `post_message`, `post_dms` and `post_keyboard_message` take `extra_body` for the request body, and `get_group_announces` takes `extra_query` for query parameters.

Pass only fields QQ has opened for that endpoint; call `request()` for endpoints and fields without typed support. An extension key that collides with any standard parameter of the method, including one left at its default, raises `V2Error` with code `invalid_request` before the request is sent. The same happens for a key that overrides authentication, identity, reply source or a validated field.

## Event parsing

`parse_event(envelope, client.api)` returns a model for an `op=0` dispatch. The sender’s `author.id` comes from `author.member_openid` in groups, `author.user_openid` in C2C chats and `author.id` in channels and direct messages. `event.raw` is read-only at every level. Use `event.to_dict()` or `event.envelope.payload` for a detached mutable copy. Unknown or malformed events yield `GenericEvent`; check `schema_missing` and `schema_invalid` for field diagnostics.

`parse_event(envelope, client.api)` still raises `ValidationError` when an event contains a non-finite number or exceeds the structure limits. A `payload_omitted=True` object passed to a callback exposes only the envelope header through `raw`, `to_dict()` and `envelope.payload`; events with ordinary field errors keep their original payload.

```python
from qq_v2_sdk import GroupMessage, parse_event

event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    print(event.group_openid, event.author.id, event.content)
```

## Replying

`await message.reply(text)` sends a reply to the original conversation. For a private reply to a group message, use `await message.reply_private(user_openid, text)` with the sender’s C2C OpenID. The sender must be a friend of the bot. Guild channels use `channel_id` and guild direct messages use `guild_id`; neither accepts `msg_seq`.

Group and C2C replies share one sequence per bot, environment and original `msg_id` across the same `QQAPI` and its `with_options()` views. Numbers start at 1. Explicit numbers must increase (`sequence_conflict`). A failed send does not release its number. QQ enforces reply quotas separately.

Custom stores must return an integer from 1 to 2,147,483,647.
By default, `ReplySequencer` tracks up to 32,768 sources for one hour from the first reservation. At capacity, only new sources fail with `reply_capacity` and `phase="not_sent"`. Pass `reply_sequencer=ReplySequencer(capacity=...)` or a shared `ReplySequenceStore` to `Client` or `QQAPI`. Low-level calls manage their own numbers.

Use `SentMessage.id` to identify the sent reply, `ref_idx` to quote it and `await sent.recall()` to recall it. QQ allows two minutes to recall group and C2C replies.

```python
event = parse_event(envelope, client.api)
if isinstance(event, GroupMessage):
    sent = await event.reply("Hello!")
```

## C2C streams

`await message.reply_stream(content)` sends the first C2C fragment at index 0. The returned `StreamReply` reuses its stream ID and `msg_seq` for every fragment. The default `append` mode adds text. With `input_mode="replace"`, send the full text and preserve the prefix QQ has already delivered. Use `content_type="markdown"` for Markdown.

Await each `stream.send(content)` before sending the next fragment. Concurrent sends fail with `stream_busy`. Only a successful receipt advances `stream.index`. If cancelled before sending or after an explicit rejection, you can retry the same fragment manually. A successful final fragment or an uncertain outcome closes the stream (`stream_closed`).

```python
stream = await message.reply_stream("Hello")
await stream.send(", world")
await stream.send("!", final=True)
```

## Sending media

Use `api.send_group_media()` or `api.send_c2c_media()` to upload and send a file. QQ fetches URLs. The SDK uploads up to 5 MiB of bytes directly and splits larger inputs and local files into parts.

```python
from qq_v2_sdk import MediaInput

image = MediaInput.from_url("https://example.org/a.png")
sent = await api.send_group_media(group_openid, image)
reply = await message.reply(file=MediaInput.from_bytes(data, name="photo.png"))
```

Pass either text or a file when replying to a group or C2C message, notification or interaction. `reply_private()` also supports files. Only `msg_id` replies reserve a sequence, after upload. Do not mix `msg_id` and `event_id`. Omit both for proactive messages.

Both send methods return `SentMessage`. You can still import it from `qq_v2_sdk`, `qq_v2_sdk.models` or `qq_v2_sdk.models.sent`.

`SentMessage.upload` retains the upload receipt and `raw` contains the message response. If the second step fails, inspect `V2Error.upload` and `phase`. Do not repeat an ambiguous write. Low-level calls still return dictionaries; see `MessageResponse` and `FileResponse` in `qq_v2_sdk.responses`.

If a media reference expires while the SDK waits for a reply sequence, an HTTP slot or a token, the send fails with `media_expired`. The phase is `not_sent` before the first attempt or `rejected` after a 401. The SDK keeps the receipt, does not reupload, and does not reuse a reserved sequence.

### Reusing uploaded media

Set `TransportConfig(media_cache_capacity=128)` to cache up to 128 upload receipts on one HTTP transport. The default is off. API views share uploads only for the same bot, environment, scene, destination, type, filename and content. URLs are matched exactly; use a different URL when the resource changes. The SDK shares in-progress checksums for the same path and file version, but does not cache them between calls.

The SDK counts `ttl` in seconds from the successful upload, not from when a waiting caller resumes. Zero means no time limit, but the least recently used entry can still be evicted. Only concurrent uploads are combined, never sends. Cancelling one caller leaves the others running; cancelling the last stops the upload. Failed uploads immediately release their slots and are not cached. Closing the transport clears the cache.

If the transport stops a shared upload, callers still waiting receive `V2Error` with code `stale_generation` and status 409. Check `phase` for the upload outcome. A caller that cancels its own wait still receives `CancelledError`.

## Presigned uploads

Use `MediaInput.from_path()` for local files. `begin_upload()` uses the basename for a `Path` and `upload` for byte buffers unless you pass `name` explicitly. A `MediaInput` supplies its own name. Keep the file unchanged throughout the upload. The SDK reads and hashes up to 256 KiB at a time in worker threads. Files must contain 1 to 200,000,000 bytes.

`MediaInput.from_bytes()` and `begin_upload()` accept `bytes`, `bytearray` and `memoryview`. They reuse immutable bytes and copy other buffers. A manually constructed `NativeUploadHandle` takes its snapshot at construction. Media sends reject streams without reading or closing them.

Each transport admits up to `max_pending` local preparations, including queued callers. Further requests fail with `media_busy` before any file access. Cancellation stops subsequent blocks. A file operation holds its slot until it finishes, even if its caller cancels. If work outlives the one-second shutdown deadline, `close()` reports `http_cleanup_incomplete`.

Choose either `upload_all()` or manual `put_part()` and `finish_part()` calls. Call `complete()` only after every part is confirmed. A failed or cancelled batch closes the handle without merging.

```python
from qq_v2_sdk import MediaInput

file = MediaInput.from_path("report.pdf", kind="file")
async with await api.begin_upload("group", group_openid, file) as upload:
    await upload.upload_all()
    receipt = await upload.complete()
```

## Message builders

Pass a builder directly in the corresponding field or call `.to_dict()` for a plain dictionary; dictionaries remain supported. Invalid fields raise `ValidationError('invalid_message', ...)`.

- `Markdown(content=None, *, template_id=None, custom_template_id=None, params=None, force_verify_image_resource=None)`: Set `msg_type=2` for group and C2C messages. Prefer native Markdown because QQ has deprecated templates for these chats. Do not combine `content` with `template_id`, `custom_template_id` or `params`. For a template, specify exactly one of `template_id` and `custom_template_id`. Only templates accept `params`, which maps each key to a nonempty sequence of strings.
- `TuwenCard(title, description, url, pic_url)`: Use for a type 8 image-text card.
- `Embed(title, *, prompt=None, thumbnail=None, fields=None)` and `Ark(template_id, kv)`: Use Embed and Ark in guild channels and guild direct messages.
  `fields` takes a sequence of strings; `kv` maps keys to strings or sequences of string mappings. Where a sequence is required, use a collection such as a list or tuple, not a bare string or byte buffer.
- `Button(label, data, *, type, id=None, style=0, visited_label=None, enter=None, reply=None, permission=None, unsupport_tips=None)`: Types 0, 1 and 2 are link, callback and command buttons. `enter=True` applies only to C2C chats. Set `unsupport_tips` to a non-empty message for clients that cannot perform the action. Omit it to leave the field out of the request.
- `KeyboardBuilder(*, id=None).row(*buttons)`: Chain up to 5 rows of 5 buttons. The default permission type is 2; custom permission dictionaries are accepted. Identity-group permissions apply only to guild subchannels.

```python
from qq_v2_sdk import Button, KeyboardBuilder, Markdown

await api.post_group_message(
    group_openid,
    msg_type=2,
    markdown=Markdown("..."),
    keyboard=KeyboardBuilder().row(Button("Next", "/next", type=2)),
)
```

## Webhook server

```python
host, port = await client.start_webhook()
```

`start_webhook()` returns the bound `(host, port)`, and `port=0` picks a free port. Pass a server-side TLS context separately with `ssl_context`. The webhook server and the gateway `start()` cannot run on the same client at the same time. `run_webhook()` blocks with the same arguments and must be called outside a running event loop. `await client.close()` stops the built-in server. To embed the webhook in an external application, use `create_webhook()` instead, which leaves the caller's server running.

## Interaction acknowledgement

Use `reply()` on `GROUP_ADD_ROBOT`, `GROUP_MSG_RECEIVE`, `FRIEND_ADD`, `C2C_MSG_RECEIVE` and group or C2C interactions. Replies use the outer `id` as `event_id` and do not reserve a message sequence. Without the outer ID, `Interaction.reply()` raises `invalid_source`, but `ack()` still uses `d.id`.

Webhook `op=12` confirms delivery. For interaction types 11 and 12, call `ack()` separately with a result code from 0 to 5. It uses `d.id`. Acknowledge command callbacks within three seconds, before doing slow work.

```python
from qq_v2_sdk import Client, Interaction

client = Client(app_id, app_secret, event_mode="typed")


@client.event
async def on_interaction_create(event: Interaction) -> None:
    if event.requires_ack:
        await event.ack()
```

The same `QQAPI` and its `with_options()` views remember outcomes for 300 seconds. A duplicate with the same successful code returns without sending. A different code raises `interaction_conflict`; an overlapping call raises `interaction_in_progress`. An uncertain outcome blocks further calls with `interaction_ack_unknown`. After cancellation, retry manually only if the request was never sent or was explicitly rejected.

## Intents

`Intents.from_raw(mask)` builds an `Intents` from an explicit integer in `0..2**32-1`; `|` and `&` combine the whole 32-bit mask, including unknown bits, while `~` returns only the complement within the SDK-known event families, so flipping twice does not restore unknown bits. To remove specified subscription bits and keep the remaining unknown bits, use subtraction. Other constructors keep rejecting unknown bits.

::: qq_v2_sdk.Intents

## Errors

`V2Error` and its subclasses are importable from `qq_v2_sdk`: `APIError`, `AuthError`, `ForbiddenError`, `NotFoundError`, `BadRequestError`, `RateLimitError`, `PassiveReplyError`, `ServerError`, `NetworkError` and `ValidationError`. Code that already catches `V2Error` also catches these subclasses. Token error subclasses do not rewrite the legacy `code` and `status`. See [Concepts](concepts.md) for the category table. `retry_after_seconds` is a read-only property returning the `Retry-After` delay or HTTP date as seconds, or `None` when the header is missing or unparseable, while `retry_after` keeps the raw header value.

## QQAPI

::: qq_v2_sdk.QQAPI
    options:
      inherited_members: true

In `HTTP_TARGETS`, each `Endpoint.source` holds the QQ documentation or official botpy URL, `Endpoint.since` is the SDK version that introduced the endpoint, and `Endpoint.deprecated` marks endpoints QQ has deprecated; these fields are independent of the permission and measured support state.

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
| `gateway_queue_size` | 64 | Positive integer; Dispatch events per WebSocket shard that can wait to be processed, excluding the event currently being received. |
| `webhook_max_concurrency` | 16 | In-flight tasks and HTTP callback requests handled by the Webhook, each limited to this many at a time. |
| `upload_concurrency` | 3 | Separate per-instance limits for metadata checks, checksums, part reads and presigned PUTs. Each `upload_all()` also uses the smaller of this limit and the server’s `upload_config.concurrency` (default 1). |
| `media_cache_capacity` | 0 | Maximum cached upload receipts. Zero disables caching and sharing. `max_pending` bounds distinct in-flight uploads when enabled. |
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
