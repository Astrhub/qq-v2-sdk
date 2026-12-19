import asyncio
import hashlib
import threading
from io import BytesIO

import pytest
from aiohttp import web
from test_transport_http import MappedSession, upstream

from qq_v2_sdk import (
    QQAPI,
    APIError,
    Client,
    HTTPTransport,
    MediaInput,
    MediaUpload,
    NativeUploadHandle,
    RobotKey,
    TransportConfig,
    TransportIdentity,
    V2Error,
    ValidationError,
)
from qq_v2_sdk._media_cache import MediaCache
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
            with pytest.raises(APIError):
                await client.api.begin_upload("group", "g", path, name="upload")
            assert error.value.phase == "result_unknown"

    body, named = received
    assert named["file_name"] == "upload"
    assert body["file_name"] == path.name and body["file_size"] == "3"
    assert body["md5_10m"] == body["md5"] == hashlib.md5(b"abc").hexdigest()
    assert body["sha1"] == hashlib.sha1(b"abc").hexdigest()


async def test_media_replies_keep_upload_on_uncertain_send():
    calls = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        calls.append((request.path, await request.json()))
        if request.path.endswith("/files"):
            return web.json_response({"file_info": "ref", "ttl": 60, "extra": [1]})
        if request.path.startswith("/v2/users/"):
            return web.Response(status=503)
        return web.json_response({"id": "sent", "extra": [2]})

    async with upstream(serve) as base:
        client = Client("app", "fixture-secret")
        client.http._factory = lambda: MappedSession(base)
        async with client:
            file = MediaInput.from_bytes(b"abc", name="a.png")
            api = client.api
            with pytest.raises(ValidationError):
                await api.send_group_media("g", file, msg_id="m", event_id="event")
            sent = await api.send_group_media("g", file, msg_id="m")
            assert sent.raw["extra"] == (2,) and sent.upload.raw["extra"] == (1,)
            with pytest.raises(APIError) as error:
                await api.send_c2c_media("u", file, msg_id="m")
            assert error.value.phase == "result_unknown"
            assert error.value.upload.file_info == "ref"
            assert "upload" not in error.value.as_dict()

    assert [path for path, _ in calls] == [
        "/v2/groups/g/files",
        "/v2/groups/g/messages",
        "/v2/users/u/files",
        "/v2/users/u/messages",
    ]
    assert calls[0][1]["srv_send_msg"] is False
    assert calls[0][1]["file_data"] == "YWJj"
    for index, (_, body) in enumerate(calls[1::2], 1):
        assert body == {
            "msg_type": 7,
            "media": {"file_info": "ref"},
            "msg_id": "m",
            "msg_seq": index,
        }


async def test_cached_upload_is_shared_but_sends_are_independent():
    started, release = asyncio.Event(), asyncio.Event()
    uploads, messages = [], []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        body = await request.json()
        if request.path.endswith("/files"):
            uploads.append(request.path)
            started.set()
            await release.wait()
            return web.json_response({"file_info": request.path, "ttl": 0})
        messages.append(body)
        return web.json_response({"id": str(len(messages))})

    config = TransportConfig(media_cache_capacity=2)
    async with upstream(serve) as base:
        client = Client("app", "fixture-secret", transport_config=config)
        client.http._factory = lambda: MappedSession(base)
        async with client:
            api = client.api
            file = MediaInput.from_url("https://example.org/a.png")
            first = asyncio.create_task(api.send_group_media("x", file, msg_id="m"))
            await asyncio.wait_for(started.wait(), 2)
            view = api.with_options(operation_id="next")
            second = asyncio.create_task(view.send_group_media("x", file, msg_id="m"))
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            release.set()
            sent = await second
            again = await api.send_group_media("x", file, msg_id="m")
            direct = await api.send_c2c_media("x", file, msg_id="m")

    assert uploads == ["/v2/groups/x/files", "/v2/users/x/files"]
    assert [body["msg_seq"] for body in messages] == [1, 2, 3]
    assert sent.upload is again.upload and sent.id != again.id
    assert sent.upload.file_info != direct.upload.file_info


async def test_close_cancels_pending_file_preparation(tmp_path):
    path = tmp_path / "sample.bin"
    with path.open("wb") as stream:
        stream.truncate(8 * 1024 * 1024)
    client = Client("app", "fixture-secret")
    async with client:
        upload = asyncio.create_task(client.api.begin_upload("group", "g", path))
        await asyncio.sleep(0)
        await client.close()
        assert upload.cancelled()


@pytest.mark.parametrize("other_key", [False, True])
async def test_failed_upload_releases_slot_before_waiters_resume(other_key):
    cache = MediaCache(1, 1, lambda: 0.0)
    key = (RobotKey("app"), "group", "g", "image", "pic.png", "one")
    next_key = (*key[:-1], "two") if other_key else key
    failing = asyncio.Event()
    receipt = MediaUpload(file_info="ok", ttl=0, raw={})

    async def fail():
        failing.set()
        raise RuntimeError("upload failed")

    async def retry():
        await failing.wait()
        return await cache.get(next_key, lambda: asyncio.sleep(0, result=receipt))

    result, first, second = await asyncio.gather(
        retry(), cache.get(key, fail), cache.get(key, fail), return_exceptions=True
    )
    assert result.receipt is receipt
    assert isinstance(first, RuntimeError) and second is first


async def test_upload_ttl_starts_before_waiters_resume():
    now = [0.0]
    cache = MediaCache(1, 1, lambda: now[0])
    key = (RobotKey("app"), "group", "g", "image", "pic.png", "one")

    async def upload():
        asyncio.get_running_loop().call_soon(now.__setitem__, 0, 5.0)
        return MediaUpload(file_info="ok", ttl=5, raw={})

    original = await cache.get(key, upload)
    assert (await cache.get(key, upload)).receipt is not original.receipt


@pytest.mark.parametrize(
    "receipt",
    [
        {"ttl": 10},
        {"file_info": "", "ttl": 10},
        {"file_info": "ref"},
        {"file_info": "ref", "ttl": True},
        {"file_info": "ref", "ttl": -1},
        {"file_info": "ref", "ttl": "10"},
    ],
)
async def test_bad_file_receipt_never_sends_or_enters_cache(receipt):
    paths = []

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        paths.append(request.path)
        return web.json_response(receipt)

    async with upstream(serve) as base:
        config = TransportConfig(media_cache_capacity=1)
        client = Client("app", "fixture-secret", transport_config=config)
        client.http._factory = lambda: MappedSession(base)
        async with client:
            file = MediaInput.from_bytes(b"abc")
            for _ in range(2):
                with pytest.raises(APIError) as error:
                    await client.api.send_c2c_media(
                        "u", file, msg_id="m", operation_id="job"
                    )
                exc = error.value
                assert (exc.code, exc.status) == ("invalid_upload_response", 502)
                assert (exc.phase, exc.operation_id) == ("result_unknown", "job:files")
            assert len(client.api.reply_sequencer) == 0
    assert paths == ["/v2/users/u/files"] * 2


async def test_file_preparation_bounds_and_shares_reads(tmp_path, monkeypatch):
    path = tmp_path / "sample.bin"
    path.write_bytes(b"first")
    reads = []
    original = type(path).open

    def counted(file, *args, **kwargs):
        if file == path:
            reads.append(file)
        return original(file, *args, **kwargs)

    monkeypatch.setattr(type(path), "open", counted)
    config = TransportConfig(upload_concurrency=1, max_concurrency=1, max_pending=2)
    async with Client("app", "fixture-secret", transport_config=config) as client:
        pool = client.http._preparations
        a, b, rejected = await asyncio.gather(
            pool.prepare(path),
            pool.prepare(path),
            pool.prepare(tmp_path / "missing"),
            return_exceptions=True,
        )
        assert isinstance(rejected, V2Error) and rejected.code == "media_busy"
        assert rejected.phase == "not_sent"
        assert a is b and reads == [path]
        path.write_bytes(b"second version")
        assert (await pool.prepare(path)).md5 != a.md5


async def test_expired_cached_media_is_not_sent_after_reservation():
    now = [0.0]
    requests = []

    class DelayedStore:
        async def reserve(self, robot, msg_id, *, msg_seq):
            now[0] += 5
            return 1

    async def serve(request):
        if request.path == "/app/getAppAccessToken":
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        if request.path.endswith("/files"):
            requests.append("upload")
            return web.json_response({"file_info": "ref", "ttl": 5})
        requests.append("message")
        return web.json_response({"id": "sent"})

    async with upstream(serve) as base:
        http = HTTPTransport(
            TransportIdentity(RobotKey("app")),
            "fixture-secret",
            clock=lambda: now[0],
            session_factory=lambda: MappedSession(base),
            transport_config=TransportConfig(media_cache_capacity=1),
        )
        api = QQAPI(http, reply_sequencer=DelayedStore())
        file = MediaInput.from_url("https://example.org/a.png")
        try:
            sent = await api.send_group_media("g", file)
            with pytest.raises(V2Error) as error:
                await api.send_group_media("g", file, msg_id="m")
            assert (error.value.code, error.value.phase) == (
                "media_expired",
                "not_sent",
            )
            assert error.value.upload is sent.upload
            await api.send_group_media("g", file)
        finally:
            await http.close()
    assert requests == ["upload", "message", "upload", "message"]


async def test_manual_handle_snapshots_mutable_buffers_before_checking_parts():
    part = {"index": 1, "block_size": "3", "presigned_url": "https://example.org/p"}
    response = {"upload_id": "u", "block_size": "3", "parts": [part]}
    async with Client("app", "fixture-secret") as client:
        for data in (b"", bytearray(), memoryview(b"")):
            with pytest.raises(ValidationError) as error:
                NativeUploadHandle(
                    client.api, "group", "g", MediaInput("file", data), "job", {}
                )
            assert error.value.code == "invalid_media_input"
            assert error.value.phase == "not_sent"

        original = bytearray(b"abc")
        file = MediaInput("file", memoryview(original).toreadonly())
        async with NativeUploadHandle(
            client.api, "group", "g", file, "job", response
        ) as handle:
            original[:] = b"xyz"
            assert handle.file.value == b"abc"


async def test_media_rejects_streams_before_admission(monkeypatch):
    stream = BytesIO(b"abc")
    file = MediaInput("file", stream).validate()
    async with Client("app", "fixture-secret") as client:
        monkeypatch.setattr(client.http._preparations, "_limit", 0)
        with pytest.raises(ValidationError) as error:
            await client.api.send_group_media("g", file, msg_id="m")
        assert error.value.code == "invalid_media_input"
        assert not stream.closed and stream.tell() == 0
        assert not client.api.reply_sequencer


async def test_shared_upload_observes_close_before_cleanup():
    started, release = asyncio.Event(), asyncio.Event()

    async def token_provider(*, rejected=None):
        started.set()
        await release.wait()
        return "fixture"

    http = HTTPTransport(
        TransportIdentity(RobotKey("app")),
        "fixture-secret",
        token_provider=token_provider,
        transport_config=TransportConfig(media_cache_capacity=1),
    )
    api = QQAPI(http)
    file = MediaInput.from_url("https://example.org/a.png")
    jobs = [
        asyncio.create_task(api.send_group_media("g", file, operation_id=key))
        for key in ("first", "second")
    ]
    try:
        await asyncio.wait_for(started.wait(), 2)
        # Queue the upload ahead of cleanup so it sees the closed transport first.
        release.set()
        await http.close()
        first, second = await asyncio.gather(*jobs, return_exceptions=True)
        assert first is not second
        for exc, key in ((first, "first"), (second, "second")):
            assert isinstance(exc, V2Error)
            assert (exc.code, exc.status) == ("stale_generation", 409)
            assert (exc.operation_id, exc.phase) == (key, "not_sent")
    finally:
        await http.close()


async def test_transport_close_is_not_a_caller_cancellation():
    started, release = asyncio.Event(), asyncio.Event()
    uploads = []

    async def serve(request):
        if request.path.endswith("/getAppAccessToken"):
            return web.json_response({"access_token": "fixture", "expires_in": 7200})
        await request.read()
        uploads.append(request.path)
        started.set()
        await release.wait()
        return web.json_response({"file_info": "unused", "ttl": 60})

    config = TransportConfig(media_cache_capacity=1)
    async with upstream(serve) as base:
        client = Client("app", "fixture-secret", transport_config=config)
        client.http._factory = lambda: MappedSession(base)
        async with client:
            file = MediaInput.from_url("https://example.org/a.png")
            jobs = [
                asyncio.create_task(
                    client.api.send_group_media("g", file, operation_id=k)
                )
                for k in ("first", "second", "third")
            ]
            try:
                await asyncio.wait_for(started.wait(), 2)
                jobs[0].cancel()
                await client.http.close()
                with pytest.raises(asyncio.CancelledError):
                    await jobs[0]
                for task, key in zip(jobs[1:], ("second", "third"), strict=True):
                    with pytest.raises(V2Error) as error:
                        await task
                    exc = error.value
                    assert (exc.code, exc.status) == ("stale_generation", 409)
                    assert exc.operation_id == key and exc.phase == "result_unknown"
            finally:
                release.set()
    assert uploads == ["/v2/groups/g/files"]


@pytest.mark.parametrize("cancel_first", [False, True])
async def test_prepare_cancellation_preserves_shared_reader_and_slot(
    tmp_path, monkeypatch, cancel_first
):
    first = tmp_path / "first.bin"
    second = tmp_path / "second.bin"
    first_data, second_data = b"first payload", b"second payload"
    first.write_bytes(first_data)
    second.write_bytes(second_data)
    loop = asyncio.get_running_loop()
    started, second_open = asyncio.Event(), asyncio.Event()
    release = threading.Event()
    opened = []
    original = type(first).open

    def open_file(file, *args, **kwargs):
        if file not in (first, second):
            return original(file, *args, **kwargs)
        opened.append(file)
        if len(opened) == 1:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
        else:
            loop.call_soon_threadsafe(second_open.set)
        return original(file, *args, **kwargs)

    monkeypatch.setattr(type(first), "open", open_file)
    config = TransportConfig(upload_concurrency=1)
    async with Client("app", "fixture-secret", transport_config=config) as client:
        pool = client.http._preparations
        first_task = asyncio.create_task(pool.prepare(first))
        try:
            await asyncio.wait_for(started.wait(), 2)
            if cancel_first:
                second_task = asyncio.create_task(pool.prepare(second))
                first_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(first_task, 2)
                with pytest.raises(asyncio.TimeoutError):
                    await asyncio.wait_for(second_open.wait(), 0.1)
                release.set()
                prepared = await asyncio.wait_for(second_task, 2)
                assert prepared.md5 == hashlib.md5(second_data).hexdigest()
            else:
                second_task = asyncio.create_task(pool.prepare(first))
                with pytest.raises(asyncio.TimeoutError):
                    await asyncio.wait_for(second_open.wait(), 0.1)
                release.set()
                first_source, second_source = await asyncio.wait_for(
                    asyncio.gather(first_task, second_task), 2
                )
                assert first_source is second_source
                assert first_source.md5 == hashlib.md5(first_data).hexdigest()
        finally:
            release.set()
    assert opened == ([first, second] if cancel_first else [first])
