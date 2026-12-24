"""Wire contract of Student 1's ParticipantHttpClient (Sang 99463c0)."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from common.transaction_manager import TransactionManager


class CoordinatorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Match the exact key staged by the client. Never fold case of native IDs.
    transaction_id: str = Field(
        alias="transactionId",
        strict=True,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    )


class VoteResponse(CoordinatorRequest):
    vote: Literal["YES", "NO"]
    status: Literal["PREPARED", "ABORTED", "COMMITTED"]


class DecisionResponse(CoordinatorRequest):
    status: Literal["COMMITTED", "ABORTED"]


def coordinator_router(tm: TransactionManager) -> APIRouter:
    router = APIRouter(prefix="/api/2pc", tags=["Coordinator"])

    def apply(operation, request):
        try:
            result = operation(request.transaction_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        reply = {"transactionId": result["transaction_id"], "status": result["status"]}
        if "vote" in result:
            reply["vote"] = result["vote"]
        return reply

    @router.post("/prepare", response_model=VoteResponse)
    def prepare(request: CoordinatorRequest):
        return apply(tm.vote_prepare, request)

    @router.post("/commit", response_model=DecisionResponse)
    def commit(request: CoordinatorRequest):
        return apply(tm.commit_transaction, request)

    @router.post("/abort", response_model=DecisionResponse)
    def abort(request: CoordinatorRequest):
        return apply(tm.abort_transaction, request)

    return router
