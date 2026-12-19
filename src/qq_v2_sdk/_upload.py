"""Read and checksum immutable upload ranges off the event loop."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from .errors import ValidationError

_CHUNK_SIZE = 256 * 1024
_PREFIX = 10_002_432


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISREG(info.st_mode):
        raise ValidationError("invalid_media_input", "Expected a regular file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, slots=True)
class _Reader:
    value: bytes | Path
    size: int
    stamp: tuple[int, ...] | None

    @classmethod
    def open(cls, value: object) -> _Reader:
        if isinstance(value, bytes):
            size, stamp = len(value), None
        elif isinstance(value, Path):
            stamp = _stamp(value.stat())
            size = stamp[2]
        else:
            raise ValidationError("invalid_media_input", "Expected bytes or a path.")
        if not 1 <= size <= 200_000_000:
            raise ValidationError("invalid_media_input", "Expected 1..200000000 bytes.")
        return cls(value, size, stamp)

    def read(self, offset: int, length: int) -> bytes:
        length = min(length, _CHUNK_SIZE)
        if isinstance(self.value, bytes):
            return self.value[offset : offset + length]
        # Keep the entire file lifetime inside one worker call, even on cancellation.
        with self.value.open("rb") as stream:
            if _stamp(os.fstat(stream.fileno())) == self.stamp:
                stream.seek(offset)
                data = stream.read(length)
                if (
                    len(data) == length
                    and _stamp(os.fstat(stream.fileno())) == self.stamp
                ):
                    return data
        raise ValidationError("invalid_media_input", "File changed during upload.")


@dataclass(frozen=True, slots=True)
class UploadSource:
    reader: _Reader
    md5: str
    sha1: str
    md5_10m: str
    sha256: str

    @property
    def size(self) -> int:
        return self.reader.size

    @classmethod
    async def prepare(cls, value: object) -> UploadSource:
        md5, sha1 = hashlib.md5(), hashlib.sha1()
        prefix, sha256 = hashlib.md5(), hashlib.sha256()

        def update(offset: int) -> None:
            chunk = reader.read(offset, reader.size - offset)
            md5.update(chunk)
            sha1.update(chunk)
            sha256.update(chunk)
            if offset < _PREFIX:
                prefix.update(chunk[: _PREFIX - offset])

        try:
            reader = await asyncio.to_thread(_Reader.open, value)
            for offset in range(0, reader.size, _CHUNK_SIZE):
                await asyncio.to_thread(update, offset)
        except (OSError, ValueError) as exc:
            raise ValidationError("invalid_media_input", "Cannot read media.") from exc
        return cls(
            reader,
            md5.hexdigest(),
            sha1.hexdigest(),
            prefix.hexdigest(),
            sha256.hexdigest(),
        )


class UploadPart:
    def __init__(self, source: UploadSource, offset: int, size: int) -> None:
        self.reader = source.reader
        self.offset = offset
        self.size = size
        self.digest = hashlib.md5()
        self.sent = 0

    def _next_chunk(self) -> bytes:
        data = self.reader.read(self.offset + self.sent, self.size - self.sent)
        self.digest.update(data)
        return data

    async def chunks(self) -> AsyncIterator[bytes]:
        while self.sent < self.size:
            data = await asyncio.to_thread(self._next_chunk)
            self.sent += len(data)
            yield data
