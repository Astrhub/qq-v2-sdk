"""Read and checksum immutable upload ranges off the event loop."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from ._media_cache import Flight, share
from .errors import V2Error, ValidationError
from .media_types import _buffer_bytes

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
        if isinstance(value, (bytes, bytearray, memoryview)):
            value = _buffer_bytes(value)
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
            reader = value if isinstance(value, _Reader) else await _open_reader(value)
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


async def _open_reader(value: object) -> _Reader:
    try:
        return await asyncio.to_thread(_Reader.open, value)
    except (OSError, ValueError) as exc:
        raise ValidationError("invalid_media_input", "Cannot read media.") from exc


class UploadPreparations:
    """Bound local work independently of HTTP requests and presigned PUTs."""

    def __init__(self, concurrency: int, max_pending: int) -> None:
        self._slots = asyncio.Semaphore(concurrency)
        self._limit = max_pending
        self._callers: set[asyncio.Task] = set()
        self._jobs: dict[_Reader, Flight[UploadSource]] = {}

    async def prepare(self, value: object) -> UploadSource:
        """Admit callers before stat and share only concurrent file versions."""
        if len(self._callers) >= self._limit:
            raise V2Error("media_busy", "Too many pending preparations.", status=429)
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("File preparation requires an asyncio task.")
        self._callers.add(task)
        try:
            async with self._slots:
                if not isinstance(value, Path):
                    return await UploadSource.prepare(value)
                reader = await _open_reader(value)
            # Never keep a slot while waiting for a shared worker to acquire one.
            return await share(
                self._jobs,
                reader,
                lambda: self._hash(reader),
                limit=self._limit,
                name="qq-v2-media-prepare",
            )
        finally:
            self._callers.discard(task)

    async def _hash(self, reader: _Reader) -> UploadSource:
        async with self._slots:
            return await UploadSource.prepare(reader)

    def close(self) -> set[asyncio.Task]:
        """Collect callers and shared workers for transport shutdown."""
        tasks = self._callers | {job.task for job in self._jobs.values()}
        self._jobs.clear()
        return tasks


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
