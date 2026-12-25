"""Send passive text and media replies while tracking uploads and receipts."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from .._media_cache import TimedUpload
from .._upload import UploadSource
from ..errors import APIError, V2Error, ValidationError
from ..events import freeze
from ..identifiers import child_operation_id, text_id
from ..media_types import MAX_DIRECT_FILE_BYTES, MediaInput
from ..replies import MAX_SEQUENCE
from ..responses import MediaUpload, Scene, SentMessage
from .media import FILE_TYPES, _prepare_source
from .messages import (
    build_c2c_message_request,
    build_group_message_request,
    source_fields,
)

if TYPE_CHECKING:
    from . import QQAPI

_JSON_LIMIT = 1024 * 1024
_MediaScene = Literal["group", "c2c"]


def _receipt(
    api: QQAPI,
    scene: Scene,
    target_id: str,
    result: Mapping[str, Any] | None,
    msg_seq: int | None,
    operation_id: str | None,
    *,
    upload: MediaUpload | None = None,
) -> SentMessage:
    try:
        message_id = text_id(result.get("id") if result else None)
    except ValidationError:
        raise APIError(
            "invalid_native_response",
            "QQ returned no usable message ID.",
            status=502,
            phase="result_unknown",
            operation_id=operation_id,
        ) from None
    return SentMessage(
        id=message_id,
        scene=scene,
        target_id=target_id,
        msg_seq=msg_seq,
        raw=freeze(result),
        upload=upload,
        _api=api,
    )


async def _upload(
    api: QQAPI,
    scene: _MediaScene,
    target: str,
    file: MediaInput,
    parent: str,
    source: UploadSource | None,
) -> MediaUpload:
    post = api.post_group_file if scene == "group" else api.post_c2c_file
    operation_id = child_operation_id(parent, "files")
    if isinstance(file.value, str):
        result = await post(
            target,
            FILE_TYPES[file.kind],
            url=file.value,
            file_name=file.name,
            operation_id=operation_id,
        )
    elif isinstance(file.value, bytes) and len(file.value) <= MAX_DIRECT_FILE_BYTES:
        result = await post(
            target,
            FILE_TYPES[file.kind],
            file_data=file.value,
            file_name=file.name,
            operation_id=operation_id,
        )
    else:
        if source is None:
            source = await _prepare_source(api.http, file.value)
        async with await api._begin_prepared(
            scene, target, file, parent, source
        ) as task:
            await task.upload_all()
            result = await task.complete()
    return MediaUpload(
        file_info=result["file_info"], ttl=result["ttl"], raw=freeze(result)
    )


async def reserve_reply(
    api: QQAPI,
    msg_id: str,
    msg_seq: int | None,
    operation_id: str | None,
    body: dict[str, Any],
) -> int:
    """Validate the reply before reserving a number, including for custom stores."""
    api.http.check()
    if msg_seq is not None:
        source_fields({"msg_seq": msg_seq})
    # Escaping one Unicode character takes at most twelve ASCII bytes in JSON.
    chars = len(msg_id) + sum(len(v) for v in body.values() if isinstance(v, str))
    if "media" in body or chars > (_JSON_LIMIT - 512) // 12:
        candidate = dict(body, msg_id=msg_id, msg_seq=msg_seq or MAX_SEQUENCE)
        if len(json.dumps(candidate, allow_nan=False)) > _JSON_LIMIT:
            raise ValidationError("invalid_request", "Reply JSON exceeds 1 MiB.")
    try:
        sequence = await api.reply_sequencer.reserve(
            api.http.identity.robot, msg_id, msg_seq=msg_seq
        )
        source_fields({"msg_seq": sequence})
        return sequence
    except V2Error as exc:
        exc.operation_id = operation_id
        raise


async def send_media(
    api: QQAPI,
    scene: _MediaScene,
    target: str,
    file: MediaInput,
    *,
    msg_id: str | None,
    event_id: str | None,
    msg_seq: int | None,
    operation_id: str | None,
) -> SentMessage:
    """Upload a file and send one message to the same conversation."""
    api.http.check()
    text_id(target)
    if not isinstance(file, MediaInput):
        raise ValidationError("invalid_media_input", "Expected a MediaInput.")
    file = file._for_upload(allow_url=True)
    if msg_id is not None:
        text_id(msg_id)
    if event_id is not None:
        text_id(event_id)
    if (msg_id is not None and event_id is not None) or (
        msg_seq is not None and msg_id is None
    ):
        raise ValidationError("invalid_source", "Invalid media reply source.")
    if msg_seq is not None:
        source_fields({"msg_seq": msg_seq})
    parent = api._operation_id(operation_id) or uuid4().hex
    cache = api.http._media_cache
    if cache is None:
        result = await _upload(api, scene, target, file, parent, None)
        timed = TimedUpload(result, api.http.clock())
    else:
        source = None
        if isinstance(file.value, str):
            identity = "url:" + file.value
        else:
            source = await _prepare_source(api.http, file.value)
            identity = source.sha256
        api.http.check()
        key = (api.http.identity.robot, scene, target, file.kind, file.name, identity)
        timed = await cache.get(
            key,
            lambda: _upload(api, scene, target, file, parent, source),
            operation_id=parent,
        )
    upload = timed.receipt
    media = {"file_info": upload.file_info}
    attempted = False

    def check_receipt() -> None:
        if timed.expired(api.http.clock()):
            raise V2Error(
                "media_expired",
                "The uploaded media reference has expired.",
                status=409,
                phase="rejected" if attempted else "not_sent",
                operation_id=parent,
            )

    def before_send() -> None:
        nonlocal attempted
        check_receipt()
        # Only an explicit 401 can bring a message write back here.
        attempted = True

    try:
        check_receipt()
        if msg_id is not None:
            msg_seq = await reserve_reply(
                api, msg_id, msg_seq, parent, {"msg_type": 7, "media": media}
            )
            check_receipt()
        build = (
            build_group_message_request
            if scene == "group"
            else build_c2c_message_request
        )
        spec = build(
            target,
            msg_type=7,
            media=media,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            environment=api.identity.robot.environment,
        )
        sent = await api._execute_write(
            spec, kind="message", operation_id=parent, before_send=before_send
        )
        return _receipt(api, scene, target, sent, msg_seq, parent, upload=upload)
    except asyncio.CancelledError as exc:
        vars(exc)["upload"] = upload
        raise
    except V2Error as exc:
        exc.upload = upload
        raise
