
import sys
from pathlib import Path

from pydantic import ValidationError

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from common.models import TransactionRequest, ReserveRequest


def expect_invalid(description, model, data):
    try:
        model(**data)
    except ValidationError:
        print(f"PASS: {description}")
    else:
        raise AssertionError(
            f"FAIL: {description} was incorrectly accepted"
        )


def main():
    print("=== STEP 26: REQUEST MODEL TEST ===")

    # CASE 1: Valid transaction request.
    transaction = TransactionRequest(
        transaction_id="TX001"
    )

    assert transaction.transaction_id == "TX001"

    print("PASS: Valid transaction request")
    print("  Data:", transaction.model_dump())

    # CASE 2: Valid airline reservation.
    airline = ReserveRequest(
        transaction_id="TX001",
        resource_id="FL001",
        quantity=3,
    )

    assert airline.quantity == 3

    print("PASS: Valid airline reservation")
    print("  Data:", airline.model_dump())

    # CASE 3: Valid hotel reservation.
    hotel = ReserveRequest(
        transaction_id="TX001",
        resource_id="ROOM_STANDARD",
        quantity=2,
    )

    assert hotel.quantity == 2

    print("PASS: Valid hotel reservation")
    print("  Data:", hotel.model_dump())

    # CASE 4: Empty transaction ID.
    expect_invalid(
        "Reject empty transaction ID",
        TransactionRequest,
        {"transaction_id": ""},
    )

    # CASE 5: Whitespace-only transaction ID.
    expect_invalid(
        "Reject whitespace-only transaction ID",
        TransactionRequest,
        {"transaction_id": "   "},
    )

    valid_data = {
        "transaction_id": "TX001",
        "resource_id": "FL001",
        "quantity": 3,
    }

    # CASE 6: Empty resource ID.
    expect_invalid(
        "Reject empty resource ID",
        ReserveRequest,
        {**valid_data, "resource_id": ""},
    )

    # CASE 7: Zero quantity.
    expect_invalid(
        "Reject zero quantity",
        ReserveRequest,
        {**valid_data, "quantity": 0},
    )

    # CASE 8: Negative quantity.
    expect_invalid(
        "Reject negative quantity",
        ReserveRequest,
        {**valid_data, "quantity": -3},
    )

    # CASE 9: Decimal quantity.
    expect_invalid(
        "Reject decimal quantity",
        ReserveRequest,
        {**valid_data, "quantity": 2.5},
    )

    # CASE 10: String quantity.
    expect_invalid(
        "Reject string quantity",
        ReserveRequest,
        {**valid_data, "quantity": "3"},
    )

    # CASE 11: Missing quantity.
    expect_invalid(
        "Reject missing quantity",
        ReserveRequest,
        {
            "transaction_id": "TX001",
            "resource_id": "FL001",
        },
    )

    # CASE 12: Unexpected field.
    expect_invalid(
        "Reject unexpected field",
        ReserveRequest,
        {**valid_data, "unknown_field": "test"},
    )

    print()
    print("TEST PASSED: All 12 request model cases passed!")


if __name__ == "__main__":
    main()
