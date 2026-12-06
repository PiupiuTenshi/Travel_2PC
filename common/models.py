
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)


# Non-empty string without surrounding whitespace.
NonEmptyString = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        strict=True,
    ),
]


class TransactionRequest(BaseModel):
    """
    Request model for BEGIN, PREPARE, COMMIT and ABORT.
    """

    model_config = ConfigDict(extra="forbid")

    transaction_id: NonEmptyString


class ReserveRequest(TransactionRequest):
    """
    Request model for reserving flights or hotel rooms.
    """

    resource_id: NonEmptyString

    quantity: int = Field(
        ...,
        gt=0,
        strict=True,
        description="Number of resources to reserve",
    )
