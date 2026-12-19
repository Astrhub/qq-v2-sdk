"""Describe QQ write receipts without discarding extension fields."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypedDict


class MessageExtInfo(TypedDict, total=False):
    """Describe the reference index assigned by QQ."""

    ref_idx: str


class MessageResponse(TypedDict, total=False):
    """Describe a successful group or C2C message response."""

    id: str
    timestamp: str
    ext_info: MessageExtInfo


class _UploadedFile(TypedDict):
    file_info: str
    ttl: int


class FileResponse(_UploadedFile, total=False):
    """Describe a direct upload or multipart merge response."""

    file_uuid: str
    id: str
    raw_url: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MediaUpload:
    """Keep the upload receipt separate from the message delivery outcome."""

    file_info: str = field(repr=False)
    ttl: int
    raw: Mapping[str, Any] = field(repr=False)


class _RecallPort(Protocol):
    async def recall_group_message(
        self, target: str, message_id: str, /, *, operation_id: str | None = None
    ) -> dict | None:
        raise NotImplementedError

    async def recall_c2c_message(
        self, target: str, message_id: str, /, *, operation_id: str | None = None
    ) -> dict | None:
        raise NotImplementedError

    async def recall_message(
        self, target: str, message_id: str, /, *, operation_id: str | None = None
    ) -> dict | None:
        raise NotImplementedError

    async def recall_dms(
        self, target: str, message_id: str, /, *, operation_id: str | None = None
    ) -> dict | None:
        raise NotImplementedError


Scene = Literal["group", "c2c", "channel", "dm"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SentMessage:
    """Keep the message ID, destination and original write receipt."""

    id: str
    scene: Scene
    target_id: str
    msg_seq: int | None
    raw: Mapping[str, Any]
    _api: _RecallPort = field(repr=False, compare=False)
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
