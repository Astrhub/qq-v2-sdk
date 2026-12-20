"""Describe media sources and validate upload URLs."""

import inspect
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from .errors import ValidationError

MAX_DIRECT_FILE_BYTES = 5 * 1024 * 1024


def _buffer_size(value: bytes | bytearray | memoryview) -> int:
    if isinstance(value, (bytes, bytearray)):
        size = len(value)
    elif isinstance(value, memoryview):
        try:
            size = value.nbytes
        except ValueError:
            raise ValidationError(
                "invalid_media_input", "Media buffer has been released."
            ) from None
    else:
        raise ValidationError(
            "invalid_media_input", "Media data must be bytes, bytearray or memoryview."
        )
    if not 1 <= size <= 200_000_000:
        raise ValidationError("invalid_media_input", "Expected 1..200000000 bytes.")
    return size


def _buffer_bytes(value: bytes | bytearray | memoryview) -> bytes:
    _buffer_size(value)
    return value if type(value) is bytes else bytes(value)


class _DirectFileBody(dict[str, object]):
    """Mark a validated direct file_data upload body for the transport size limit."""


@dataclass(frozen=True)
class MediaInput:
    """Pair a media source with its kind and display name."""

    kind: str
    value: object
    name: str = "upload"
    allow_file_fallback: bool = field(default=True, kw_only=True)

    @classmethod
    def from_path(
        cls, path: str | Path, *, kind: str = "image", name: str | None = None
    ) -> "MediaInput":
        """Create a media input backed by a local file path."""
        if not isinstance(path, (str, Path)) or (isinstance(path, str) and not path):
            raise ValidationError(
                "invalid_media_input", "Media path must be a non-empty string or Path."
            )
        resolved = Path(path)
        return cls(
            kind=kind, value=resolved, name=resolved.name if name is None else name
        ).validate()

    @classmethod
    def from_bytes(
        cls,
        data: bytes | bytearray | memoryview,
        *,
        kind: str = "image",
        name: str = "upload",
    ) -> "MediaInput":
        """Create a media input backed by a bytes snapshot."""
        return cls(kind=kind, value=_buffer_bytes(data), name=name).validate()

    @classmethod
    def from_url(
        cls, url: str, *, kind: str = "image", name: str = "upload"
    ) -> "MediaInput":
        """Create a media input backed by a validated URL."""
        return cls(kind=kind, value=media_url(url), name=name).validate()

    def validate(self):
        """Check the media kind, source and file name without reading the stream."""
        if (
            not isinstance(self.kind, str)
            or self.kind not in {"image", "record", "video", "file"}
            or type(self.allow_file_fallback) is not bool
        ):
            raise ValidationError(
                "invalid_media_input",
                "Unsupported media kind or local file fallback policy.",
            )
        if isinstance(self.value, Path):
            valid = bool(str(self.value))
        elif isinstance(self.value, str):
            valid = bool(self.value) and len(self.value) <= 12 * 1024 * 1024
        elif isinstance(self.value, (bytes, bytearray, memoryview)):
            _buffer_size(self.value)
            valid = True
        else:
            read = getattr(self.value, "read", None)
            valid = callable(read) and not inspect.iscoroutinefunction(read)
        if not valid:
            raise ValidationError(
                "invalid_media_input", "Media input is missing or too large."
            )
        if (
            not isinstance(self.name, str)
            or not 1 <= len(self.name.encode()) <= 255
            or any(c in self.name for c in "/\\")
            or any(ord(c) < 32 or ord(c) == 127 for c in self.name)
            or self.name in {".", ".."}
        ):
            raise ValidationError(
                "invalid_media_name",
                "Use a bounded filename without path separators or control characters.",
            )
        return self

    def _for_upload(self, *, allow_url: bool = False) -> "MediaInput":
        """Normalize a validated source to a path, bytes snapshot or allowed URL."""
        self.validate()
        value = self.value
        if isinstance(value, Path) or type(value) is bytes:
            return self
        if isinstance(value, (bytes, bytearray, memoryview)):
            return replace(self, value=bytes(value))
        if isinstance(value, str) and allow_url:
            media_url(value)
            return self
        raise ValidationError(
            "invalid_media_input", "Expected a path, buffer or allowed URL."
        )


class _FileSource(Protocol):
    @property
    def size(self) -> int:
        raise NotImplementedError

    @property
    def closed(self) -> bool:
        raise NotImplementedError

    def chunks(self) -> AsyncIterator[bytes]:
        raise NotImplementedError


@dataclass(frozen=True)
class FilePart:
    """Represent a multipart field backed by a streaming media source."""

    blob: _FileSource
    name: str
    mime: str
    check: Callable[[], None] = lambda: None

    def payload(self):
        """Check access before yielding each chunk of the multipart body."""
        import aiohttp

        async def chunks():
            async for chunk in self.blob.chunks():
                self.check()
                yield chunk

        value = aiohttp.payload.AsyncIterablePayload(chunks(), content_type=self.mime)
        value._size = self.blob.size
        return value


def media_url(value, *, upload=False):
    """Validate a media URL, requiring HTTPS and no fragment for presigned uploads."""
    try:
        if (
            not isinstance(value, str)
            or not value
            or len(value.encode()) > 8192
            or any(ord(c) <= 32 or ord(c) == 127 for c in value)
            or "\\" in value
        ):
            raise ValueError
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ({"https"} if upload else {"http", "https"})
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError
        if (
            parsed.port is not None
            and not 1 <= parsed.port <= 65535
            or upload
            and parsed.fragment
        ):
            raise ValueError
        parsed.hostname.encode("idna")
        return value
    except (ValueError, UnicodeError):
        raise ValidationError(
            "invalid_media_url",
            "Media requires a bounded HTTP(S) URL without credentials; upload tickets require HTTPS.",
        ) from None
