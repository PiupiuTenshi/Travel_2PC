"""Command-line booking client.

    python -m travel_client book --flight FL001 --room ROOM_STANDARD
    python -m travel_client book --key trip-42 ...      # same key again = same booking
    python -m travel_client book --naive ...            # no idempotency (control experiment)
    python -m travel_client load -n 40 -c 10 --flight FL001 --room ROOM_STANDARD
    python -m travel_client journal                     # what the client remembers
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
import uuid

from .config import PROJECT_ROOT, build_client, load_config
from .contracts import BookingResult, IdempotencyConflictError, TripRequest
from .journal import IdempotencyJournal
from .load import run_load

DEFAULT_JOURNAL = PROJECT_ROOT / "runtime" / "client_journal.db"


def _print_booking(booking: BookingResult, verbose: bool) -> None:
    print(f"outcome          : {booking.outcome}")
    print(f"idempotency key  : {booking.idempotency_key}")
    print(f"transaction      : {booking.transaction_id}")
    print(f"coordinator state: {booking.coordinator_state or '-'}")
    print(f"transactions made: {booking.transactions_created}"
          + ("   (answered from the journal)" if booking.from_cache else ""))
    print(f"retries          : {booking.retries}")
    print(f"latency          : {booking.latency_ms:.0f} ms")
    if booking.reason:
        print(f"reason           : {booking.reason}")
    if verbose and booking.events:
        print("events:")
        for event in booking.events:
            print(f"  - {event}")


def _trip(args: argparse.Namespace, customer: str) -> TripRequest:
    return TripRequest(customer, args.flight, args.seats, args.room, args.rooms)


async def cmd_book(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    request = _trip(args, args.customer)
    async with build_client(config, args.journal, idempotent=not args.naive,
                            timeout_s=args.timeout) as client:
        try:
            booking = await client.book_trip(request, idempotency_key=args.key)
        except IdempotencyConflictError as exc:
            print(f"rejected: {exc}")
            return 2
    _print_booking(booking, args.verbose)
    return 0 if str(booking.outcome) != "UNKNOWN" else 1


async def cmd_load(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    run = uuid.uuid4().hex[:6]
    requests = [(f"load-{run}-{i:03d}", _trip(args, f"customer-{i:03d}"))
                for i in range(args.n)]
    async with build_client(config, args.journal, idempotent=not args.naive,
                            timeout_s=args.timeout) as client:
        report = await run_load(client, requests, args.concurrency)
    print(report.format())
    failures = [r for r in report.results if str(r.outcome) != "COMMITTED"]
    if failures and args.verbose:
        print("not committed:")
        for r in failures:
            print(f"  {r.idempotency_key}: {r.outcome} - {r.reason}")
    return 0


def cmd_journal(args: argparse.Namespace) -> int:
    journal = IdempotencyJournal(args.journal)
    attempts = journal.attempts()
    entries = journal.entries()
    if not entries:
        print(f"journal is empty ({args.journal})")
        return 0
    print(f"{'key':<24} {'state':<11} {'outcome':<10} {'transaction':<10} tx-made  updated")
    for e in entries[-args.last:]:
        when = dt.datetime.fromtimestamp(e.updated_at).strftime("%H:%M:%S")
        print(f"{e.idem_key[:24]:<24} {str(e.state):<11} {str(e.outcome or '-'):<10} "
              f"{(e.tx_id or '-')[:8]:<10} {len(attempts.get(e.idem_key, [])):>7}  {when}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m travel_client", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config/mock.json")
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL),
                        help="idempotency journal (SQLite) file")
    sub = parser.add_subparsers(dest="command", required=True)

    def trip_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--flight", default="FL001")
        p.add_argument("--seats", type=int, default=1)
        p.add_argument("--room", default="ROOM_STANDARD")
        p.add_argument("--rooms", type=int, default=1)
        p.add_argument("--naive", action="store_true",
                       help="disable idempotency: restart from BEGIN on any error")
        p.add_argument("--timeout", type=float, default=None, help="per-request timeout (s)")
        p.add_argument("-v", "--verbose", action="store_true")

    book = sub.add_parser("book", help="book one trip")
    trip_options(book)
    book.add_argument("--customer", default="customer-cli")
    book.add_argument("--key", default=None, help="idempotency key (default: a new UUID)")

    load = sub.add_parser("load", help="many concurrent bookings")
    trip_options(load)
    load.add_argument("-n", type=int, default=20, help="number of bookings")
    load.add_argument("-c", "--concurrency", type=int, default=10)

    journal = sub.add_parser("journal", help="show the idempotency journal")
    journal.add_argument("--last", type=int, default=30)

    args = parser.parse_args(argv)
    if args.command == "journal":
        return cmd_journal(args)
    handler = cmd_book if args.command == "book" else cmd_load
    try:
        return asyncio.run(handler(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
