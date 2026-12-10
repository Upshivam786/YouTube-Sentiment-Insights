from typing import Literal, Optional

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


# --- /analyze-video -------------------------------------------------------

VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"

SentimentName = Literal["Positive", "Negative", "Neutral"]
CommentSentiment = Literal["Positive", "Negative", "Neutral", "unscored"]


class AnalyzeVideoRequest(BaseModel):
    video_id: str = Field(
        ...,
        pattern=VIDEO_ID_PATTERN,
        description="11-character YouTube video ID",
        examples=["dQw4w9WgXcQ"],
    )
    order: Literal["relevance", "time"] = Field(
        "relevance",
        description="Comment ordering used when fetching from YouTube",
    )


class SentimentSummary(BaseModel):
    counts: dict[SentimentName, int]
    percentages: dict[SentimentName, float] = Field(
        description="Share of scored comments, in percent"
    )
    scored_comments: int
    unscored_comments: int = Field(
        description="Comments that were empty after preprocessing"
    )
    net_score: float = Field(
        description="(Positive - Negative) / scored comments * 100, in [-100, 100]"
    )


class TrendPoint(BaseModel):
    period: str
    total: int
    counts: dict[SentimentName, int]
    net_score: float


class SentimentTrends(BaseModel):
    granularity: Literal["day", "month"]
    points: list[TrendPoint]


class TopComment(BaseModel):
    comment_id: str
    text: str
    like_count: int
    reply_count: int
    published_at: Optional[str] = None
    sentiment: CommentSentiment


class EngagementMetrics(BaseModel):
    total_likes: int
    total_replies: int
    avg_likes_per_comment: float
    avg_replies_per_comment: float
    comments_with_replies: int


class AnalyzeVideoResponse(BaseModel):
    video_id: str
    order: Literal["relevance", "time"]
    status: Literal["ok", "comments_disabled"]
    cached: bool = False
    model_name: str
    model_version: Optional[str] = None
    total_comments: int = 0
    comment_cap: int
    truncated: bool = Field(
        False, description="True if more comments existed beyond the cap"
    )
    sentiment: Optional[SentimentSummary] = None
    trends: Optional[SentimentTrends] = None
    top_comments: list[TopComment] = Field(default_factory=list)
    engagement: Optional[EngagementMetrics] = None
