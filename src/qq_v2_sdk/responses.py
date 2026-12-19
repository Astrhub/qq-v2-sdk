"""Describe QQ write receipts without discarding extension fields."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TypedDict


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
