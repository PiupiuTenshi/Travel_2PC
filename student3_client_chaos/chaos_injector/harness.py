"""The chaos harness: services + proxy + control API in one place.

Used two ways:
  * in-process by the scenario runner (python -m scenarios run ...)
  * as a long-running environment for live demos (python -m scenarios up),
    driven from another terminal with python -m chaos_injector ...
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException

from travel_client.config import PROJECT_ROOT, default_variables, expand

from .processes import ProcessController, ServiceSpec, port_in_use
from .proxy import ChaosProxy, start_server, stop_server
from .rules import FaultRule, RuleEngine
from .trace import Trace


def _resolve(path: str | None) -> Path | None:
    if not path:
        return None
    resolved = Path(path)
    return (resolved if resolved.is_absolute() else PROJECT_ROOT / resolved).resolve()


def _spec(name: str, spec: dict[str, Any]) -> ServiceSpec:
    db_path = _resolve(spec.get("db_path"))
    return ServiceSpec(name=name, command=spec.get("command"), url=spec["url"],
                       health_path=spec.get("health_path", "/health"),
                       cwd=_resolve(spec.get("cwd")) or PROJECT_ROOT,
                       env={k: str(v) for k, v in spec.get("env", {}).items()},
                       db_path=str(db_path) if db_path else None,
                       start_timeout_s=float(spec.get("start_timeout_s", 30)),
                       reset_db=bool(spec.get("reset_db", False)))


class Harness:
    def __init__(self, config: dict[str, Any], run_dir: Path, *,
                 variables: dict[str, str] | None = None,
                 seeds: dict[str, list] | None = None,
                 rng_seed: int | None = None,
                 control_api: bool = False):
        self.config = config
        self.run_dir = run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.variables = default_variables(config, run_dir, variables)
        self.seeds = seeds or {}
        self.engine = RuleEngine(rng_seed)
        self.trace = Trace()
        self.control_api = control_api
        self._restart_tasks: set[asyncio.Task] = set()
        self._control: tuple | None = None

        services = expand(config["services"], self.variables)
        self.specs = {name: _spec(name, spec) for name, spec in services.items()}
        self.controller = ProcessController(self.specs, run_dir / "logs")
        routes = {name: (int(port), self.specs[name].url)
                  for name, port in config["proxy"]["listeners"].items()}
        self.proxy = ChaosProxy(routes, self.engine, self.trace, self.crash)

    def db_path(self, service: str) -> Path | None:
        path = self.specs[service].db_path
        return Path(path) if path else None

    def phase_path(self, action: str) -> str:
        """Only the coordinator-to-RM wire contract differs between profiles."""
        if action not in ("prepare", "commit", "abort"):
            raise ValueError(f"Invalid 2PC action: {action}")
        prefix = {"mock": "/transactions", "real": "/api/2pc"}[self.config["mode"]]
        return f"{prefix}/{action}"

    def busy_ports(self) -> list[str]:
        """Ports this harness must bind but that another process already holds.

        A leftover service from an earlier run would otherwise answer our health
        check and the scenario would silently run against the wrong database.
        """
        wanted = {f"proxy/{name}": port for name, (port, _) in self.proxy.routes.items()}
        if self.control_api:
            wanted["control API"] = int(self.config["proxy"]["control_port"])
        for name, spec in self.specs.items():
            if spec.command:
                url = urlsplit(spec.url)
                wanted[name] = url.port or 80
        return [f"{what} ({port})" for what, port in wanted.items()
                if port_in_use("127.0.0.1", port)]

    async def start(self) -> None:
        busy = self.busy_ports()
        if busy:
            raise RuntimeError("ports already in use: " + ", ".join(busy) + ". A process from "
                               "an earlier run may still be alive; stop it and try again.")
        self._prepare_inventory()
        await self.proxy.start()
        try:
            for name in self.config.get("start_order", list(self.specs)):
                await self.controller.start(name)
            if self.control_api:
                port = int(self.config["proxy"]["control_port"])
                self._control = await start_server(self._control_app(), "127.0.0.1", port)
        except BaseException:
            await self.stop()
            raise

    def _prepare_inventory(self) -> None:
        """Seed new scenario files only. Restarts reuse the same files."""
        from mock_services.seeds import DEFAULT_SEEDS

        if any(spec.reset_db for spec in self.specs.values()):
            raise ValueError("reset_db is unsafe. Use config/merged-chaos.json with fresh run files.")
        schema = self.config.get("rm_schema")
        if self.config.get("mode") == "real" and not schema:
            raise ValueError("Real runs require rm_schema for isolated databases")
        if schema:
            schema = _resolve(expand(schema, self.variables)).read_text(encoding="utf-8")
            if not schema.strip():
                raise ValueError("Empty RM schema")
            for name in ("airline", "hotel"):
                db = self.db_path(name)
                if db != self.run_dir.resolve() / f"{name}.db":
                    raise ValueError(f"{name} database must be inside this run")
                if _resolve(self.specs[name].env.get("TRAVEL_RM_DB")) != db:
                    raise ValueError(f"{name} and checker must use the same database")
            coord_dir = _resolve(self.specs["coordinator"].env.get("Coordinator__DataDirectory"))
            if coord_dir != self.run_dir.resolve() / "coordinator":
                raise ValueError("Coordinator needs a private data directory")
            coord_dir.mkdir(exist_ok=False)

        for name in ("airline", "hotel"):
            rows = self.seeds.get(name, DEFAULT_SEEDS[name])
            if not schema:
                (self.run_dir / f"seed_{name}.json").write_text(json.dumps(rows), encoding="utf-8")
                continue
            db = self.db_path(name)
            db.touch(exist_ok=False)
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.executescript(schema)
                conn.executemany(
                    "INSERT INTO resources(resource_id, resource_name, total_capacity) VALUES (?, ?, ?)",
                    rows,
                )

    async def stop(self) -> None:
        for task in list(self._restart_tasks):
            task.cancel()
        if self._control is not None:
            await stop_server(*self._control)
            self._control = None
        await self.controller.stop_all()
        await self.proxy.stop()

    async def __aenter__(self) -> "Harness":
        await self.start()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.stop()

    # ------------------------------------------------------------- fault actions

    def add_rule(self, **fields) -> FaultRule:
        return self.engine.add(FaultRule(**fields))

    async def crash(self, service: str, restart_after_ms: int | None = None) -> None:
        """Hard-kill a service now; optionally restart it later in the background."""
        await self.controller.kill(service)
        self.trace.event(f"CRASH {service} (process killed)")
        if restart_after_ms is not None:
            task = asyncio.create_task(self._restart_later(service, restart_after_ms / 1000))
            self._restart_tasks.add(task)
            task.add_done_callback(self._restart_tasks.discard)

    async def _restart_later(self, service: str, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        await self.controller.start(service)
        self.trace.event(f"RESTART {service} (recovered from its durable log)")

    async def wait_restarts(self, timeout_s: float = 30.0) -> None:
        if self._restart_tasks:
            await asyncio.wait_for(asyncio.gather(*self._restart_tasks), timeout_s)

    # ------------------------------------------------------------ control API

    def _control_app(self) -> FastAPI:
        app = FastAPI(title="Chaos injector control API")

        @app.get("/rules")
        def list_rules() -> list[dict]:
            return [rule.to_dict() for rule in self.engine.rules()]

        @app.post("/rules")
        def add_rule(body: dict) -> dict:
            try:
                return self.engine.add(FaultRule.from_dict(body)).to_dict()
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        @app.delete("/rules")
        def clear_rules() -> dict:
            self.engine.clear()
            return {"cleared": True}

        @app.delete("/rules/{rule_id}")
        def delete_rule(rule_id: str) -> dict:
            if not self.engine.remove(rule_id):
                raise HTTPException(status_code=404, detail="no such rule")
            return {"deleted": rule_id}

        @app.get("/trace")
        def get_trace(since: int = 0) -> list[dict]:
            return self.trace.to_dicts(since)

        @app.delete("/trace")
        def clear_trace() -> dict:
            self.trace.reset()
            return {"cleared": True}

        @app.get("/services")
        def services() -> dict:
            return self.controller.status()

        @app.post("/services/{name}/{action}")
        async def service_action(name: str, action: str, restart_after_ms: int | None = None):
            if name not in self.specs:
                raise HTTPException(status_code=404, detail="unknown service")
            if action == "kill":
                await self.crash(name, restart_after_ms)
            elif action == "start":
                await self.controller.start(name)
                self.trace.event(f"START {name}")
            elif action == "restart":
                await self.crash(name, restart_after_ms or 0)
            else:
                raise HTTPException(status_code=400, detail="use kill, start or restart")
            return self.controller.status()[name]

        return app
