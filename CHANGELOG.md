# Changelog

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## Unreleased

## 1.1.0 - 2026-12-26

### Added

- Build group, C2C, C2C stream, channel and guild direct message requests as `RequestSpec` objects without a client or network access.
- `Button` supports confirmation dialogs, mutually exclusive callback groups and the C2C image picker. The builder rejects prompts with no visible text and common links. Group IDs must contain 1 to 512 characters, with no control characters or invisible-only values. Enforce mutual exclusion in the callback handler as client support varies.
- Support `suggest_prompt` in C2C messages and streamed replies. Expose read-only nudge data through `message.nudge` for `message_type=104`.
- Allow replies to `GROUP_BOT_RECV_SCOPE_CHANGE` notifications. This event replaces `GROUP_MSG_RECEIVE` and `GROUP_MSG_REJECT`, which the SDK still recognizes.
- Add synchronous, frozen diagnostics snapshots for `Client`, HTTP transports and WebSocket shard groups without exposing sensitive data or making network calls.

### Fixed

- Reject dot-segment targets in message interfaces and require `markdown` for group and C2C messages with `msg_type=2`.
- Report invalid message fields, extensions, C2C stream suggestions and malformed channel image form fields as `ValidationError` before sending; reject channel Markdown combined with `file_image`. Preserve the operation ID on encoding failures.
- Validate C2C `replace` stream fragments against the most recent successful body before sending; invalid prefixes now fail locally without advancing the stream.
- `Button` now sends the original label as `visited_label` by default to prevent blank buttons after a click. Explicit labels and raw dictionaries are preserved.
- Keep the five retired channel schedule methods, but raise `V2Error(code="unsupported", status=501)` locally instead of sending a request.
- For OpenAPI requests, refresh the Access Token and retry once only on business code `40011027`. Retry business codes `50000000`–`59999999` only for reads. HTTP 429 responses without a business code and legacy one-time retry codes no longer trigger retries.
- Classify QQ business codes `40034122` and `40034123` as public `WakeupError` exceptions with stable error codes `wakeup_quota_exhausted` and `wakeup_unsupported`.

## 1.0.1 - 2026-12-23

### Fixed

- Check queue capacity and byte budget before binding per-owner client views in `EventBus.publish()`, so events rejected with `subscription_gap` no longer create extra `with_options(owner=...)` views and closed subscriptions are not bound.

## 1.0.0 - 2026-12-21

### Added

- Add `Client.setup_hook()`, `Client.start_webhook()` and `Client.run_webhook()` for running the built-in webhook server.
- Add `MediaInput` sources and `QQAPI.begin_upload()` with `upload_all()` for concurrent presigned chunk uploads, plus `TransportConfig.upload_concurrency` (default 3).
- Send media in two steps and keep the upload receipt if the message write fails.
- Add an opt-in, bounded media cache that shares concurrent uploads and respects QQ expiry times.
- Add independent event listeners with `Client.listen()`, `add_listener()`, `remove_listener()` and `wait_for()`.
- Add `TransportConfig.gateway_queue_size` and a per-shard WebSocket dispatch queue that fails with `gateway_queue_full` when full.
- Add `QQAPI.request()` for QQ endpoints without a typed method, and keyword extensions `extra_body` on message methods and `extra_query` on `get_group_announces`.
- Add an immutable `TransportConfig` for HTTP connection pooling, concurrency limits and timeouts; `Client`, `HTTPTransport` and `Webhook` accept it as `transport_config`. Its optional `proxy` field routes the Token, OpenAPI, WebSocket and presigned upload connections the SDK creates through an HTTP(S) proxy.
- Add `Client` raw event hook `on_raw_event` for every `op=0` dispatch before event-specific handlers, and `Intents.from_raw()` for explicit 32-bit masks, with subtraction to remove subscription bits.
- Add `V2Error` subclasses covering the `APIError`, `NetworkError` and `ValidationError` categories, plus a read-only `retry_after_seconds` property.
- Support typed callbacks and `on_unknown_event` with `event_mode="typed"`.
- Add `Markdown`, `TuwenCard`, `Embed`, `Ark`, `Button` and `KeyboardBuilder` message builders accepted directly by message methods or through `.to_dict()`.
- Support optional `Button.unsupport_tips` for clients that cannot perform a button action.
- Add `tools/protocol_diff.py` to compare the SDK against QQ official API v2 Markdown snapshots, and add `source`, `since` and `deprecated` fields to `Endpoint`.
- Add `parse_event()` and immutable high-level event models (`Event`, `GenericEvent`, `ConnectionEvent`, `Notification`, `Interaction` and the message models) for decoding `op=0` envelopes outside the client.
- Add per-message reply helpers on message models (`reply`, `reply_private`) with `ReplySequencer` and `SentMessage.recall`.
- Add streamed C2C replies: `C2CMessage.reply_stream()` returns a `StreamReply` for continued fragments with `await stream.send(content)`.
- Add passive event replies and guard against duplicate interaction acknowledgements.
- Add local benchmarks for event dispatch, HTTP requests, Webhook verification, gateway heartbeats and media sends, plus lifecycle checks for repeated startup and sustained operation.

### Fixed

- Fix HTTP 500 responses when `Webhook.handle()` receives a `BaseRequest` from `aiohttp.web.Server`.
- Preserve existing `SentMessage` imports and use the same receipt type for media sends and replies.
- Snapshot mutable upload buffers and reject invalid sources before file preparation.
- Report shared upload shutdown as `stale_generation` without cancelling waiting callers.
- Share in-progress checksums with late arrivals and retain file slots until the underlying work finishes.
- Accept read-only mappings and sequences in message builders and explain when Markdown needs `msg_type=2`.
- Preserve explicit upload names and stop media sends when the reference expires before dispatch.
- Bound local file preparation and share concurrent checksum work for the same file version.
- Release shared upload slots on completion and count receipt lifetimes from upload success.
- Reserve separate capacity for subscription gap reports and expose `Client.has_listener()`.
- Allow background tasks started by event handlers to use `wait_for()`.
- Prevent late READY callbacks from restoring invalidated sessions and preserve fatal gateway close codes.
- Allow manual retries of cancelled interaction acknowledgements and stream fragments when the write was not sent or was rejected.
- Avoid materializing known events for a generic-only callback, and omit payloads that exceed structural limits or contain non-finite numbers in `GenericEvent` with `payload_omitted=True`.
- Clarify why an interaction without an outer event ID cannot receive a passive reply.
- Allow validated `file_data` uploads up to 5 MiB to pass the JSON request size check and encode the body once per request, reusing it across the Access Token retry.
- Preserve request bodies while waiting for a slot or token and across 401 retries.
- Coalesce concurrent Webhook retries with the same signature into one handler call. Closing the Webhook cancels slow body reads, and a successful delivery keeps the Webhook online after all waiters cancel.
- Keep healthy WebSocket shards running when a callback fails on another shard.
- Describe unsupported capabilities without prototype wording and clarify the sandbox rejection message; accept `unittest.mock.create_autospec` async callbacks on Python 3.10 through 3.12 while retaining deprecation-warning-free coroutine checks on Python 3.13 and later.
- Treat invalid IDs, upload URLs and cursors returned by upload preparation and pagination as response errors; caller input errors still raise `ValidationError`.
- Remove redundant deep copies when parsing events and building or exporting read-only event views.

## 0.1.0 - 2026-12-18

### Added

- Async HTTP, WebSocket and Webhook transports for QQ Bot API v2, with 102 HTTP targets and 62 event types.
- Client event handlers, intent selection and direct QQAPI access for applications and framework adapters.
- Group and C2C replies, media uploads, image-text cards and typed event views.
- Runnable examples, bilingual quickstarts and an API reference for Python 3.10+.
