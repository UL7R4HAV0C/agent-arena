from typing import Annotated, Literal

from pydantic import BaseModel, Field

Confidence = Literal["low", "medium", "high"]

ConfidenceField = Annotated[
    Confidence,
    Field(description="How confident this value is: low, medium, or high."),
]


class DisclaimerMixin(BaseModel):
    confidence: ConfidenceField
    confidence_note: str = Field(
        description=(
            "Plain-language caveat: this is probabilistic guidance only, "
            "never a factual determination or basis for differential treatment."
        )
    )
