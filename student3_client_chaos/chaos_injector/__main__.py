"""Drive a running chaos harness (python -m scenarios up) from another terminal.

    python -m chaos_injector rules
    python -m chaos_injector add drop_response --target coordinator --method POST \\
            --path "/api/transactions/*/end" --hold-ms 4000
    python -m chaos_injector add delay --target hotel --path /transactions/prepare --delay-ms 3000
    python -m chaos_injector add crash_after_reply --target hotel \\
            --path /transactions/prepare --restart-after-ms 1500
    python -m chaos_injector remove <rule-id>  |  clear
    python -m chaos_injector trace [--follow] [--clear]
    python -m chaos_injector services
    python -m chaos_injector kill hotel [--restart-after-ms 2000]
    python -m chaos_injector start hotel  |  restart coordinator
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

from .rules import ACTIONS
from .trace import TraceRecord

DEFAULT_CONTROL = "http://127.0.0.1:18199"


def _client(args: argparse.Namespace) -> httpx.Client:
    return httpx.Client(base_url=args.control, timeout=30.0)


def _check(response: httpx.Response) -> object:
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = response.text
        raise SystemExit(f"control API error {response.status_code}: {detail}")
    return response.json()


# which numeric options matter for each action
_RELEVANT = {
    "delay": ("delay_ms",),
    "error": ("status",),
    "drop_request": ("hold_ms",),
    "drop_response": ("hold_ms",),
    "crash_before": ("crash", "restart_after_ms"),
    "crash_after_apply": ("crash", "restart_after_ms"),
    "crash_after_reply": ("crash", "restart_after_ms"),
}


def _show_rule(rule: dict) -> str:
    times = "inf" if rule["times"] is None else rule["times"]
    extra = " ".join(f"{key}={rule[key]}" for key in _RELEVANT.get(rule["action"], ())
                     if rule.get(key) is not None)
    note = f"  # {rule['note']}" if rule.get("note") else ""
    return (f"{rule['id']}  {rule['action']:<18} {rule['target']:<11} {rule['method']:<4} "
            f"{rule['path']:<28} p={rule['probability']} times={times} skip={rule['skip']} "
            f"seen={rule['seen']} fired={rule['fired']}  {extra}{note}")


def cmd_rules(args: argparse.Namespace) -> int:
    with _client(args) as client:
        rules = _check(client.get("/rules"))
    if not rules:
        print("no fault rules installed")
    for rule in rules:
        print(_show_rule(rule))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    body = {"action": args.action, "target": args.target, "method": args.method,
            "path": args.path, "probability": args.probability, "skip": args.skip,
            "times": None if args.times == "inf" else int(args.times)}
    optional = {"delay_ms": args.delay_ms, "hold_ms": args.hold_ms, "status": args.status,
                "crash": args.crash, "restart_after_ms": args.restart_after_ms,
                "note": args.note}
    body.update({key: value for key, value in optional.items() if value is not None})
    with _client(args) as client:
        rule = _check(client.post("/rules", json=body))
    print("added: " + _show_rule(rule))
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    with _client(args) as client:
        _check(client.delete(f"/rules/{args.rule_id}"))
    print(f"removed {args.rule_id}")
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    with _client(args) as client:
        _check(client.delete("/rules"))
    print("all fault rules removed")
    return 0


def _print_records(records: list[dict]) -> int:
    last = 0
    for data in records:
        print(TraceRecord(**data).format(), flush=True)
        last = data["seq"]
    return last


def cmd_trace(args: argparse.Namespace) -> int:
    with _client(args) as client:
        if args.clear:
            _check(client.delete("/trace"))
            print("trace cleared")
            return 0
        last = _print_records(_check(client.get("/trace")))
        while args.follow:
            time.sleep(0.5)
            records = _check(client.get("/trace", params={"since": last}))
            last = _print_records(records) or last
    return 0


def cmd_services(args: argparse.Namespace) -> int:
    with _client(args) as client:
        print(json.dumps(_check(client.get("/services")), indent=2))
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    params = {}
    if args.restart_after_ms is not None:
        params["restart_after_ms"] = args.restart_after_ms
    with _client(args) as client:
        status = _check(client.post(f"/services/{args.service}/{args.command}", params=params))
    print(f"{args.service}: {json.dumps(status)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m chaos_injector", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--control", default=DEFAULT_CONTROL, help="control API base URL")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("rules", help="list installed fault rules").set_defaults(func=cmd_rules)

    add = sub.add_parser("add", help="install a fault rule")
    add.add_argument("action", choices=ACTIONS)
    add.add_argument("--target", default="*", help="coordinator | airline | hotel | *")
    add.add_argument("--method", default="*")
    add.add_argument("--path", default="*", help="glob, e.g. /api/transactions/*/end")
    add.add_argument("--delay-ms", type=int)
    add.add_argument("--hold-ms", type=int)
    add.add_argument("--status", type=int)
    add.add_argument("--crash", help="process to kill (default: the target)")
    add.add_argument("--restart-after-ms", type=int)
    add.add_argument("--skip", type=int, default=0, help="let the first N matches through")
    add.add_argument("--times", default="1", help="how many times to fire; 'inf' = always")
    add.add_argument("--probability", type=float, default=1.0)
    add.add_argument("--note")
    add.set_defaults(func=cmd_add)

    remove = sub.add_parser("remove", help="remove one rule")
    remove.add_argument("rule_id")
    remove.set_defaults(func=cmd_remove)
    sub.add_parser("clear", help="remove all rules").set_defaults(func=cmd_clear)

    trace = sub.add_parser("trace", help="show the 2PC message trace")
    trace.add_argument("--follow", "-f", action="store_true")
    trace.add_argument("--clear", action="store_true")
    trace.set_defaults(func=cmd_trace)

    sub.add_parser("services", help="process status").set_defaults(func=cmd_services)
    for name in ("kill", "start", "restart"):
        p = sub.add_parser(name, help=f"{name} a service process")
        p.add_argument("service", help="coordinator | airline | hotel")
        p.add_argument("--restart-after-ms", type=int)
        p.set_defaults(func=cmd_process)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except httpx.ConnectError:
        print(f"cannot reach the control API at {args.control} - "
              "is 'python -m scenarios up' running?")
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
