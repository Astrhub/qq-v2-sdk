import hashlib

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import APIError, Client, MediaInput, ValidationError
from qq_v2_sdk._upload import UploadPart, UploadSource


async def test_path_upload_preserves_unaligned_ranges_and_checksums(tmp_path):
    path = tmp_path / "sample.bin"
    data = bytes(range(251)) * 3000
    path.write_bytes(data)
    source = await UploadSource.prepare(path)
    part = UploadPart(source, 31, 300_003)
    chunks = [chunk async for chunk in part.chunks()]
    assert len(chunks) > 1 and b"".join(chunks) == data[31:300_034]
    assert part.digest.digest() == hashlib.md5(data[31:300_034]).digest()
    path.write_bytes(b"changed")
    with pytest.raises(ValidationError):
        await anext(UploadPart(source, 0, 100).chunks())


async def test_prepare_uses_path_metadata_and_rejects_bad_concurrency(tmp_path):
    received = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        received.append(await request.json())
        part = {"index": 0, "block_size": "3", "presigned_url": "https://example.org"}
        return web.json_response(
            {
                "upload_id": "id",
                "block_size": "3",
                "parts": [part],
                "upload_config": {"concurrency": False},
            }
        )

    path = tmp_path / "sample.bin"
    path.write_bytes(b"abc")
    async with upstream(serve) as base:
        client = Client("app", "fixture-secret")
        client.http._factory = lambda: MappedSession(base)
        async with client:
            with pytest.raises(ValidationError):
                url = MediaInput.from_url("https://qq.com")
                await client.api.begin_upload("group", "g", url)
            file = MediaInput.from_path(path, kind="file")
            with pytest.raises(APIError) as error:
                await client.api.begin_upload("group", "g", file)
            assert error.value.phase == "result_unknown"

    (body,) = received
    assert body["file_name"] == path.name and body["file_size"] == "3"
    assert body["md5_10m"] == body["md5"] == hashlib.md5(b"abc").hexdigest()
    assert body["sha1"] == hashlib.sha1(b"abc").hexdigest()
