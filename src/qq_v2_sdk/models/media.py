"""Send uploaded media without replaying an uncertain message write."""

import asyncio
from typing import Literal
from uuid import uuid4

from .._upload import UploadSource
from ..api import QQAPI
from ..api.media import FILE_TYPES, _prepare_source
from ..api.messages import source_fields
from ..errors import V2Error, ValidationError
from ..events import freeze
from ..identifiers import child_operation_id, text_id
from ..media_types import MAX_DIRECT_FILE_BYTES, MediaInput, media_url
from ..responses import MediaUpload
from .sent import SentMessage, _receipt, reserve_reply

_MediaScene = Literal["group", "c2c"]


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
    file.validate()
    if isinstance(file.value, str):
        media_url(file.value)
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
        upload = await _upload(api, scene, target, file, parent, None)
    else:
        source = None
        if isinstance(file.value, str):
            identity = "url:" + file.value
        else:
            source = await _prepare_source(api.http, file.value)
            identity = source.sha256
        api.http.check()
        key = (api.http.identity.robot, scene, target, file.kind, file.name, identity)
        upload = await cache.get(
            key, lambda: _upload(api, scene, target, file, parent, source)
        )
    media = {"file_info": upload.file_info}
    try:
        if msg_id is not None:
            msg_seq = await reserve_reply(
                api, msg_id, msg_seq, parent, {"msg_type": 7, "media": media}
            )
        post = api.post_group_message if scene == "group" else api.post_c2c_message
        result = await post(
            target,
            msg_type=7,
            media=media,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            operation_id=parent,
        )
        return _receipt(api, scene, target, result, msg_seq, parent, upload=upload)
    except asyncio.CancelledError as exc:
        vars(exc)["upload"] = upload
        raise
    except V2Error as exc:
        exc.upload = upload
        raise
