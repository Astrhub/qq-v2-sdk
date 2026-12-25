"""Send passive text or media replies."""

from ..api import QQAPI
from ..api._send import _receipt, reserve_reply
from ..api.messages import _validate_suggest_prompt
from ..errors import ValidationError
from ..identifiers import text_id
from ..media_types import MediaInput
from ..responses import Scene, SentMessage
from ..types import SuggestPrompt

__all__ = ("SentMessage", "send_text")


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
    suggest_prompt: list[SuggestPrompt] | None = None,
) -> SentMessage:
    """Send a passive text or media reply to a message or event."""
    if suggest_prompt is not None:
        if scene != "c2c":
            raise ValidationError(
                "invalid_message", "suggest_prompt is only valid for C2C messages."
            )
        if file is not None:
            raise ValidationError(
                "invalid_message", "suggest_prompt is only valid for text messages."
            )
        _validate_suggest_prompt(suggest_prompt)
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
        message_kwargs = {
            "content": content,
            "msg_id": msg_id,
            "event_id": event_id,
            "msg_seq": msg_seq,
            "operation_id": operation_id,
        }
        if scene == "c2c":
            message_kwargs["suggest_prompt"] = suggest_prompt
        result = await post(target_id, **message_kwargs)
    else:
        send = api.post_message if scene == "channel" else api.post_dms
        result = await send(
            target_id, content=content, msg_id=msg_id, operation_id=operation_id
        )
    return _receipt(api, scene, target_id, result, msg_seq, operation_id)
