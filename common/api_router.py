
from fastapi import APIRouter, HTTPException
from typing import Literal
from common.models import (
    TransactionRequest,
    ReserveRequest,
)

from common.transaction_manager import TransactionManager


def create_transaction_router(
    transaction_manager: TransactionManager,
    service_name: str,
) -> APIRouter:

    router = APIRouter(
        prefix="/transactions",
        tags=["Transactions"],
    )

    tm = transaction_manager

    # BEGIN
    @router.post("/begin")
    def begin_transaction(request: TransactionRequest):
        try:
            result = tm.begin_transaction(
                request.transaction_id
            )

            return {
                "service": service_name,
                **result,
            }

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            ) from error

    # RESERVE
    @router.post("/reserve")
    def reserve_resource(request: ReserveRequest):
        try:
            result = tm.reserve_resource(
                request.transaction_id,
                request.resource_id,
                request.quantity,
            )

            return {
                "service": service_name,
                **result,
            }

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            ) from error

    # PREPARE
    @router.post("/prepare")
    def prepare_transaction(request: TransactionRequest):
        try:
            result = tm.vote_prepare(request.transaction_id)

            return {
                "service": service_name,
                **result,
            }

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            ) from error

    # COMMIT
    @router.post("/commit")
    def commit_transaction(request: TransactionRequest):
        try:
            result = tm.commit_transaction(
                request.transaction_id
            )

            return {
                "service": service_name,
                **result,
            }

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            ) from error

    # ABORT
    @router.post("/abort")
    def abort_transaction(request: TransactionRequest):
        try:
            result = tm.abort_transaction(
                request.transaction_id
            )

            return {
                "service": service_name,
                **result,
            }

        except ValueError as error:
            raise HTTPException(
                status_code=409,
                detail=str(error),
            ) from error

    # LIST TRANSACTIONS
    @router.get("")
    def list_transactions(
        status: Literal[
            "ACTIVE",
            "PREPARED",
            "COMMITTED",
            "ABORTED",
        ] | None = None
    ):
        transactions = tm.list_transactions(status)

        return {
            "service": service_name,
            "transactions": transactions,
            "count": len(transactions),
        }

    # GET TRANSACTION STATUS
    @router.get("/{transaction_id}")
    def get_transaction(transaction_id: str):
        transaction = tm.get_transaction(
            transaction_id
        )

        if transaction is None:
            raise HTTPException(
                status_code=404,
                detail="Transaction does not exist",
            )

        return {
            "service": service_name,
            **transaction,
        }

    return router
