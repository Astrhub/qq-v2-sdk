"""Send passive replies and keep the receipt needed to recall each one."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from ..api import QQAPI
from ..api.messages import source_fields
from ..errors import APIError, V2Error, ValidationError
from ..events import freeze
from ..identifiers import text_id
from ..media_types import MediaInput
from ..replies import MAX_SEQUENCE
from ..responses import MediaUpload

Scene = Literal["group", "c2c", "channel", "dm"]
_JSON_LIMIT = 1024 * 1024


@dataclass(frozen=True, slots=True, kw_only=True)
class SentMessage:
    """Keep the message ID, destination and original write receipt."""

    id: str
    scene: Scene
    target_id: str
    msg_seq: int | None
    raw: Mapping[str, Any]
    _api: QQAPI = field(repr=False, compare=False)
    upload: MediaUpload | None = field(default=None, repr=False)

    @property
    def ref_idx(self) -> str | None:
        """Return the reference index for quoting this reply."""
        info = self.raw.get("ext_info")
        value = info.get("ref_idx") if isinstance(info, Mapping) else None
        return value if isinstance(value, str) else None

    async def recall(self, *, operation_id: str | None = None) -> dict | None:
        """Recall the reply in its original conversation."""
        method = {
            "group": self._api.recall_group_message,
            "c2c": self._api.recall_c2c_message,
            "channel": self._api.recall_message,
            "dm": self._api.recall_dms,
        }[self.scene]
        return await method(self.target_id, self.id, operation_id=operation_id)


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


async def send_text(
    api: QQAPI,
    scene: Scene,
    target_id: str,
    content: str | None,
    *,
    file: MediaInput | None = None,
    msg_id: str | None = None,
    event_id: str | None = None,
    msg_seq: int | None = None,
    operation_id: str | None = None,
) -> SentMessage:
    """Send a passive text or media reply to a message or event."""
    if file is not None:
        if content is not None:
            raise ValidationError("invalid_message", "Choose either text or a file.")
        if scene not in ("group", "c2c") or (msg_id is None and event_id is None):
            raise ValidationError("invalid_source", "Expected a media reply source.")
        send = api.send_group_media if scene == "group" else api.send_c2c_media
        return await send(
            target_id,
            file,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            operation_id=operation_id,
        )
    if not isinstance(content, str) or not content:
        raise ValidationError("invalid_message", "Expected nonempty text.")
    if (msg_id is None) == (event_id is None):
        raise ValidationError("invalid_source", "Expected msg_id or event_id.")
    if event_id is not None and (scene not in ("group", "c2c") or msg_seq is not None):
        raise ValidationError("invalid_source", "Invalid event reply parameters.")
    if msg_id is not None:
        text_id(msg_id)
    if event_id is not None:
        text_id(event_id)
    text_id(target_id)
    operation_id = api._operation_id(operation_id)
    if scene in ("group", "c2c"):
        if msg_id is not None:
            msg_seq = await reserve_reply(
                api, msg_id, msg_seq, operation_id, {"msg_type": 0, "content": content}
            )
        post = api.post_group_message if scene == "group" else api.post_c2c_message
        result = await post(
            target_id,
            content=content,
            msg_id=msg_id,
            event_id=event_id,
            msg_seq=msg_seq,
            operation_id=operation_id,
        )
    else:
        send = api.post_message if scene == "channel" else api.post_dms
        result = await send(
            target_id, content=content, msg_id=msg_id, operation_id=operation_id
        )
    return _receipt(api, scene, target_id, result, msg_seq, operation_id)
