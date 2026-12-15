"""Shared models. These are the API contract with the frontend (see API.md)."""

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]
NO_MATCH_MESSAGE = "No Executives for the specified topic but here is a list of all"


class Executive(BaseModel):
    """An executive as stored in DynamoDB (internal; includes calendarId)."""

    executiveId: str
    name: str
    email: str
    title: str
    bio: str = ""
    topics: list[str] = Field(default_factory=list)
    calendarId: str
    timezone: str = "Asia/Kolkata"
    workStart: str = "09:00"
    workEnd: str = "18:00"
    active: bool = True

    def profile_text(self) -> str:
        return f"{self.title}. Areas: {', '.join(self.topics)}. {self.bio}"


class ExecutiveOut(BaseModel):
    """What the frontend sees. No email or calendarId."""

    id: str
    name: str
    title: str
    bio: str
    topics: list[str]
    timezone: str
    relevance: float | None = None
    reason: str | None = None

    @classmethod
    def from_exec(cls, e: Executive, relevance: float | None = None, reason: str | None = None):
        return cls(
            id=e.executiveId,
            name=e.name,
            title=e.title,
            bio=e.bio,
            topics=e.topics,
            timezone=e.timezone,
            relevance=relevance,
            reason=reason,
        )


class Match(BaseModel):
    executiveId: str
    relevance: float
    reason: str


class SearchRequest(BaseModel):
    topic: Topic


class SearchResponse(BaseModel):
    matched: bool
    message: str | None = None
    method: str  # "llm" | "embedding" | "llm-only" | "none"
    executives: list[ExecutiveOut]


class Slot(BaseModel):
    startUtc: datetime
    endUtc: datetime
    startLocal: datetime
    endLocal: datetime


class DatesResponse(BaseModel):
    executiveId: str
    timezone: str
    durationMinutes: int
    dates: list[date]


class SlotsResponse(BaseModel):
    executiveId: str
    date: date
    timezone: str
    durationMinutes: int
    slots: list[Slot]


class BookingRequest(BaseModel):
    executiveId: str
    start: datetime  # must be timezone-aware; UTC recommended
    durationMinutes: int = Field(default=30, ge=15, le=120)
    topic: Topic
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class BookingOut(BaseModel):
    bookingId: str
    executiveId: str
    executiveName: str | None = None
    topic: str
    notes: str = ""
    startUtc: datetime
    endUtc: datetime
    htmlLink: str | None = None
    createdAt: datetime


class User(BaseModel):
    sub: str
    email: str
    name: str | None = None
