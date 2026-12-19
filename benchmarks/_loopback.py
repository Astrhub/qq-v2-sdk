"""Route synthetic API traffic exclusively to a loopback server."""

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

ALLOWED = {"api.bot.qq.com", "q.qq.com"}


class MappedSession:
    """Route fixed QQ URLs to the loopback server and reject anything else."""

    def __init__(self, base: str):
        self.base = base
        self.inner = aiohttp.ClientSession()

    @property
    def closed(self) -> bool:
        return self.inner.closed

    def request(self, method: str, url: str, **kwargs):
        parsed = urlsplit(url)
        if not (
            parsed.scheme == "https"
            and parsed.hostname in ALLOWED
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
        ):
            raise ValueError(f"unexpected URL: {url}")
        kwargs["allow_redirects"] = False
        target = self.base + parsed.path + (f"?{parsed.query}" if parsed.query else "")
        return self.inner.request(method, target, **kwargs)

    async def close(self) -> None:
        await self.inner.close()


@asynccontextmanager
async def upstream(handler):
    app = web.Application(client_max_size=9 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    try:
        await site.start()
        port = runner.addresses[0][1]
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()
