"""Upload group and C2C media directly or in parts."""

import asyncio
import base64
import math
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from .._upload import UploadPart, UploadSource
from ..errors import APIError, V2Error, ValidationError
from ..identifiers import child_operation_id, text_id
from ..media_types import (
    MAX_DIRECT_FILE_BYTES,
    FilePart,
    MediaInput,
    _DirectFileBody,
    media_url,
)
from ..responses import FileResponse
from ..transport.http import HTTPTransport
from .messages import _NativeWrites, fields, segment

FILE_TYPES = {"image": 1, "video": 2, "record": 3, "file": 4}
_UploadT = TypeVar("_UploadT", bound="NativeUploadHandle")


def file_type(value: int) -> int:
    """Require a QQ media type code from 1 to 4."""
    if type(value) is not int or value not in (1, 2, 3, 4):
        raise ValidationError("invalid_media_type", "QQ file_type must be 1..4.")
    return value


def filename(value: str) -> str:
    """Require a file name of at most 255 UTF-8 bytes without path separators."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value.encode()) <= 255
        or any(c in value for c in "/\\")
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValidationError(
            "invalid_media_name", "Use a bounded filename without path separators."
        )
    return value


def _invalid_upload_response(parent_id: str, exc: ValidationError) -> APIError:
    return APIError(
        exc.code,
        str(exc),
        status=502,
        phase="result_unknown",
        operation_id=child_operation_id(parent_id, "prepare"),
    )


async def _prepare_source(http: HTTPTransport, value: object) -> UploadSource:
    """Check transport state before admitting local file work."""
    http.check()
    return await http._preparations.prepare(value)


class NativeUploadHandle:
    """Manage a multipart upload from the first PUT through the final merge.

    Use QQ's original part indices, which may start at 0 or 1.
    """

    def __init__(
        self,
        view: "NativeMediaMixin",
        scene: str,
        target: str,
        file: MediaInput,
        parent_id: str,
        response: dict,
        *,
        source: UploadSource | None = None,
    ) -> None:
        """Validate the server's part list against the local file size."""
        self.view, self.scene, self.target = view, scene, target
        self.parent_id = parent_id
        if source is None:
            if not isinstance(file, MediaInput):
                raise ValidationError(
                    "invalid_media_input", "A MediaInput snapshot is required."
                )
            snapshot = file._for_upload()
            if not isinstance(snapshot.value, bytes):
                raise ValidationError(
                    "invalid_media_input",
                    "Direct upload handles require non-empty byte data.",
                )
            self.file = snapshot
            self._size = len(snapshot.value)
            self._source = None
        else:
            self.file = file
            self._source = source
            self._size = source.size
        try:
            self.upload_id = text_id(response.get("upload_id"))
        except ValidationError as exc:
            raise _invalid_upload_response(self.parent_id, exc) from None
        block = response.get("block_size")
        if (
            not isinstance(block, str)
            or not block.isdecimal()
            or len(block) > 9
            or not 1 <= int(block) <= 200_000_000
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ returned an invalid block size.",
                phase="result_unknown",
                status=502,
            )
        self.block = int(block)
        parts = response.get("parts")
        count = math.ceil(self._size / self.block)
        if not isinstance(parts, list) or not 1 <= count <= 1024 or len(parts) != count:
            raise APIError(
                "invalid_upload_response",
                "QQ returned an incomplete part list.",
                phase="result_unknown",
                status=502,
            )
        base = parts[0].get("index") if isinstance(parts[0], dict) else None
        if type(base) is not int or base not in (0, 1):
            raise APIError(
                "invalid_upload_response",
                "QQ part index must start at 0 or 1.",
                phase="result_unknown",
                status=502,
            )
        for position, part in enumerate(parts):
            actual = min(self.block, self._size - position * self.block)
            if (
                not isinstance(part, dict)
                or type(part.get("index")) is not int
                or part["index"] != base + position
                or part.get("block_size") not in (str(self.block), str(actual))
            ):
                raise APIError(
                    "invalid_upload_response",
                    "QQ part indices or sizes are inconsistent.",
                    phase="result_unknown",
                    status=502,
                )
            try:
                media_url(part.get("presigned_url"), upload=True)
            except ValidationError as exc:
                raise _invalid_upload_response(self.parent_id, exc) from None
        self.parts = tuple(part["presigned_url"] for part in parts)
        self.index_base = base
        config = response.get("upload_config", {})
        if not isinstance(config, dict) or (
            type(config.get("concurrency", 1)) is not int
            or config.get("concurrency", 1) <= 0
        ):
            raise APIError(
                "invalid_upload_response",
                "QQ returned an invalid upload concurrency.",
                phase="result_unknown",
                status=502,
            )
        self.concurrency = min(
            config.get("concurrency", 1),
            self.view.http.transport_config.upload_concurrency,
        )
        self.put_done, self.finish_done = set(), set()
        self._checksums: dict[int, str] = {}
        self._lock = asyncio.Lock()
        self.closed = False

    def _check_part(self, index) -> None:
        self.view.http.check()
        if self.closed:
            raise ValidationError("invalid_part_state", "The upload task is closed.")
        if type(
            index
        ) is not int or not self.index_base <= index < self.index_base + len(
            self.parts
        ):
            raise ValidationError(
                "invalid_part_index", "Use a server-issued upload part index."
            )

    def _offset_size(self, index: int) -> tuple[int, int]:
        position = index - self.index_base
        offset = position * self.block
        return offset, min(self.block, self._size - offset)

    async def _ensure_source(self) -> tuple[MediaInput, UploadSource]:
        file = self.file
        if file is None:
            raise ValidationError("invalid_part_state", "The upload task is closed.")
        if self._source is None:
            source = await _prepare_source(self.view.http, file.value)
            if self.closed:
                raise ValidationError(
                    "invalid_part_state", "The upload task is closed."
                )
            self._source = source
        return file, self._source

    async def _put(self, index: int) -> None:
        self._check_part(index)
        if index in self.put_done:
            raise V2Error(
                "operation_already_attempted", "This part was already uploaded."
            )
        file, source = await self._ensure_source()
        offset, size = self._offset_size(index)
        part = UploadPart(
            source, offset, size, pool=self.view.http._preparations.part_reads
        )
        payload = FilePart(part, file.name, "application/octet-stream").payload()
        try:
            await self.view.http._put_upload_part(
                self.parts[index - self.index_base], payload
            )
            if part.sent != size:
                raise APIError(
                    "upload_failed",
                    "Part upload size mismatch.",
                    phase="result_unknown",
                    status=502,
                )
            self.put_done.add(index)
            self._checksums[index] = part.digest.hexdigest()
        except BaseException:
            self.close()
            raise

    async def put_part(self, index: int) -> None:
        """Upload one part to its presigned URL.

        The PUT sends no QQ credentials or cookies and does not follow redirects.
        """
        async with self._lock:
            await self._put(index)

    async def _finish(self, index: int) -> None:
        self._check_part(index)
        if index not in self.put_done or index in self.finish_done:
            raise ValidationError(
                "invalid_part_state", "A part must be PUT once before confirmation."
            )
        checksum = self._checksums[index]
        _, size = self._offset_size(index)
        try:
            method = (
                self.view.post_group_upload_part_finish
                if self.scene == "group"
                else self.view.post_c2c_upload_part_finish
            )
            await method(
                self.target,
                self.upload_id,
                index,
                str(size),
                checksum,
                operation_id=child_operation_id(self.parent_id, f"finish:{index}"),
            )
            self.finish_done.add(index)
        except BaseException:
            self.close()
            raise

    async def finish_part(self, index: int) -> None:
        """Confirm a successful PUT with its original index, size and MD5 checksum."""
        async with self._lock:
            await self._finish(index)

    async def upload_all(self) -> None:
        """Upload and confirm every part with bounded concurrency."""
        async with self._lock:
            if self.closed:
                raise ValidationError(
                    "invalid_part_state", "The upload task is closed."
                )
            if self.put_done:
                raise ValidationError(
                    "invalid_part_state", "The upload task has already started."
                )
            try:
                await self._ensure_source()
            except BaseException:
                self.close()
                raise
            iterator = iter(range(self.index_base, self.index_base + len(self.parts)))
            workers = min(len(self.parts), self.concurrency)

            async def run() -> None:
                for position in iterator:
                    await self._put(position)
                    await self._finish(position)

            tasks = [asyncio.create_task(run()) for _ in range(workers)]
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                self.close()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise

    async def complete(self, *, srv_send_msg: bool = False) -> FileResponse:
        """Merge all confirmed parts and close the handle even if the request fails.

        Set `srv_send_msg` to ask QQ to send the file immediately.
        """
        async with self._lock:
            if (
                self.closed
                or self.file is None
                or len(self.finish_done) != len(self.parts)
            ):
                raise ValidationError(
                    "invalid_part_state",
                    "All parts must be PUT and confirmed before merge.",
                )
            method = (
                self.view.post_group_file
                if self.scene == "group"
                else self.view.post_c2c_file
            )
            try:
                return await method(
                    self.target,
                    FILE_TYPES[self.file.kind],
                    None,
                    srv_send_msg,
                    file_name=self.file.name,
                    upload_id=self.upload_id,
                    operation_id=child_operation_id(self.parent_id, "files"),
                )
            finally:
                self.close()

    def close(self) -> None:
        """Release the file contents and presigned URLs."""
        self.closed = True
        self.file = None
        self._source = None
        self._checksums.clear()
        self.parts = ()

    async def __aenter__(self: _UploadT) -> _UploadT:
        """Use the upload handle within an async context."""
        return self

    async def __aexit__(self, *args: object) -> None:
        """Release upload resources even if a part failed."""
        self.close()


class NativeMediaMixin(_NativeWrites):
    """Upload media for a group or C2C conversation.

    For direct uploads, supply `file_data` and `file_name`; use a URL or multipart
    upload for files larger than 5 MiB.
    """

    async def _native_file(
        self,
        scene,
        target,
        value,
        url,
        srv_send_msg,
        *,
        file_name=None,
        upload_id=None,
        file_data=None,
        operation_id=None,
    ):
        file_type(value)
        if type(srv_send_msg) is not bool:
            raise ValidationError("invalid_request", "srv_send_msg must be a boolean.")
        supplied = [url not in (None, ""), upload_id is not None, file_data is not None]
        if sum(supplied) != 1:
            raise ValidationError(
                "invalid_request",
                "Supply exactly one of a QQ URL, upload_id, or file_data.",
            )
        if url not in (None, ""):
            media_url(url)
        if upload_id is not None:
            text_id(upload_id)
        if file_data is not None:
            if (
                type(file_data) is not bytes
                or not 1 <= len(file_data) <= MAX_DIRECT_FILE_BYTES
            ):
                raise ValidationError(
                    "invalid_media_input", "file_data must be 1..5242880 bytes."
                )
            if file_name is None:
                raise ValidationError(
                    "invalid_request", "file_data uploads require file_name."
                )
            file_data = base64.b64encode(file_data).decode("ascii")
        if file_name is not None:
            filename(file_name)
        path = (
            ("/v2/groups/" if scene == "group" else "/v2/users/")
            + segment(target)
            + "/files"
        )
        body = fields(
            file_type=value,
            url=url,
            srv_send_msg=srv_send_msg,
            file_name=file_name,
            upload_id=upload_id,
            file_data=file_data,
        )
        if file_data is not None:
            body = _DirectFileBody(body)
        return await self._native_write(
            "POST", path, body, kind="upload_files", operation_id=operation_id
        )

    async def post_group_file(
        self,
        group_openid: str,
        file_type: int,
        url: str | None = None,
        srv_send_msg: bool = False,
        *,
        file_name: str | None = None,
        upload_id: str | None = None,
        file_data: bytes | None = None,
        operation_id: str | None = None,
    ) -> FileResponse:
        """Upload group media using exactly one of `url`, `upload_id` or `file_data`.

        Set `srv_send_msg` only if QQ should send the file immediately.
        """
        return await self._native_file(
            "group",
            group_openid,
            file_type,
            url,
            srv_send_msg,
            file_name=file_name,
            upload_id=upload_id,
            file_data=file_data,
            operation_id=operation_id,
        )

    async def post_c2c_file(
        self,
        openid: str,
        file_type: int,
        url: str | None = None,
        srv_send_msg: bool = False,
        *,
        file_name: str | None = None,
        upload_id: str | None = None,
        file_data: bytes | None = None,
        operation_id: str | None = None,
    ) -> FileResponse:
        """Upload C2C media using exactly one of `url`, `upload_id` or `file_data`.

        Set `srv_send_msg` only if QQ should send the file immediately.
        """
        return await self._native_file(
            "c2c",
            openid,
            file_type,
            url,
            srv_send_msg,
            file_name=file_name,
            upload_id=upload_id,
            file_data=file_data,
            operation_id=operation_id,
        )

    async def _native_prepare(
        self,
        scene,
        target,
        value,
        file_size,
        file_name,
        md5,
        sha1,
        md5_10m,
        *,
        operation_id=None,
    ):
        file_type(value)
        filename(file_name)
        if (
            isinstance(file_size, bool)
            or not isinstance(file_size, (int, str))
            or not str(file_size).isdecimal()
            or not 1 <= int(file_size) <= 200_000_000
        ):
            raise ValidationError(
                "invalid_file_size", "QQ file_size must be 1..200000000 bytes."
            )
        for name, digest, width in (
            ("md5", md5, 32),
            ("sha1", sha1, 40),
            ("md5_10m", md5_10m, 32),
        ):
            if (
                not isinstance(digest, str)
                or len(digest) != width
                or any(c not in "0123456789abcdefABCDEF" for c in digest)
            ):
                raise ValidationError("invalid_hash", f"Invalid {name} checksum.")
        path = (
            ("/v2/groups/" if scene == "group" else "/v2/users/")
            + segment(target)
            + "/upload_prepare"
        )
        body = {
            "file_type": value,
            "file_size": str(file_size),
            "file_name": file_name,
            "md5": md5,
            "sha1": sha1,
            "md5_10m": md5_10m,
        }
        return await self._native_write(
            "POST", path, body, kind="upload_prepare", operation_id=operation_id
        )

    async def post_group_upload_prepare(
        self,
        group_id: str,
        file_type: int,
        file_size: str,
        file_name: str,
        md5: str,
        sha1: str,
        md5_10m: str,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Request presigned upload URLs for a group file.

        Compute `md5_10m` over the first 10,002,432 bytes or the entire file if smaller.
        """
        return await self._native_prepare(
            "group",
            group_id,
            file_type,
            file_size,
            file_name,
            md5,
            sha1,
            md5_10m,
            operation_id=operation_id,
        )

    async def post_c2c_upload_prepare(
        self,
        user_id: str,
        file_type: int,
        file_size: str,
        file_name: str,
        md5: str,
        sha1: str,
        md5_10m: str,
        *,
        operation_id: str | None = None,
    ) -> dict:
        """Request presigned upload URLs for a C2C file.

        Compute `md5_10m` over the first 10,002,432 bytes or the entire file if smaller.
        """
        return await self._native_prepare(
            "c2c",
            user_id,
            file_type,
            file_size,
            file_name,
            md5,
            sha1,
            md5_10m,
            operation_id=operation_id,
        )

    async def _native_part_finish(
        self,
        scene,
        target,
        upload_id,
        part_index,
        block_size,
        md5,
        *,
        operation_id=None,
    ):
        text_id(upload_id)
        if (
            type(part_index) is not int
            or part_index < 0
            or isinstance(block_size, bool)
            or not isinstance(block_size, (int, str))
            or not str(block_size).isdecimal()
            or int(block_size) <= 0
        ):
            raise ValidationError(
                "invalid_part_index",
                "Use a server-issued nonnegative part index and actual byte count.",
            )
        if (
            not isinstance(md5, str)
            or len(md5) != 32
            or any(c not in "0123456789abcdefABCDEF" for c in md5)
        ):
            raise ValidationError("invalid_hash", "Part MD5 is invalid.")
        path = (
            ("/v2/groups/" if scene == "group" else "/v2/users/")
            + segment(target)
            + "/upload_part_finish"
        )
        body = {
            "upload_id": upload_id,
            "part_index": part_index,
            "block_size": str(block_size),
            "md5": md5,
        }
        return await self._native_write(
            "POST", path, body, kind="upload_part_finish", operation_id=operation_id
        )

    async def post_group_upload_part_finish(
        self,
        group_id: str,
        upload_id: str,
        part_index: int,
        block_size: str,
        md5: str,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Confirm a group upload part using its original index and actual byte count."""
        return await self._native_part_finish(
            "group",
            group_id,
            upload_id,
            part_index,
            block_size,
            md5,
            operation_id=operation_id,
        )

    async def post_c2c_upload_part_finish(
        self,
        user_id: str,
        upload_id: str,
        part_index: int,
        block_size: str,
        md5: str,
        *,
        operation_id: str | None = None,
    ) -> dict | None:
        """Confirm a C2C upload part using its original index and actual byte count."""
        return await self._native_part_finish(
            "c2c",
            user_id,
            upload_id,
            part_index,
            block_size,
            md5,
            operation_id=operation_id,
        )

    async def begin_upload(
        self,
        scene: str,
        target: str,
        file: bytes | bytearray | memoryview | Path | MediaInput,
        *,
        kind: str = "image",
        name: str | None = None,
        operation_id: str | None = None,
    ) -> NativeUploadHandle:
        """Prepare a local upload for a group or C2C chat.

        Args:
            scene: Use `group` for a group OpenID or `c2c` for a user OpenID.
            file: Supply bytes, a buffer, a local `Path`, or a non-URL `MediaInput`.
            kind: Choose `image`, `video`, `record` or `file`.
            name: Default to the path basename or `upload` for byte data.
            operation_id: Derive related IDs for preparation, confirmation and merge.

        Returns:
            An upload handle that must be closed or used with `async with`.
        """
        if scene not in {"group", "c2c"}:
            raise ValidationError("invalid_media_input", "Use group or c2c.")
        text_id(target)
        self.http.check()
        if isinstance(file, MediaInput):
            media = file._for_upload()
        elif isinstance(file, (bytes, bytearray, memoryview)):
            media = MediaInput.from_bytes(
                file, kind=kind, name="upload" if name is None else name
            )
        elif isinstance(file, Path):
            media = MediaInput.from_path(file, kind=kind, name=name)
        else:
            raise ValidationError(
                "invalid_media_input",
                "Supply bytes, a buffer, a Path, or a local MediaInput.",
            )
        parent = self._operation_id(operation_id) or uuid4().hex
        source = await _prepare_source(self.http, media.value)
        return await self._begin_prepared(scene, target, media, parent, source)

    async def _begin_prepared(
        self,
        scene: str,
        target: str,
        media: MediaInput,
        parent: str,
        source: UploadSource,
    ) -> NativeUploadHandle:
        prepare = (
            self.post_group_upload_prepare
            if scene == "group"
            else self.post_c2c_upload_prepare
        )
        response = await prepare(
            target,
            FILE_TYPES[media.kind],
            str(source.size),
            media.name,
            source.md5,
            source.sha1,
            source.md5_10m,
            operation_id=child_operation_id(parent, "prepare"),
        )
        return NativeUploadHandle(
            self, scene, target, media, parent, response, source=source
        )
