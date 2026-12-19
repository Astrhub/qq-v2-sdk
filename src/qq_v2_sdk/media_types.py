"""Describe media sources and validate upload URLs."""

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import ValidationError

MAX_DIRECT_FILE_BYTES = 5 * 1024 * 1024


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
        cls, data: bytes, *, kind: str = "image", name: str = "upload"
    ) -> "MediaInput":
        """Create a media input backed by raw bytes."""
        if not isinstance(data, bytes):
            raise ValidationError("invalid_media_input", "Media data must be bytes.")
        return cls(kind=kind, value=data, name=name).validate()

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
            valid = 0 < len(self.value) <= 200_000_000
        else:
            valid = callable(
                getattr(self.value, "read", None)
            ) and not inspect.iscoroutinefunction(self.value.read)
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


@dataclass(frozen=True)
class FilePart:
    """Represent a multipart field backed by a streaming media source."""

    blob: object
    name: str
    mime: str
    check: object = lambda: None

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
