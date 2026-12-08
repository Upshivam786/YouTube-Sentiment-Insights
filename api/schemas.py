from pydantic import BaseModel, Field, field_validator


class PredictionRequest(BaseModel):
    text: str = Field(
        ...,
        min_length=1,
        description="YouTube comment for sentiment prediction"
    )

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Comment cannot contain only whitespace.")

        return value


class PredictionResponse(BaseModel):
    text: str
    sentiment: str
    sentiment_label: int
    model_name: str
    model_version: str
