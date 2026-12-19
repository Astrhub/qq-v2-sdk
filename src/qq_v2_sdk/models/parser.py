"""Build high-level models from op=0 QQ dispatch envelopes."""

from dataclasses import replace
from typing import Any

from ..api import QQAPI
from ..catalog import CONNECTION_EVENTS
from ..errors import ValidationError
from ..event_types import SHAPES, invalid_fields, missing_fields
from ..events import freeze, validate_event
from ..identifiers import text_id
from ..protocol import CHAT_EVENTS, RawEnvelope
from .base import (
    C2CNotification,
    ConnectionEvent,
    Event,
    GenericEvent,
    GroupNotification,
    Interaction,
    Notification,
)
from .message import (
    C2CMessage,
    DirectMessage,
    GroupMessage,
    GuildMessage,
    User,
)


def _valid_id(value: object) -> bool:
    try:
        text_id(value)
    except ValidationError:
        return False
    return True


def parse_event(envelope: RawEnvelope, api: QQAPI) -> Event:
    """Build a high-level model from an op=0 envelope.

    Args:
        envelope: The parsed event envelope; other operations are rejected.
        api: The API handle stored on the model for later replies.
    """
    payload = envelope.payload
    validate_event(payload)
    if type(payload.get("op")) is not int or payload["op"] != 0:
        raise ValidationError(
            "invalid_sdk_event", "Only op=0 dispatch envelopes can be parsed."
        )
    kwargs: dict[str, Any] = {
        "raw": freeze(payload),
        "_metadata": replace(envelope, payload={}),
        "_api": api,
    }
    name = payload.get("t")
    if not isinstance(name, str) or name not in SHAPES:
        return GenericEvent(**kwargs)

    missing = missing_fields(name, payload.get("d"))
    invalid = invalid_fields(name, payload.get("d"))
    if missing or invalid:
        return GenericEvent(**kwargs, schema_missing=missing, schema_invalid=invalid)
    if name in CONNECTION_EVENTS:
        return ConnectionEvent(**kwargs)

    d = kwargs["raw"]["d"]
    family = SHAPES[name].family
    if name in CHAT_EVENTS:
        _, scene, sender_field = CHAT_EVENTS[name]
        if scene == "group":
            targets = ("group_openid",)
        elif scene == "c2c":
            targets = ()
        else:
            targets = ("guild_id", "channel_id")
        if not _valid_id(d.get("id")):
            return GenericEvent(**kwargs, schema_invalid=("id",))
        invalid_targets = tuple(key for key in targets if not _valid_id(d.get(key)))
        if invalid_targets:
            return GenericEvent(**kwargs, schema_invalid=invalid_targets)
        author = d["author"]
        sender = author.get(sender_field)
        if sender is None or sender == "":
            return GenericEvent(**kwargs, schema_missing=(f"author.{sender_field}",))
        if not _valid_id(sender):
            return GenericEvent(**kwargs, schema_invalid=(f"author.{sender_field}",))
        kwargs.update(
            id=d["id"],
            author=User(id=sender, raw=author),
            content=d.get("content"),
            message_type=d.get("message_type"),
        )
        if scene == "group":
            return GroupMessage(group_openid=d["group_openid"], **kwargs)
        if scene == "c2c":
            return C2CMessage(**kwargs)
        ids = {"guild_id": d["guild_id"], "channel_id": d["channel_id"]}
        if scene == "channel":
            return GuildMessage(**ids, **kwargs)
        return DirectMessage(**ids, **kwargs)

    if name == "INTERACTION_CREATE":
        if not _valid_id(d.get("id")):
            return GenericEvent(**kwargs, schema_invalid=("id",))
        return Interaction(id=d["id"], type=d["type"], scene=d["scene"], **kwargs)

    if name in ("GROUP_ADD_ROBOT", "GROUP_MSG_RECEIVE"):
        target = "group_openid"
    elif name in ("FRIEND_ADD", "C2C_MSG_RECEIVE"):
        target = "openid"
    else:
        return Notification(family=family, **kwargs)

    if envelope.event_id is None:
        return GenericEvent(**kwargs, schema_missing=("event_id",))
    if not _valid_id(envelope.event_id):
        return GenericEvent(**kwargs, schema_invalid=("event_id",))
    if not _valid_id(d[target]):
        return GenericEvent(**kwargs, schema_invalid=(target,))
    if target == "group_openid":
        return GroupNotification(family=family, group_openid=d[target], **kwargs)
    return C2CNotification(family=family, openid=d[target], **kwargs)
