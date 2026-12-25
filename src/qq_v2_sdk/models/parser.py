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

_NOTIFICATION_TARGETS = {
    "GROUP_ADD_ROBOT": "group_openid",
    "GROUP_MSG_RECEIVE": "group_openid",
    "GROUP_BOT_RECV_SCOPE_CHANGE": "group_openid",
    "FRIEND_ADD": "openid",
    "C2C_MSG_RECEIVE": "openid",
}


def _valid_id(value: object) -> bool:
    try:
        text_id(value)
    except ValidationError:
        return False
    return True


def _diagnose(
    envelope: RawEnvelope,
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Return None only for valid known events, or field diagnostics for a fallback."""
    payload = envelope.payload
    validate_event(payload)
    if type(payload.get("op")) is not int or payload["op"] != 0:
        raise ValidationError(
            "invalid_sdk_event", "Only op=0 dispatch envelopes can be parsed."
        )
    name = payload.get("t")
    if not isinstance(name, str) or name not in SHAPES:
        return (), ()
    d = payload.get("d")
    missing = missing_fields(name, d)
    invalid = invalid_fields(name, d)
    if missing or invalid:
        return missing, invalid
    # RESUMED can carry an empty string instead of an object.
    if not isinstance(d, dict):
        return None
    if name in CHAT_EVENTS:
        _, scene, sender_field = CHAT_EVENTS[name]
        if scene == "group":
            targets = ("group_openid",)
        elif scene == "c2c":
            targets = ()
        else:
            targets = ("guild_id", "channel_id")
        if not _valid_id(d.get("id")):
            return (), ("id",)
        invalid_targets = tuple(key for key in targets if not _valid_id(d.get(key)))
        if invalid_targets:
            return (), invalid_targets
        author = d["author"]
        sender = author.get(sender_field)
        if sender is None or sender == "":
            return (f"author.{sender_field}",), ()
        if not _valid_id(sender):
            return (), (f"author.{sender_field}",)
        return None

    if name == "INTERACTION_CREATE":
        if not _valid_id(d.get("id")):
            return (), ("id",)
        return None

    target = _NOTIFICATION_TARGETS.get(name)
    if target is None:
        return None
    if envelope.event_id is None:
        return ("event_id",), ()
    if not _valid_id(envelope.event_id):
        return (), ("event_id",)
    if not _valid_id(d[target]):
        return (), (target,)
    return None


def _event_fields(envelope: RawEnvelope, api: QQAPI) -> dict[str, Any]:
    return {
        "raw": freeze(envelope.payload),
        "_metadata": replace(envelope, payload={}),
        "_api": api,
    }


def _generic(
    envelope: RawEnvelope,
    api: QQAPI,
    schema_missing: tuple[str, ...],
    schema_invalid: tuple[str, ...],
) -> GenericEvent:
    return GenericEvent(
        **_event_fields(envelope, api),
        schema_missing=schema_missing,
        schema_invalid=schema_invalid,
    )


def _parse_unhandled(envelope: RawEnvelope, api: QQAPI) -> GenericEvent | None:
    diagnosed = _diagnose(envelope)
    if diagnosed is None:
        return None
    return _generic(envelope, api, *diagnosed)


def parse_event(envelope: RawEnvelope, api: QQAPI) -> Event:
    """Build a high-level model from an op=0 envelope.

    Args:
        envelope: The parsed event envelope; other operations are rejected.
        api: The API handle stored on the model for later replies.
    """
    diagnosed = _diagnose(envelope)
    if diagnosed is not None:
        return _generic(envelope, api, *diagnosed)
    name = envelope.payload["t"]
    kwargs = _event_fields(envelope, api)
    if name in CONNECTION_EVENTS:
        return ConnectionEvent(**kwargs)

    d = kwargs["raw"]["d"]
    family = SHAPES[name].family
    if name in CHAT_EVENTS:
        _, scene, sender_field = CHAT_EVENTS[name]
        author = d["author"]
        kwargs.update(
            id=d["id"],
            author=User(id=author[sender_field], raw=author),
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
        return Interaction(id=d["id"], type=d["type"], scene=d["scene"], **kwargs)
    target = _NOTIFICATION_TARGETS.get(name)
    if target == "group_openid":
        return GroupNotification(family=family, group_openid=d[target], **kwargs)
    if target == "openid":
        return C2CNotification(family=family, openid=d[target], **kwargs)
    return Notification(family=family, **kwargs)
