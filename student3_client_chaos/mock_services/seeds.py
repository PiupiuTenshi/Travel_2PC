"""Default inventory: the same sample data as Student 2's seed_data.py."""

DEFAULT_SEEDS: dict[str, list[list]] = {
    "airline": [
        ["FL001", "Flight Hanoi - HCMC", 10],
        ["FL002", "Flight HCMC - Da Nang", 8],
        ["FL003", "Flight Da Nang - Hanoi", 12],
    ],
    "hotel": [
        ["ROOM_STANDARD", "Standard Room", 5],
        ["ROOM_DELUXE", "Deluxe Room", 3],
        ["ROOM_SUITE", "Suite Room", 2],
    ],
}
