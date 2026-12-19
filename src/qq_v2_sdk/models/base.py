"""Typed event models sharing one frozen payload and parse diagnostics."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from ..api import QQAPI
from ..events import thaw
from ..protocol import RawEnvelope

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
        """Rebuild a detachable copy of the original envelope."""
        return replace(self._metadata, payload=self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        """Return the complete envelope as independent mutable containers."""
        return thaw(self.raw)


@dataclass(frozen=True, slots=True, kw_only=True)
class GenericEvent(Event):
    """Keep the parsed shape of an unknown or structurally unexpected event."""

    schema_missing: tuple[str, ...] = ()
    schema_invalid: tuple[str, ...] = ()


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


@dataclass(frozen=True, slots=True, kw_only=True)
class C2CNotification(Notification):
    """Represent a direct notification eligible for passive replies."""

    openid: str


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
