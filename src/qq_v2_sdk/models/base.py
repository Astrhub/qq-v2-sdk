"""Typed event models sharing one frozen payload and parse diagnostics."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from ..api import QQAPI
from ..errors import ValidationError
from ..events import thaw
from ..identifiers import text_id
from ..media_types import MediaInput
from ..protocol import RawEnvelope
from .sent import SentMessage, send_text

_EMPTY: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """Represent one QQ dispatch with its metadata and API handle."""

    raw: Mapping[str, Any]
    _metadata: RawEnvelope = field(repr=False, compare=False)
    _api: QQAPI = field(repr=False, compare=False)

    @property
    def name(self) -> str | None:
        """Return the dispatch type."""
        value = self.raw.get("t")
        return value if isinstance(value, str) else None

    @property
    def event_id(self) -> str | None:
        """Return the outer event ID when QQ supplies one."""
        value = self.raw.get("id")
        return value if isinstance(value, str) else None

    @property
    def data(self) -> Any:
        """Return the dispatch body, which may not be a mapping."""
        return self.raw.get("d")

    @property
    def envelope(self) -> RawEnvelope:
        """Rebuild a detachable copy of the available envelope payload."""
        return replace(self._metadata, payload=self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        """Return the available envelope as independent mutable containers."""
        return thaw(self.raw)


@dataclass(frozen=True, slots=True, kw_only=True)
class GenericEvent(Event):
    """Keep the parsed shape of an unknown, malformed or payload-omitted event."""

    schema_missing: tuple[str, ...] = ()
    schema_invalid: tuple[str, ...] = ()
    payload_omitted: bool = False

    @classmethod
    def _limited(cls, envelope: RawEnvelope, api: QQAPI) -> "GenericEvent":
        """Project only the valid header fields without touching the payload body."""
        payload = envelope.payload
        header = {}
        for key, kind in (("op", int), ("t", str), ("id", str), ("s", int)):
            value = payload.get(key)
            if type(value) is kind:
                header[key] = value
        return cls(
            raw=MappingProxyType(header),
            _metadata=replace(envelope, payload={}),
            _api=api,
            schema_invalid=("payload",),
            payload_omitted=True,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionEvent(Event):
    """Represent session ready and resumed dispatches."""

    @property
    def session_id(self) -> str | None:
        """Return the session identifier announced by the dispatch."""
        data = self.data
        if isinstance(data, Mapping):
            value = data.get("session_id")
            if isinstance(value, str):
                return value
        return self._metadata.session_id


@dataclass(frozen=True, slots=True, kw_only=True)
class Notification(Event):
    """Represent an event that announces a change on a conversation."""

    family: str


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupNotification(Notification):
    """Represent a group notification eligible for passive replies."""

    group_openid: str

    async def reply(
        self,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        operation_id: str | None = None,
    ) -> SentMessage:
        """Reply to this group notification using its outer event ID."""
        return await send_text(
            self._api,
            "group",
            self.group_openid,
            content,
            event_id=self.event_id,
            operation_id=operation_id,
            file=file,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class C2CNotification(Notification):
    """Represent a direct notification eligible for passive replies."""

    openid: str

    async def reply(
        self,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        operation_id: str | None = None,
    ) -> SentMessage:
        """Reply to this direct notification using its outer event ID."""
        return await send_text(
            self._api,
            "c2c",
            self.openid,
            content,
            event_id=self.event_id,
            operation_id=operation_id,
            file=file,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Interaction(Event):
    """Represent a user interaction with the bot."""

    id: str
    type: int
    scene: str

    @property
    def resolved(self) -> Mapping[str, Any]:
        """Return the resolved interaction data, or an empty mapping."""
        data = self.data.get("data")
        resolved = data.get("resolved") if isinstance(data, Mapping) else None
        return resolved if isinstance(resolved, Mapping) else _EMPTY

    @property
    def requires_ack(self) -> bool:
        """Report whether QQ requires an explicit acknowledgement for this type."""
        return self.type in (11, 12)

    async def ack(self, code: int = 0, *, operation_id: str | None = None) -> None:
        """Acknowledge this interaction once with a result code from 0 to 5."""
        if type(code) is not int or not 0 <= code <= 5:
            raise ValidationError(
                "invalid_interaction_code", "Interaction result code must be 0 to 5."
            )
        text_id(self.id)
        self._api.http.check()
        operation_id = self._api._operation_id(operation_id)
        with self._api._interaction_acks.claim(self.id, code, operation_id) as send:
            if send:
                await self._api.on_interaction_result(
                    self.id, code, operation_id=operation_id
                )

    async def reply(
        self,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        operation_id: str | None = None,
    ) -> SentMessage:
        """Reply passively to this interaction in its group or direct scene."""
        if self.scene not in ("group", "c2c"):
            raise ValidationError(
                "invalid_source", "Interaction scene cannot receive passive replies."
            )
        field_name = "group_openid" if self.scene == "group" else "user_openid"
        target = self.data.get(field_name)
        if not isinstance(target, str) or not target:
            raise ValidationError(
                "invalid_source", "Interaction has no reply target for its scene."
            )
        if self.event_id is None:
            raise ValidationError(
                "invalid_source",
                "Cannot reply to this interaction without an outer event_id.",
            )
        return await send_text(
            self._api,
            "c2c" if self.scene == "c2c" else "group",
            target,
            content,
            event_id=self.event_id,
            operation_id=operation_id,
            file=file,
        )
