"""Own the aiohttp server that feeds a Webhook handler."""

from __future__ import annotations

import asyncio
import ssl

from aiohttp import web

from .transport.webhook import Webhook


class _WebhookServer:
    """Serve one Webhook path over aiohttp and clean it up on close."""

    def __init__(self, hook: Webhook) -> None:
        self._hook = hook
        self._runner: web.AppRunner | None = None
        self._lock = asyncio.Lock()
        self._cleanup_task: asyncio.Task[None] | None = None
        self.stopped = asyncio.Event()

    async def start(
        self,
        host: str,
        port: int,
        path: str,
        ssl_context: ssl.SSLContext | None,
    ) -> tuple[str, int]:
        """Bind the callback path and return the address actually bound."""
        _validate(host, port, path)
        async with self._lock:
            if self._runner is not None:
                raise RuntimeError("Webhook server is already started.")
            app = web.Application()
            app.router.add_post(path, self._handle)
            runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
            self._runner = runner
            await runner.setup()
            site = web.TCPSite(runner, host=host, port=port, ssl_context=ssl_context)
            await site.start()
            bound_host, bound_port = runner.addresses[0][:2]
            return str(bound_host), int(bound_port)

    async def close(self) -> None:
        """Stop the server, returning at once from a callback it is serving."""
        if self._in_callback():
            self._cleanup()
            return
        await asyncio.shield(self._cleanup())

    def _in_callback(self) -> bool:
        task = asyncio.current_task()
        return any(flight.task is task for flight in self._hook.in_flight.values())

    def _cleanup(self) -> asyncio.Task[None]:
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(
                self._run_cleanup(), name="qq-v2-webhook-cleanup"
            )
        return self._cleanup_task

    async def _run_cleanup(self) -> None:
        try:
            async with self._lock:
                runner = self._runner
                self._runner = None
                if runner is not None:
                    await runner.cleanup()
        finally:
            self.stopped.set()

    async def _handle(self, request: web.Request) -> web.Response:
        body, status = await self._hook.handle(request)
        return web.json_response(body, status=status)


def _validate(host: str, port: int, path: str) -> None:
    if not isinstance(host, str) or not host.strip():
        raise ValueError("Webhook host must be a non-empty string.")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("Webhook port must be an integer in 0..65535.")
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or any(char in path for char in "?#{}")
    ):
        raise ValueError("Webhook path must be a static absolute path.")
