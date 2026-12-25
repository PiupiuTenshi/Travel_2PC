"""Scenario runner.

    python -m scenarios list
    python -m scenarios run all                 # every scenario, Markdown report at the end
    python -m scenarios run S3 S3b --config config/mock.json
    python -m scenarios up                      # keep services + proxy running for a live demo
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from chaos_injector.harness import Harness
from travel_client.config import PROJECT_ROOT, load_config

from .catalog import BY_ID, SCENARIOS
from .context import ScenarioResult, run_scenario
from .report import format_console, write_report

RUNTIME = PROJECT_ROOT / "runtime"


def _select(ids: list[str]) -> list:
    if not ids or [i.lower() for i in ids] == ["all"]:
        return list(SCENARIOS)
    unknown = [i for i in ids if i.upper() not in BY_ID]
    if unknown:
        raise SystemExit(f"unknown scenario(s): {', '.join(unknown)}; "
                         f"choose from {', '.join(BY_ID)}")
    return [BY_ID[i.upper()] for i in ids]


def cmd_list(_: argparse.Namespace) -> int:
    for s in SCENARIOS:
        print(f"{s.id:<4} {s.title}")
        print(f"     ly thuyet: {s.theory}")
    return 0


async def _run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    selected = _select(args.ids)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    runs_root = RUNTIME / "runs" / stamp
    results: list[ScenarioResult] = []
    print(f"config: {args.config}   runs: {runs_root}")
    for round_no in range(1, args.repeat + 1):
        for scenario in selected:
            root = runs_root if args.repeat == 1 else runs_root / f"round{round_no}"
            print(f"\n>>> {scenario.id}: {scenario.title}", flush=True)
            result = await run_scenario(scenario, config, root)
            results.append(result)
            print(format_console(result), flush=True)
            if args.verbose and result.trace:
                print(result.trace)
    report = write_report(results, RUNTIME / "reports" / stamp, str(args.config))
    passed = sum(r.passed for r in results)
    print(f"\n{passed}/{len(results)} PASS   report: {report}")
    return 0 if passed == len(results) else 1


async def _up(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    run_dir = RUNTIME / "live" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if args.direct:
        if config.get("mode") != "real":
            raise SystemExit("--direct requires the real services")
        services = config["services"]
        config["proxy"]["listeners"] = {}
        config["client"]["coordinator_url"] = services["coordinator"]["url"]
        for rm in ("airline", "hotel"):
            url = services[rm]["url"]
            config["client"]["resource_managers"][rm] = url
            services["coordinator"]["env"]["Participants__" + rm.capitalize()] = url + "/"
    harness = Harness(config, run_dir, control_api=not args.direct)
    marker = run_dir / "running"
    await harness.start()
    try:
        client = config["client"]
        marker.touch(exist_ok=False)
        print("Moi truong demo dang chay (Ctrl+C de dung):")
        print(f"  coordinator   : {client['coordinator_url']}")
        for name, url in client["resource_managers"].items():
            print(f"  {name:<10}   : {url}")
        if not args.direct:
            print(f"  control API             : http://127.0.0.1:{config['proxy']['control_port']}")
        print(f"  thu muc chay            : {run_dir}")
        print(f"  client journal          : {run_dir / 'client_journal.db'}", flush=True)
        while not (run_dir / "stop.request").exists():
            await asyncio.sleep(0.3)
    finally:
        await harness.stop()
        marker.unlink(missing_ok=True)
        print("da dung tat ca dich vu")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m scenarios", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list the scenarios")
    run = sub.add_parser("run", help="run scenarios and write a report")
    run.add_argument("ids", nargs="*", help="scenario ids, or 'all' (default)")
    run.add_argument("--config", default="config/mock.json")
    run.add_argument("--repeat", type=int, default=1, help="run the selection N times")
    run.add_argument("-v", "--verbose", action="store_true", help="print the message trace")
    up = sub.add_parser("up", help="start services + chaos proxy + control API and wait")
    up.add_argument("--direct", action="store_true", help="bypass proxy and control API")
    up.add_argument("--config", default="config/mock.json")
    args = parser.parse_args(argv)
    if args.command == "run" and args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.command == "list":
        return cmd_list(args)
    try:
        return asyncio.run(_run(args) if args.command == "run" else _up(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
