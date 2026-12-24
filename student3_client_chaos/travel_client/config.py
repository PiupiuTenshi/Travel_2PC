"""Load a JSON config file and build a BookingClient from it.

String values may contain placeholders such as ``{run_dir}`` or ``{python}``;
``expand`` replaces the ones it knows and leaves everything else untouched.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .adapters import make_coordinator, make_resource_manager
from .booking import BookingClient, FaultHook
from .journal import IdempotencyJournal
from .retry import RetryPolicy

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else PROJECT_ROOT / path
    return json.loads(path.read_text(encoding="utf-8"))


def expand(value: Any, variables: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _PLACEHOLDER.sub(lambda m: variables.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [expand(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, variables) for key, item in value.items()}
    return value


def default_variables(config: dict[str, Any], run_dir: Path,
                      overrides: dict[str, str] | None = None) -> dict[str, str]:
    base = {
        "python": sys.executable,
        "run_dir": str(run_dir),
        "project_root": str(PROJECT_ROOT),
    }
    # defaults may refer to the built-ins, e.g. "sv1_dir": "{project_root}/.."
    variables = {key: expand(str(val), base) for key, val in config.get("defaults", {}).items()}
    variables.update(base)
    variables.update(overrides or {})
    return variables


def build_client(
    config: dict[str, Any],
    journal_path: str | Path,
    *,
    idempotent: bool = True,
    timeout_s: float | None = None,
    policy: RetryPolicy | None = None,
    fault_hook: FaultHook | None = None,
) -> BookingClient:
    client_cfg = config["client"]
    profiles = config.get("api_profiles", {})
    timeout = timeout_s if timeout_s is not None else float(client_cfg["request_timeout_s"])
    rm_profile = profiles.get("resource_manager", "sv2-v1")
    rms = client_cfg["resource_managers"]
    return BookingClient(
        coordinator=make_coordinator(profiles.get("coordinator", "sv1-v1"),
                                     client_cfg["coordinator_url"], timeout),
        airline=make_resource_manager(rm_profile, "airline", rms["airline"], timeout),
        hotel=make_resource_manager(rm_profile, "hotel", rms["hotel"], timeout),
        journal=IdempotencyJournal(journal_path),
        policy=policy or RetryPolicy.from_dict(client_cfg.get("retry", {})),
        idempotent=idempotent,
        fault_hook=fault_hook,
    )
