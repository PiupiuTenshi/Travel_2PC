
import sqlite3
from rm_support import isolated_rm
from rm_server import server
from contextlib import closing
from uuid import uuid4

import httpx


def post_request(client, base_url, action, payload):
    response = client.post(
        f"{base_url}/transactions/{action}",
        json=payload,
    )

    response.raise_for_status()

    return response.json()


def get_status(client, base_url, transaction_id):
    response = client.get(
        f"{base_url}/transactions/{transaction_id}"
    )

    if response.status_code == 404:
        return "NOT_FOUND"

    response.raise_for_status()

    return response.json()["status"]


def get_reservations(db_path, transaction_id):
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute(
            """
            SELECT resource_id, quantity, status
            FROM reservations
            WHERE transaction_id = ?
            ORDER BY resource_id
            """,
            (transaction_id,),
        ).fetchall()

    return rows


def main():
    with isolated_rm() as airline, isolated_rm("hotel") as hotel:
        with server(airline) as airline_url, server(hotel) as hotel_url:
            check_isolation(airline_url, hotel_url, airline.db_path, hotel.db_path)


def check_isolation(AIRLINE_URL, HOTEL_URL, AIRLINE_DB, HOTEL_DB):
    print("=== STEP 30: DISTRIBUTED ISOLATION TEST ===")

    # Generate a unique ID for every test execution.
    transaction_id = f"TX_DIST_{uuid4().hex}"

    payload = {
        "transaction_id": transaction_id,
    }

    print("Transaction ID:", transaction_id)
    print()

    with httpx.Client(timeout=10.0, trust_env=False) as client:

        # CASE 1: Both servers are running.
        airline_health = client.get(
            f"{AIRLINE_URL}/health"
        )

        hotel_health = client.get(
            f"{HOTEL_URL}/health"
        )

        airline_health.raise_for_status()
        hotel_health.raise_for_status()

        assert airline_health.json()["service"] == "airline"
        assert hotel_health.json()["service"] == "hotel"
        assert airline_health.json()["status"] == "healthy"
        assert hotel_health.json()["status"] == "healthy"

        print("PASS: Both servers are healthy")

        try:
            # CASE 2: Transaction does not exist.
            assert get_status(
                client, AIRLINE_URL, transaction_id
            ) == "NOT_FOUND"

            assert get_status(
                client, HOTEL_URL, transaction_id
            ) == "NOT_FOUND"

            print("PASS: Transaction initially does not exist")

            # CASE 3: BEGIN on Airline only.
            airline_begin = post_request(
                client, AIRLINE_URL, "begin", payload
            )

            assert airline_begin["status"] == "ACTIVE"
            assert airline_begin["created"] is True

            assert get_status(
                client, HOTEL_URL, transaction_id
            ) == "NOT_FOUND"

            print("PASS: Airline BEGIN does not affect Hotel")

            # CASE 4: BEGIN on Hotel.
            hotel_begin = post_request(
                client, HOTEL_URL, "begin", payload
            )

            assert hotel_begin["status"] == "ACTIVE"
            assert hotel_begin["created"] is True

            print("PASS: Same transaction ID exists independently")

            # CASE 5: Reserve different resources.
            airline_reserve = post_request(
                client,
                AIRLINE_URL,
                "reserve",
                {
                    **payload,
                    "resource_id": "FL002",
                    "quantity": 2,
                },
            )

            hotel_reserve = post_request(
                client,
                HOTEL_URL,
                "reserve",
                {
                    **payload,
                    "resource_id": "ROOM_DELUXE",
                    "quantity": 1,
                },
            )

            assert airline_reserve["status"] == "PENDING"
            assert hotel_reserve["status"] == "PENDING"

            assert get_reservations(
                AIRLINE_DB, transaction_id
            ) == [("FL002", 2, "PENDING")]

            assert get_reservations(
                HOTEL_DB, transaction_id
            ) == [("ROOM_DELUXE", 1, "PENDING")]

            print("PASS: Reservations are stored independently")

            # CASE 6: PREPARE Airline only.
            airline_prepare = post_request(
                client, AIRLINE_URL, "prepare", payload
            )

            assert airline_prepare["vote"] == "YES"
            assert airline_prepare["status"] == "PREPARED"

            assert get_status(
                client, HOTEL_URL, transaction_id
            ) == "ACTIVE"

            print("PASS: Airline PREPARE does not affect Hotel")

            # CASE 7: PREPARE Hotel.
            hotel_prepare = post_request(
                client, HOTEL_URL, "prepare", payload
            )

            assert hotel_prepare["vote"] == "YES"
            assert hotel_prepare["status"] == "PREPARED"

            assert get_status(
                client, AIRLINE_URL, transaction_id
            ) == "PREPARED"

            print("PASS: Both participants are PREPARED")

            # CASE 8: ABORT Airline only.
            airline_abort = post_request(
                client, AIRLINE_URL, "abort", payload
            )

            assert airline_abort["status"] == "ABORTED"

            assert get_status(
                client, HOTEL_URL, transaction_id
            ) == "PREPARED"

            assert get_reservations(
                AIRLINE_DB, transaction_id
            ) == [("FL002", 2, "CANCELLED")]

            assert get_reservations(
                HOTEL_DB, transaction_id
            ) == [("ROOM_DELUXE", 1, "PENDING")]

            print("PASS: Airline ABORT does not affect Hotel")

            # CASE 9: ABORT Hotel.
            hotel_abort = post_request(
                client, HOTEL_URL, "abort", payload
            )

            assert hotel_abort["status"] == "ABORTED"

            print("PASS: Hotel ABORT successful")

            # CASE 10: Verify final database consistency.
            airline_status = get_status(
                client, AIRLINE_URL, transaction_id
            )

            hotel_status = get_status(
                client, HOTEL_URL, transaction_id
            )

            airline_rows = get_reservations(
                AIRLINE_DB, transaction_id
            )

            hotel_rows = get_reservations(
                HOTEL_DB, transaction_id
            )

            assert airline_status == "ABORTED"
            assert hotel_status == "ABORTED"

            assert airline_rows == [
                ("FL002", 2, "CANCELLED")
            ]

            assert hotel_rows == [
                ("ROOM_DELUXE", 1, "CANCELLED")
            ]

            print("PASS: Final database consistency")

            print()
            print("Airline status:", airline_status)
            print("Hotel status:", hotel_status)
            print("Airline reservations:", airline_rows)
            print("Hotel reservations:", hotel_rows)

        finally:
            # The test's final decision is always ABORT.
            # Retry cleanup if an earlier assertion fails.
            for base_url in (AIRLINE_URL, HOTEL_URL):
                try:
                    post_request(
                        client, base_url, "abort", payload
                    )
                except httpx.HTTPError as error:
                    print("Cleanup warning:", error)

    print()
    print(
        "TEST PASSED: All 10 distributed isolation cases passed!"
    )


if __name__ == "__main__":
    main()
