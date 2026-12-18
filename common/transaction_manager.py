
import sqlite3
from pathlib import Path
from contextlib import contextmanager, closing


class TransactionManager:
    """
    Manages local SQLite access for a Resource Manager.

    Each Resource Manager uses its own database.
    """

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

        if not self.db_path.is_file():
            raise FileNotFoundError(
                f"Database not found: {self.db_path}"
            )

    
    @contextmanager
    def get_connection(self):
        """
        Open a SQLite connection and always close it.

        Commit on success, rollback on error.
        """
        with closing(
            sqlite3.connect(
                self.db_path,
                timeout=10.0,
            )
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")

            with conn:
                yield conn


    def get_transaction(self, transaction_id: str):
        """
        Read a transaction from the local database.

        Returns None if the transaction does not exist.
        """
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT
                    transaction_id,
                    status,
                    created_at,
                    updated_at
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            return dict(row) if row else None

    def list_transactions(self, status: str | None = None):
        """
        Read all local transactions or filter by status.
        """

        valid_statuses = {
            "ACTIVE",
            "PREPARED",
            "COMMITTED",
            "ABORTED",
        }

        if status is not None and status not in valid_statuses:
            raise ValueError(f"Invalid transaction status: {status}")

        query = """
            SELECT
                transaction_id,
                status,
                created_at,
                updated_at
            FROM transactions
        """

        params = ()

        if status is not None:
            query += " WHERE status = ?"
            params = (status,)

        query += " ORDER BY created_at, transaction_id"

        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()

            return [dict(row) for row in rows]
    
    def begin_transaction(self, transaction_id: str):
        """
        Create a new local transaction with ACTIVE status.

        Repeated requests with the same transaction_id are
        idempotent: they return the existing transaction.
        """
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        with self.get_connection() as conn:
            # Acquire SQLite's writer lock before checking.
            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            if existing is not None:
                return {
                    "transaction_id": transaction_id,
                    "status": existing["status"],
                    "created": False,
                }

            conn.execute(
                """
                INSERT INTO transactions (
                    transaction_id,
                    status
                )
                VALUES (?, 'ACTIVE')
                """,
                (transaction_id,),
            )

            conn.commit()

            return {
                "transaction_id": transaction_id,
                "status": "ACTIVE",
                "created": True,
            }

    def reserve_resource(
        self,
        transaction_id: str,
        resource_id: str,
        quantity: int,
    ):
        """
        Create a durable PENDING reservation.

        Capacity check and reservation insertion are
        protected by one SQLite write transaction.
        """
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        if not resource_id or not resource_id.strip():
            raise ValueError("resource_id cannot be empty")

        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity must be a positive integer")

        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            transaction = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            if transaction is None:
                raise ValueError("Transaction does not exist")

            if transaction["status"] != "ACTIVE":
                raise ValueError(
                    "Transaction is not ACTIVE"
                )

            # Check whether this request was already applied.
            existing = conn.execute(
                """
                SELECT reservation_id, quantity, status
                FROM reservations
                WHERE transaction_id = ?
                  AND resource_id = ?
                """,
                (transaction_id, resource_id),
            ).fetchone()

            if existing is not None:
                if (
                    existing["quantity"] == quantity
                    and existing["status"] == "PENDING"
                ):
                    return {
                        "reservation_id": existing["reservation_id"],
                        "transaction_id": transaction_id,
                        "resource_id": resource_id,
                        "quantity": quantity,
                        "status": "PENDING",
                        "created": False,
                    }

                raise ValueError(
                    "Conflicting reservation already exists"
                )

            resource = conn.execute(
                """
                SELECT total_capacity
                FROM resources
                WHERE resource_id = ?
                """,
                (resource_id,),
            ).fetchone()

            if resource is None:
                raise ValueError("Resource does not exist")

            reserved = conn.execute(
                """
                SELECT COALESCE(SUM(quantity), 0)
                FROM reservations
                WHERE resource_id = ?
                  AND status IN ('PENDING', 'CONFIRMED')
                """,
                (resource_id,),
            ).fetchone()[0]

            available = resource["total_capacity"] - reserved

            if quantity > available:
                raise ValueError(
                    f"Insufficient capacity: "
                    f"requested={quantity}, available={available}"
                )

            # Deterministic ID for safe retries.
            reservation_id = (
                f"{transaction_id}:{resource_id}"
            )

            conn.execute(
                """
                INSERT INTO reservations (
                    reservation_id,
                    transaction_id,
                    resource_id,
                    quantity,
                    status
                )
                VALUES (?, ?, ?, ?, 'PENDING')
                """,
                (
                    reservation_id,
                    transaction_id,
                    resource_id,
                    quantity,
                ),
            )

            conn.commit()

            return {
                "reservation_id": reservation_id,
                "transaction_id": transaction_id,
                "resource_id": resource_id,
                "quantity": quantity,
                "status": "PENDING",
                "created": True,
            }
    
    def prepare_transaction(self, transaction_id: str):
        """
        Persist the PREPARED state for a local transaction.

        A successful PREPARE means the participant is
        ready to follow the Coordinator's final decision.
        """
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            transaction = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            if transaction is None:
                raise ValueError("Transaction does not exist")

            current_status = transaction["status"]

            # Repeated PREPARE is safe.
            if current_status == "PREPARED":
                return {
                    "transaction_id": transaction_id,
                    "status": "PREPARED",
                    "vote": "YES",
                    "already_prepared": True,
                }

            # Finalized transactions cannot be prepared again.
            if current_status in ("COMMITTED", "ABORTED"):
                raise ValueError(
                    f"Cannot PREPARE a {current_status} transaction"
                )

            if current_status != "ACTIVE":
                raise ValueError(
                    f"Invalid transaction state: {current_status}"
                )

            # Require at least one pending reservation.
            reservation_count = conn.execute(
                """
                SELECT COUNT(*)
                FROM reservations
                WHERE transaction_id = ?
                  AND status = 'PENDING'
                """,
                (transaction_id,),
            ).fetchone()[0]

            if reservation_count == 0:
                raise ValueError(
                    "Cannot PREPARE without a PENDING reservation"
                )

            # Persist PREPARED before returning YES.
            conn.execute(
                """
                UPDATE transactions
                SET status = 'PREPARED',
                    updated_at = CURRENT_TIMESTAMP
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            )

            conn.commit()

            return {
                "transaction_id": transaction_id,
                "status": "PREPARED",
                "vote": "YES",
                "already_prepared": False,
            }
    
    def commit_transaction(self, transaction_id: str):
        """
        Commit a prepared local transaction.

        Transaction status and reservation status
        are updated atomically in SQLite.
        """
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            transaction = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            if transaction is None:
                raise ValueError("Transaction does not exist")

            current_status = transaction["status"]

            # Repeated COMMIT requests are safe.
            if current_status == "COMMITTED":
                return {
                    "transaction_id": transaction_id,
                    "status": "COMMITTED",
                    "already_committed": True,
                }

            # Only PREPARED transactions can be committed.
            if current_status != "PREPARED":
                raise ValueError(
                    f"Cannot COMMIT a {current_status} transaction"
                )

            # Confirm all pending reservations.
            cursor = conn.execute(
                """
                UPDATE reservations
                SET status = 'CONFIRMED'
                WHERE transaction_id = ?
                  AND status = 'PENDING'
                """,
                (transaction_id,),
            )

            confirmed_count = cursor.rowcount

            if confirmed_count == 0:
                raise ValueError(
                    "No PENDING reservations to confirm"
                )

            # Update transaction status.
            conn.execute(
                """
                UPDATE transactions
                SET status = 'COMMITTED',
                    updated_at = CURRENT_TIMESTAMP
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            )

            # Persist both changes atomically.
            conn.commit()

            return {
                "transaction_id": transaction_id,
                "status": "COMMITTED",
                "confirmed_reservations": confirmed_count,
                "already_committed": False,
            }
    
    def abort_transaction(self, transaction_id: str):
        """
        Abort a local transaction and release
        all pending reservations atomically.
        """
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            transaction = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            # Record ABORT even if the transaction
            # has not arrived at this participant yet.
            if transaction is None:
                conn.execute(
                    """
                    INSERT INTO transactions (
                        transaction_id,
                        status
                    )
                    VALUES (?, 'ABORTED')
                    """,
                    (transaction_id,),
                )

                conn.commit()

                return {
                    "transaction_id": transaction_id,
                    "status": "ABORTED",
                    "cancelled_reservations": 0,
                    "already_aborted": False,
                }

            current_status = transaction["status"]

            # Repeated ABORT requests are safe.
            if current_status == "ABORTED":
                return {
                    "transaction_id": transaction_id,
                    "status": "ABORTED",
                    "already_aborted": True,
                }

            # A committed transaction cannot be aborted.
            if current_status == "COMMITTED":
                raise ValueError(
                    "Cannot ABORT a COMMITTED transaction"
                )

            if current_status not in ("ACTIVE", "PREPARED"):
                raise ValueError(
                    f"Invalid transaction state: {current_status}"
                )

            # Cancel all pending reservations.
            cursor = conn.execute(
                """
                UPDATE reservations
                SET status = 'CANCELLED'
                WHERE transaction_id = ?
                  AND status = 'PENDING'
                """,
                (transaction_id,),
            )

            cancelled_count = cursor.rowcount

            # Persist the final transaction state.
            conn.execute(
                """
                UPDATE transactions
                SET status = 'ABORTED',
                    updated_at = CURRENT_TIMESTAMP
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            )

            conn.commit()

            return {
                "transaction_id": transaction_id,
                "status": "ABORTED",
                "cancelled_reservations": cancelled_count,
                "already_aborted": False,
            }
    def vote_prepare(self, transaction_id: str):
        if not transaction_id or not transaction_id.strip():
            raise ValueError("transaction_id cannot be empty")

        with self.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            transaction = conn.execute(
                """
                SELECT status
                FROM transactions
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            ).fetchone()

            # Case 1: Unknown transaction
            if transaction is None:
                conn.execute(
                    """
                    INSERT INTO transactions (transaction_id, status)
                    VALUES (?, 'ABORTED')
                    """,
                    (transaction_id,),
                )

                conn.commit()

                return {
                    "transaction_id": transaction_id,
                    "status": "ABORTED",
                    "vote": "NO",
                    "reason": "Transaction does not exist",
                    "already_aborted": False,
                }

            current_status = transaction["status"]

            # Case 2: Already prepared
            if current_status == "PREPARED":
                return {
                    "transaction_id": transaction_id,
                    "status": "PREPARED",
                    "vote": "YES",
                    "already_prepared": True,
                }

            # Case 3: Already aborted
            if current_status == "ABORTED":
                return {
                    "transaction_id": transaction_id,
                    "status": "ABORTED",
                    "vote": "NO",
                    "reason": "Transaction already aborted",
                    "already_aborted": True,
                }

            # Case 4: Already committed
            if current_status == "COMMITTED":
                return {
                    "transaction_id": transaction_id,
                    "status": "COMMITTED",
                    "vote": "YES",
                    "already_committed": True,
                }

            if current_status != "ACTIVE":
                raise ValueError(
                    f"Invalid transaction state: {current_status}"
                )

            reservation_count = conn.execute(
                """
                SELECT COUNT(*)
                FROM reservations
                WHERE transaction_id = ?
                  AND status = 'PENDING'
                """,
                (transaction_id,),
            ).fetchone()[0]

            # Case 5: Vote NO
            if reservation_count == 0:
                conn.execute(
                    """
                    UPDATE transactions
                    SET status = 'ABORTED',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE transaction_id = ?
                    """,
                    (transaction_id,),
                )

                conn.commit()

                return {
                    "transaction_id": transaction_id,
                    "status": "ABORTED",
                    "vote": "NO",
                    "reason": "No PENDING reservation",
                    "already_aborted": False,
                }

            # Case 6: Vote YES
            conn.execute(
                """
                UPDATE transactions
                SET status = 'PREPARED',
                    updated_at = CURRENT_TIMESTAMP
                WHERE transaction_id = ?
                """,
                (transaction_id,),
            )

            conn.commit()

            return {
                "transaction_id": transaction_id,
                "status": "PREPARED",
                "vote": "YES",
                "already_prepared": False,
            }
    def list_resources_with_availability(self):
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                WITH resource_usage AS (
                    SELECT
                        r.resource_id,
                        r.resource_name,
                        r.total_capacity,
                        SUM(
                            CASE
                                WHEN rs.status = 'PENDING'
                                THEN rs.quantity
                                ELSE 0
                            END
                        ) AS pending_capacity,
                        SUM(
                            CASE
                                WHEN rs.status = 'CONFIRMED'
                                THEN rs.quantity
                                ELSE 0
                            END
                        ) AS confirmed_capacity
                    FROM resources AS r
                    LEFT JOIN reservations AS rs
                        ON r.resource_id = rs.resource_id
                    GROUP BY
                        r.resource_id,
                        r.resource_name,
                        r.total_capacity
                )
                SELECT
                    resource_id,
                    resource_name,
                    total_capacity,
                    pending_capacity,
                    confirmed_capacity,
                    total_capacity
                        - pending_capacity
                        - confirmed_capacity AS available_capacity
                FROM resource_usage
                ORDER BY resource_id
                """
            ).fetchall()

            return [dict(row) for row in rows]