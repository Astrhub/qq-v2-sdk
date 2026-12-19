"""Read and checksum immutable upload ranges off the event loop."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from ._media_cache import Flight, share
from .errors import V2Error, ValidationError
from .media_types import _buffer_bytes

_T = TypeVar("_T")

_CHUNK_SIZE = 256 * 1024
_PREFIX = 10_002_432


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISREG(info.st_mode):
        raise ValidationError("invalid_media_input", "Expected a regular file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class _FileWork:
    """Keep the slot until the thread finishes, even when its caller stops waiting."""

    def __init__(self, concurrency: int) -> None:
        self._slots = asyncio.Semaphore(concurrency)
        self.running: set[asyncio.Task] = set()
        self.closed = False

    async def run(self, work: Callable[[threading.Event], _T]) -> _T:
        stop = threading.Event()

        def execute() -> _T:
            if stop.is_set():
                raise asyncio.CancelledError
            return work(stop)

        await self._slots.acquire()
        if self.closed:
            self._slots.release()
            raise V2Error(
                "stale_generation", "Transport generation is closed.", status=409
            )
        task = asyncio.create_task(asyncio.to_thread(execute))
        self.running.add(task)

        def release(done: asyncio.Task) -> None:
            self.running.discard(done)
            self._slots.release()
            if not done.cancelled():
                done.exception()

        task.add_done_callback(release)
        try:
            await asyncio.wait((task,))
        except asyncio.CancelledError:
            stop.set()
            raise
        return task.result()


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
    async def prepare(
        cls, value: object, *, pool: _FileWork | None = None
    ) -> UploadSource:
        work = pool if pool is not None else _FileWork(1)

        def prepare(stop: threading.Event) -> UploadSource:
            reader = value if isinstance(value, _Reader) else _open_reader(value)
            return cls._digest(reader, stop)

        return await work.run(prepare)

    @classmethod
    def _digest(cls, reader: _Reader, stop: threading.Event) -> UploadSource:
        md5, sha1 = hashlib.md5(), hashlib.sha1()
        prefix, sha256 = hashlib.md5(), hashlib.sha256()
        try:
            for offset in range(0, reader.size, _CHUNK_SIZE):
                if stop.is_set():
                    raise asyncio.CancelledError
                chunk = reader.read(offset, reader.size - offset)
                md5.update(chunk)
                sha1.update(chunk)
                sha256.update(chunk)
                if offset < _PREFIX:
                    prefix.update(memoryview(chunk)[: _PREFIX - offset])
                # Drop the old block before the next read allocates another one.
                del chunk
        except (OSError, ValueError) as exc:
            raise ValidationError("invalid_media_input", "Cannot read media.") from exc
        return cls(
            reader,
            md5.hexdigest(),
            sha1.hexdigest(),
            prefix.hexdigest(),
            sha256.hexdigest(),
        )


def _open_reader(value: object) -> _Reader:
    try:
        return _Reader.open(value)
    except (OSError, ValueError) as exc:
        raise ValidationError("invalid_media_input", "Cannot read media.") from exc


class UploadPreparations:
    """Bound local work independently of HTTP requests and presigned PUTs."""

    def __init__(self, concurrency: int, max_pending: int) -> None:
        self._metadata = _FileWork(concurrency)
        self._digests = _FileWork(concurrency)
        self.part_reads = _FileWork(concurrency)
        self._limit = max_pending
        self._callers: set[asyncio.Task] = set()
        self._opening: dict[Path, Flight[_Reader]] = {}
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
            if not isinstance(value, Path):
                return await UploadSource.prepare(value, pool=self._digests)
            reader = await share(
                self._opening,
                value,
                lambda: self._metadata.run(lambda stop: _open_reader(value)),
                limit=self._limit,
                name="qq-v2-media-open",
            )
            return await share(
                self._jobs,
                reader,
                lambda: UploadSource.prepare(reader, pool=self._digests),
                limit=self._limit,
                name="qq-v2-media-prepare",
            )
        finally:
            self._callers.discard(task)

    def close(self) -> set[asyncio.Task]:
        """Collect callers and shared workers for transport shutdown."""
        tasks = (
            self._callers
            | {flight.task for flight in self._opening.values()}
            | {job.task for job in self._jobs.values()}
        )
        for pool in (self._metadata, self._digests, self.part_reads):
            pool.closed = True
        self._opening.clear()
        self._jobs.clear()
        return tasks

    @property
    def running(self) -> set[asyncio.Task]:
        """Return worker thread tasks for transport shutdown to await."""
        return self._metadata.running | self._digests.running | self.part_reads.running


class UploadPart:
    def __init__(
        self,
        source: UploadSource,
        offset: int,
        size: int,
        *,
        pool: _FileWork | None = None,
    ) -> None:
        self._pool = pool if pool is not None else _FileWork(1)
        self.reader = source.reader
        self.offset = offset
        self.size = size
        self.digest = hashlib.md5()
        self.sent = 0

    @property
    def closed(self) -> bool:
        """Report whether the part reader has shut down."""
        return self._pool.closed

    def _next_chunk(self, _stop: threading.Event) -> bytes:
        data = self.reader.read(self.offset + self.sent, self.size - self.sent)
        self.digest.update(data)
        return data

    async def chunks(self) -> AsyncIterator[bytes]:
        while self.sent < self.size:
            data = await self._pool.run(self._next_chunk)
            self.sent += len(data)
            yield data
