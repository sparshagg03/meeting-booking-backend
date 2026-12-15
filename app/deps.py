"""Shared singletons and the self-exclusion rule.

Singletons are created lazily so tests can swap them with `app.dependency_overrides`.
"""

from functools import lru_cache

from fastapi import Depends

from app.auth import current_user
from app.calendar_svc import CalendarService
from app.db import BookingsRepo, ExecutivesRepo
from app.errors import ApiError
from app.matcher import Matcher
from app.schemas import Executive, User


@lru_cache
def get_exec_repo() -> ExecutivesRepo:
    return ExecutivesRepo()


@lru_cache
def get_bookings_repo() -> BookingsRepo:
    return BookingsRepo()


@lru_cache
def get_calendar() -> CalendarService:
    return CalendarService()


@lru_cache
def get_matcher() -> Matcher:
    return Matcher(stored_embeddings=get_exec_repo().embeddings)


def is_self(user: User, e: Executive) -> bool:
    return user.email.strip().lower() == e.email.strip().lower()


def visible_executives(
    user: User = Depends(current_user), repo: ExecutivesRepo = Depends(get_exec_repo)
) -> list[Executive]:
    """Every active executive except the caller. Applied before any matching."""
    return [e for e in repo.list_active() if not is_self(user, e)]


def bookable_executive(
    executive_id: str, user: User = Depends(current_user), repo: ExecutivesRepo = Depends(get_exec_repo)
) -> Executive:
    """Resolve an executive id from the path; the caller can never target themselves."""
    e = repo.get(executive_id)
    if e is None:
        raise ApiError(404, "executive_not_found", f"No active executive with id {executive_id}")
    if is_self(user, e):
        raise ApiError(403, "cannot_book_self", "You cannot book a meeting with yourself")
    return e
