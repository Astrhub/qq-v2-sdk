"""Frozen high-level models for QQ messages."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..media_types import MediaInput
from ..types import SuggestPrompt
from .base import Event
from .sent import SentMessage, send_text
from .stream import ContentType, InputMode, StreamReply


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

    @property
    def nudge(self) -> Mapping[str, Any] | None:
        """Return the read-only nudge payload when this is a nudge message."""
        value = self.data.get("nudge")
        return value if isinstance(value, Mapping) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupMessage(Message):
    """Represent a message received in a group."""

    group_openid: str

    async def reply(
        self,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> SentMessage:
        """Reply to this group message."""
        return await send_text(
            self._api,
            "group",
            self.group_openid,
            content,
            msg_id=self.id,
            msg_seq=msg_seq,
            operation_id=operation_id,
            file=file,
        )

    async def reply_private(
        self,
        user_openid: str,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> SentMessage:
        """Reply privately and allocate a sequence for the source message."""
        return await send_text(
            self._api,
            "c2c",
            user_openid,
            content,
            msg_id=self.id,
            msg_seq=msg_seq,
            operation_id=operation_id,
            file=file,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class C2CMessage(Message):
    """Represent a message received in a direct conversation."""

    async def reply(
        self,
        content: str | None = None,
        *,
        file: MediaInput | None = None,
        msg_seq: int | None = None,
        operation_id: str | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
    ) -> SentMessage:
        """Reply to this message in the direct conversation."""
        return await send_text(
            self._api,
            "c2c",
            self.author.id,
            content,
            msg_id=self.id,
            msg_seq=msg_seq,
            operation_id=operation_id,
            suggest_prompt=suggest_prompt,
            file=file,
        )

    async def reply_stream(
        self,
        content: str,
        *,
        input_mode: InputMode = "append",
        content_type: ContentType = "text",
        msg_seq: int | None = None,
        operation_id: str | None = None,
    ) -> StreamReply:
        """Start a streamed reply in the direct conversation."""
        return await StreamReply._start(
            self._api,
            self.author.id,
            self.id,
            content,
            input_mode=input_mode,
            content_type=content_type,
            msg_seq=msg_seq,
            operation_id=operation_id,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class GuildMessage(Message):
    """Represent a message received in a guild channel."""

    guild_id: str
    channel_id: str

    async def reply(
        self, content: str, *, operation_id: str | None = None
    ) -> SentMessage:
        """Reply to this channel message."""
        return await send_text(
            self._api,
            "channel",
            self.channel_id,
            content,
            msg_id=self.id,
            operation_id=operation_id,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DirectMessage(Message):
    """Represent a message received in a direct channel."""

    guild_id: str
    channel_id: str

    async def reply(
        self, content: str, *, operation_id: str | None = None
    ) -> SentMessage:
        """Reply to this direct message."""
        return await send_text(
            self._api,
            "dm",
            self.guild_id,
            content,
            msg_id=self.id,
            operation_id=operation_id,
        )
