"""Fault-injecting HTTP reverse proxy.

One listener per service. Every caller is configured to reach a service through
its listener (the client for all three services, the coordinator for the two
RMs), so the proxy sees every protocol message and can delay, drop, fail or
crash on any one of them. Nobody's code has to change: only their URLs.

    client --> [proxy:coordinator] --> coordinator --> [proxy:airline] --> airline
      |                                            --> [proxy:hotel]   --> hotel
      +--> [proxy:airline], [proxy:hotel]   (begin / reserve)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable

import httpx
import uvicorn
from starlette.requests import Request
from starlette.responses import Response

from .rules import FaultRule, RuleEngine
from .trace import Trace, summarize_reply

CrashHandler = Callable[[str, int | None], Awaitable[None]]

_SKIP_REQUEST_HEADERS = {"host", "content-length", "connection", "keep-alive",
                         "transfer-encoding", "accept-encoding"}


class QuietServer(uvicorn.Server):
    """uvicorn server that leaves signal handling to the host program, so several
    servers can share one event loop."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


async def start_server(app, host: str, port: int) -> tuple[QuietServer, asyncio.Task]:
    server = QuietServer(uvicorn.Config(app, host=host, port=port, log_level="warning",
                                        access_log=False, lifespan="off"))
    task = asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            return server, task
        if task.done():
            task.result()  # raises the startup error (e.g. port in use)
        await asyncio.sleep(0.02)
    raise RuntimeError(f"server on port {port} did not start")


async def stop_server(server: QuietServer, task: asyncio.Task) -> None:
    server.should_exit = True
    with contextlib.suppress(Exception):
        await asyncio.wait_for(task, timeout=5)


def _summary(path: str, reply: httpx.Response) -> str:
    return summarize_reply(path, reply.status_code, reply.content)


def _json(status: int, detail: str) -> Response:
    return Response(json.dumps({"detail": detail}), status_code=status,
                    media_type="application/json")


class ChaosProxy:
    def __init__(self, routes: dict[str, tuple[int, str]], engine: RuleEngine, trace: Trace,
                 crash_handler: CrashHandler | None = None, host: str = "127.0.0.1"):
        """routes: listener name -> (listen port, upstream base URL)."""
        self.routes = routes
        self.engine = engine
        self.trace = trace
        self.crash_handler = crash_handler
        self.host = host
        self._servers: list[tuple[QuietServer, asyncio.Task]] = []
        self._client: httpx.AsyncClient | None = None
        self._in_flight = 0
        self._idle = asyncio.Event()
        self._idle.set()

    @property
    def in_flight(self) -> int:
        return self._in_flight

    async def wait_idle(self, timeout_s: float = 30.0) -> bool:
        """Wait until no message is inside the proxy (delayed or held ones included)."""
        try:
            await asyncio.wait_for(self._idle.wait(), timeout_s)
            return True
        except TimeoutError:
            return False

    async def start(self) -> None:
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0))
        for name, (port, upstream) in self.routes.items():
            self._servers.append(await start_server(self._make_app(name, upstream.rstrip("/")),
                                                    self.host, port))

    async def stop(self) -> None:
        for server, task in self._servers:
            await stop_server(server, task)
        self._servers.clear()
        if self._client is not None:
            await self._client.aclose()

    def _make_app(self, target: str, upstream: str):
        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            self._in_flight += 1
            self._idle.clear()
            try:
                request = Request(scope, receive)
                body = await request.body()
                response = await self._handle(target, upstream, request, body)
                await response(scope, receive, send)
            finally:
                self._in_flight -= 1
                if self._in_flight == 0:
                    self._idle.set()
        return app

    async def _handle(self, target: str, upstream: str, request: Request,
                      body: bytes) -> Response:
        method, path = request.method, request.url.path
        rule = self.engine.pick(target, method, path)
        record = self.trace.begin(target, method, path, body,
                                  rule.describe() if rule else None)
        started = time.monotonic()
        action = rule.action if rule else None

        def done(status: int | None, payload: bytes, override: str | None = None) -> None:
            self.trace.finish(record, path, status, payload, started, override)

        if action == "delay":
            await asyncio.sleep(rule.delay_ms / 1000)
        elif action == "error":
            done(rule.status, b"", f"{rule.status} (injected)")
            return _json(rule.status, f"chaos: injected HTTP {rule.status}")
        elif action == "drop_request":
            done(None, b"", "lost (request dropped)")
            await asyncio.sleep(rule.hold_ms / 1000)
            return _json(504, "chaos: request dropped")
        elif action == "crash_before":
            await self._crash(rule)
            done(None, b"", f"lost ({rule.crash} crashed before delivery)")
            return _json(502, "chaos: crashed before delivery")

        try:
            upstream_reply = await self._forward(upstream, request, body)
        except httpx.ConnectError:
            done(None, b"", f"{target} unreachable")
            return _json(502, f"proxy: {target} unreachable")
        except httpx.HTTPError as exc:
            done(None, b"", f"{target} failed: {type(exc).__name__}")
            return _json(504, f"proxy: {target} did not answer")

        if action == "drop_response":
            done(upstream_reply.status_code, upstream_reply.content,
                 f"applied, reply lost (was {_summary(path, upstream_reply)})")
            await asyncio.sleep(rule.hold_ms / 1000)
            return _json(504, "chaos: response dropped")
        if action == "crash_after_apply":
            await self._crash(rule)
            done(upstream_reply.status_code, upstream_reply.content,
                 f"applied, then {rule.crash} crashed (reply lost)")
            return _json(502, "chaos: crashed after applying")
        if action == "crash_after_reply":
            await self._crash(rule)

        if await request.is_disconnected():
            # the caller timed out while the message was on its way; it still arrived, late
            done(upstream_reply.status_code, upstream_reply.content,
                 f"{_summary(path, upstream_reply)} (arrived LATE, caller had given up)")
        else:
            done(upstream_reply.status_code, upstream_reply.content)
        headers = {}
        if "content-type" in upstream_reply.headers:
            headers["content-type"] = upstream_reply.headers["content-type"]
        return Response(upstream_reply.content, status_code=upstream_reply.status_code,
                        headers=headers)

    async def _forward(self, upstream: str, request: Request, body: bytes) -> httpx.Response:
        assert self._client is not None
        url = upstream + request.url.path
        if request.url.query:
            url += "?" + request.url.query
        headers = {k: v for k, v in request.headers.items()
                   if k.lower() not in _SKIP_REQUEST_HEADERS}
        return await self._client.request(request.method, url, content=body, headers=headers)

    async def _crash(self, rule: FaultRule) -> None:
        if self.crash_handler is None or rule.crash is None:
            self.trace.event(f"(crash of {rule.crash} requested, but no process controller)")
            return
        await self.crash_handler(rule.crash, rule.restart_after_ms)
