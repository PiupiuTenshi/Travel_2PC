"""Uvicorn subprocess for isolated HTTP tests. The OS allocates the port."""
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from subprocess import Popen

import httpx

from rm_support import ROOT


@contextmanager
def server(tm, *, lose_ack=None):
    path = tm.db_path
    ready = path.with_suffix(".port")
    ready.unlink(missing_ok=True)
    process = Popen(
        [sys.executable, __file__, str(path), lose_ack or ""], cwd=ROOT,
    )
    try:
        deadline = time.monotonic() + 20
        with httpx.Client(trust_env=False, timeout=0.5) as client:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Server exited with code {process.returncode}")
                if ready.exists():
                    url = "http://127.0.0.1:" + ready.read_text()
                    try:
                        response = client.get(url + "/health")
                        if response.status_code == 200 and response.json()["service"] == path.stem:
                            break
                    except httpx.RequestError:
                        pass
                time.sleep(0.05)
            else:
                raise TimeoutError("RM startup timed out")
        yield url
        if lose_ack:
            assert process.wait(timeout=5) == 96, "missing post-commit crash"
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


if __name__ == "__main__":
    import os
    import uvicorn
    from common.application import create_app

    path = Path(sys.argv[1])
    app = create_app(path.stem, path)

    if sys.argv[2]:
        @app.middleware("http")
        async def drop_ack(request, call_next):
            response = await call_next(request)
            if request.url.path == sys.argv[2] and response.status_code == 200:
                os._exit(96)  # after local commit, before sending any response
            return response

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port_file = path.with_suffix(".port")
        temp = path.with_suffix(".new")
        temp.write_text(str(sock.getsockname()[1]))
        temp.replace(port_file)
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])
