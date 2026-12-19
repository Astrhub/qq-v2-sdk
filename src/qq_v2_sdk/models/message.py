"""Frozen high-level models for QQ messages."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .base import Event


@dataclass(frozen=True, slots=True, kw_only=True)
class User:
    """Identify the sender within the current conversation scene."""

    id: str
    raw: Mapping[str, Any]

    @property
    def member_openid(self) -> str | None:
        """Return the group member identifier when supplied."""
        value = self.raw.get("member_openid")
        return value if isinstance(value, str) else None

    @property
    def user_openid(self) -> str | None:
        """Return the direct user identifier when supplied."""
        value = self.raw.get("user_openid")
        return value if isinstance(value, str) else None

    @property
    def username(self) -> str | None:
        """Return the username when supplied."""
        value = self.raw.get("username")
        return value if isinstance(value, str) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class Message(Event):
    """Represent a chat message and its author."""

    id: str
    author: User
    content: str | None
    message_type: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupMessage(Message):
    """Represent a message received in a group."""

    group_openid: str


@dataclass(frozen=True, slots=True, kw_only=True)
class C2CMessage(Message):
    """Represent a message received in a direct conversation."""


@dataclass(frozen=True, slots=True, kw_only=True)
class GuildMessage(Message):
    """Represent a message received in a guild channel."""

    guild_id: str
    channel_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DirectMessage(Message):
    """Represent a message received in a direct channel."""

    guild_id: str
    channel_id: str
