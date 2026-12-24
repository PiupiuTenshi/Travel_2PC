"""Start, crash and restart the services as real OS processes.

A crash is a hard kill of the whole process tree (TerminateProcess on Windows,
SIGKILL on Linux/macOS): no shutdown hooks run, so only what the service had
already written to disk survives. That is the crash-recovery failure model of
Lecture 05 (slide 19).
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx


@dataclass
class ServiceSpec:
    """A service the harness talks to. Without a command it is *external*: started
    by someone else, so the harness only health-checks it and cannot crash it."""
    name: str
    command: list[str] | None
    url: str
    health_path: str = "/health"
    cwd: Path | None = None
    env: dict[str, str] = field(default_factory=dict)
    db_path: str | None = None
    start_timeout_s: float = 30.0
    reset_db: bool = False      # wipe + seed db_path before the first start (RMs only)


class ProcessController:
    def __init__(self, specs: dict[str, ServiceSpec], log_dir: Path):
        self.specs = specs
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._procs: dict[str, subprocess.Popen] = {}
        self.events: list[tuple[float, str, str]] = []

    def _event(self, name: str, what: str) -> None:
        self.events.append((time.time(), name, what))

    def is_managed(self, name: str) -> bool:
        return bool(self.specs[name].command)

    def is_running(self, name: str) -> bool:
        proc = self._procs.get(name)
        return proc is not None and proc.poll() is None

    def status(self) -> dict[str, dict]:
        return {name: {"running": self.is_running(name) if self.is_managed(name) else None,
                       "managed": self.is_managed(name),
                       "pid": self._procs[name].pid if name in self._procs else None,
                       "url": spec.url}
                for name, spec in self.specs.items()}

    def log_path(self, name: str) -> Path:
        return self.log_dir / f"{name}.log"

    async def start(self, name: str, timeout_s: float | None = None) -> None:
        timeout_s = timeout_s or self.specs[name].start_timeout_s
        if not self.is_managed(name):
            await self._wait_healthy(name, None, timeout_s)
            return
        if self.is_running(name):
            return
        spec = self.specs[name]
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", **spec.env}
        log_file = open(self.log_path(name), "ab")
        log_file.write(f"\n===== start {time.strftime('%H:%M:%S')} =====\n".encode())
        log_file.flush()
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(spec.command, cwd=spec.cwd, env=env, stdout=log_file,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
        finally:
            log_file.close()  # the child keeps its own handle
        self._procs[name] = proc
        self._event(name, "start")
        await self._wait_healthy(name, proc, timeout_s)

    async def _wait_healthy(self, name: str, proc: subprocess.Popen | None,
                            timeout_s: float) -> None:
        spec = self.specs[name]
        deadline = time.monotonic() + timeout_s
        async with httpx.AsyncClient(timeout=1.0) as client:
            while time.monotonic() < deadline:
                if proc is not None and proc.poll() is not None:
                    raise RuntimeError(f"{name} exited with code {proc.returncode}; "
                                       f"last log lines:\n{self.tail(name)}")
                try:
                    response = await client.get(spec.url.rstrip("/") + spec.health_path)
                    if response.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
        where = f"log:\n{self.tail(name)}" if proc is not None else \
            f"it is an external service - start it yourself at {spec.url}"
        raise RuntimeError(f"{name} not healthy after {timeout_s}s; {where}")

    async def kill(self, name: str) -> None:
        if not self.is_managed(name):
            raise RuntimeError(f"{name} is an external service (no 'command' in the config); "
                               "the harness cannot crash it")
        proc = self._procs.get(name)
        if proc is None or proc.poll() is not None:
            return
        if sys.platform == "win32":
            await asyncio.to_thread(subprocess.run,
                                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                    capture_output=True)
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        await asyncio.to_thread(proc.wait, 10)
        self._event(name, "kill")

    async def restart(self, name: str, delay_s: float = 0.0) -> None:
        await self.kill(name)
        if delay_s > 0:
            await asyncio.sleep(delay_s)
        await self.start(name)

    async def stop_all(self) -> None:
        for name in reversed(list(self._procs)):
            await self.kill(name)

    def tail(self, name: str, lines: int = 15) -> str:
        path = self.log_path(name)
        if not path.exists():
            return "(no log)"
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(text[-lines:])


def port_in_use(host: str, port: int) -> bool:
    """True if something already listens on host:port.

    Plain bind test. On Windows SO_REUSEADDR would let us bind *over* a live
    listener, so it is only set on other platforms (where it just ignores
    TIME_WAIT leftovers of a previous run).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False
