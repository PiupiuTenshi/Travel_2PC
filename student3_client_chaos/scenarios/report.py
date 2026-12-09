"""Turn scenario results into a Markdown report (for humans) and JSON (for tools)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .context import ScenarioResult

MAX_BOOKING_ROWS = 12


def _mark(ok: bool) -> str:
    return "OK  " if ok else "FAIL"


def _cell(text: object) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def format_console(result: ScenarioResult) -> str:
    """Short block printed after each scenario."""
    s = result.scenario
    lines = [f"[{'PASS' if result.passed else 'FAIL'}] {s.id:<4} {s.title}  "
             f"({result.duration_s} s)"]
    for check in result.expectations:
        lines.append(f"      {_mark(check.ok)} {check.name}"
                     + (f"  -- {check.details}" if check.details and not check.ok else ""))
    for check in result.invariants:
        expected_break = check.name in s.expect_violations
        good = check.ok != expected_break
        label = f"invariant {check.name}" + (" (expected to BREAK)" if expected_break else "")
        detail = f"  -- {check.details}" if check.details and (not check.ok) else ""
        lines.append(f"      {_mark(good)} {label}{detail}")
    if not result.settled and result.error is None:
        lines.append("      WARN system did not settle before the timeout")
    if result.error:
        lines.append("      ERROR " + result.error.splitlines()[0])
    lines += [f"      note: {note}" for note in result.notes]
    return "\n".join(lines)


def _bookings_table(result: ScenarioResult) -> list[str]:
    bookings = result.bookings
    if not bookings:
        return ["_(khong co booking)_", ""]
    rows = ["| key | outcome | transaction | coordinator | tx tao | retries | cache | ms | ly do |",
            "|---|---|---|---|---|---|---|---|---|"]
    for b in bookings[:MAX_BOOKING_ROWS]:
        rows.append("| " + " | ".join(_cell(v) for v in (
            b.idempotency_key, b.outcome, (b.transaction_id or "")[:8], b.coordinator_state,
            b.transactions_created, b.retries, "yes" if b.from_cache else "",
            round(b.latency_ms), b.reason)) + " |")
    if len(bookings) > MAX_BOOKING_ROWS:
        rows.append(f"\n_... va {len(bookings) - MAX_BOOKING_ROWS} booking khac_")
    return rows + [""]


def _scenario_markdown(result: ScenarioResult) -> list[str]:
    s = result.scenario
    out = [
        f"## {s.id} - {s.title} - **{'PASS' if result.passed else 'FAIL'}**",
        "",
        f"- **Ly thuyet:** {s.theory}",
        f"- **Kich ban:** {s.story}",
        f"- **Ky vong:** {s.expected}",
        f"- **Thoi gian:** {result.duration_s} s; he thong on dinh: "
        f"{'co' if result.settled else 'KHONG'}",
        f"- **Thu muc chay:** `{result.run_dir}`",
        "",
    ]
    if result.error:
        out += ["### Loi", "", "```", result.error.rstrip(), "```", ""]
    if result.notes:
        out += ["### Ghi chu", ""] + [f"- {note}" for note in result.notes] + [""]
    out += ["### Booking", ""] + _bookings_table(result)
    if result.expectations:
        out += ["### Kiem tra rieng cua kich ban", ""]
        out += [f"- {_mark(c.ok).strip()} {c.name}" + (f" - `{c.details}`" if c.details else "")
                for c in result.expectations]
        out.append("")
    if result.invariants:
        out += ["### Bat bien he thong", ""]
        for c in result.invariants:
            expected_break = c.name in s.expect_violations
            verdict = "OK" if c.ok != expected_break else "FAIL"
            note = " (kich ban nay CO Y lam vi pham)" if expected_break else ""
            status = "dung" if c.ok else "VI PHAM"
            out.append(f"- {verdict} `{c.name}`: {status}{note}"
                       + (f" - {c.details}" if c.details else ""))
        out.append("")
    if result.coordinator_logs:
        out += ["### Log cua Coordinator", ""]
        for tx, rows in result.coordinator_logs.items():
            out += [f"`{tx}`", "", "```"] + rows + ["```", ""]
    if result.trace:
        out += ["### Trace thong diep (qua chaos proxy)", "", "```", result.trace, "```", ""]
    return out


def to_markdown(results: list[ScenarioResult], config_name: str) -> str:
    passed = sum(r.passed for r in results)
    lines = [
        "# Bao cao kich ban loi - Travel 2PC (Student 3)",
        "",
        f"- Thoi diem: {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- Cau hinh: `{config_name}`",
        f"- Ket qua: **{passed}/{len(results)} PASS**",
        "",
        "| Kich ban | Ten | Ket qua | Thoi gian (s) |",
        "|---|---|---|---|",
    ]
    lines += [f"| {r.scenario.id} | {_cell(r.scenario.title)} | "
              f"{'PASS' if r.passed else '**FAIL**'} | {r.duration_s} |" for r in results]
    lines.append("")
    for result in results:
        lines += _scenario_markdown(result)
    return "\n".join(lines)


def to_json(results: list[ScenarioResult]) -> list[dict]:
    return [{
        "id": r.scenario.id,
        "title": r.scenario.title,
        "passed": r.passed,
        "error": r.error,
        "duration_s": r.duration_s,
        "settled": r.settled,
        "notes": r.notes,
        "expect_violations": sorted(r.scenario.expect_violations),
        "expectations": [vars(c) for c in r.expectations],
        "invariants": [vars(c) for c in r.invariants],
        "bookings": [b.to_dict() for b in r.bookings],
        "coordinator_logs": r.coordinator_logs,
        "run_dir": r.run_dir,
    } for r in results]


def write_report(results: list[ScenarioResult], report_dir: Path, config_name: str) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown = report_dir / "report.md"
    markdown.write_text(to_markdown(results, config_name), encoding="utf-8")
    (report_dir / "results.json").write_text(
        json.dumps(to_json(results), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return markdown
