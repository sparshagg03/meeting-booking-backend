"""DynamoDB access. Credentials come from the default chain (aws login)."""

import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, TokenRetrievalError

from app.config import get_settings
from app.errors import ApiError
from app.schemas import Executive

log = logging.getLogger("booking.db")

_EXPIRED_CODES = {
    "ExpiredToken",
    "ExpiredTokenException",
    "UnrecognizedClientException",
    "InvalidClientTokenId",
}
AWS_SESSION_EXPIRED = ApiError(503, "aws_session_expired", "AWS session expired: run `aws login` and retry")


@lru_cache
def _session() -> boto3.Session:
    """One session per process: botocore refreshes aws-login credentials itself."""
    s = get_settings()
    return boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region)


@lru_cache
def _sts():
    return _session().client("sts")


def check_account() -> str:
    """Return the caller ARN; raise if credentials point at the wrong AWS account."""
    ident = _sts().get_caller_identity()
    expected = get_settings().expected_aws_account
    if ident["Account"] != expected:
        raise RuntimeError(f"AWS account is {ident['Account']}, expected {expected}. Check your profile.")
    return ident["Arn"]


def aws_call(fn, *args, **kwargs):
    """Run a boto3 call, turning expired-session errors into a clear 503."""
    try:
        return fn(*args, **kwargs)
    except (TokenRetrievalError, NoCredentialsError) as e:
        raise AWS_SESSION_EXPIRED from e
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        if code in _EXPIRED_CODES:
            raise AWS_SESSION_EXPIRED from e
        if code == "ConditionalCheckFailedException":
            raise  # callers handle this one
        log.error("DynamoDB call failed: %s", code)
        raise ApiError(503, "aws_error", "Database temporarily unavailable; please retry") from e
    except BotoCoreError as e:
        log.error("DynamoDB call failed: %s", type(e).__name__)
        raise ApiError(503, "aws_error", "Database temporarily unavailable; please retry") from e


def _clean(item: dict) -> dict:
    """DynamoDB returns Decimal; convert for pydantic/JSON."""
    out = {}
    for k, v in item.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, list):
            out[k] = [float(x) if isinstance(x, Decimal) else x for x in v]
        else:
            out[k] = v
    return out


class ExecutivesRepo:
    CACHE_TTL_S = 60

    def __init__(self, table=None):
        self.table = table or _session().resource("dynamodb").Table(get_settings().executives_table)
        self._cache: tuple[float, list[dict]] | None = None

    def _raw_all(self) -> list[dict]:
        if self._cache and time.monotonic() - self._cache[0] < self.CACHE_TTL_S:
            return self._cache[1]
        items, kwargs = [], {}
        while True:
            resp = aws_call(self.table.scan, **kwargs)
            items += [_clean(i) for i in resp.get("Items", [])]
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        self._cache = (time.monotonic(), items)
        return items

    def list_active(self) -> list[Executive]:
        out = []
        for i in self._raw_all():
            if not i.get("active", True):
                continue
            try:
                out.append(Executive(**i))
            except ValueError:
                log.error("Skipping malformed executive item %s", i.get("executiveId"))
        return out

    def embeddings(self) -> dict[str, tuple[str, list[float]]]:
        """executiveId -> (profileHash, embedding) for items that have a stored embedding."""
        return {
            i["executiveId"]: (i["profileHash"], i["embedding"])
            for i in self._raw_all()
            if i.get("embedding") and i.get("profileHash")
        }

    def get(self, executive_id: str) -> Executive | None:
        for e in self.list_active():
            if e.executiveId == executive_id:
                return e
        return None

    def invalidate(self) -> None:
        self._cache = None


class BookingsRepo:
    def __init__(self, table=None):
        self.table = table or _session().resource("dynamodb").Table(get_settings().bookings_table)

    def put_new(self, item: dict) -> bool:
        """Insert; False if that executive already has a booking starting at the same time."""
        try:
            aws_call(self.table.put_item, Item=item, ConditionExpression="attribute_not_exists(startUtc)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def delete(self, executive_id: str, start_utc: str) -> None:
        aws_call(self.table.delete_item, Key={"executiveId": executive_id, "startUtc": start_utc})

    def set_event(self, executive_id: str, start_utc: str, event_id: str, html_link: str) -> None:
        aws_call(
            self.table.update_item,
            Key={"executiveId": executive_id, "startUtc": start_utc},
            UpdateExpression="SET googleEventId = :e, htmlLink = :h",
            ExpressionAttributeValues={":e": event_id, ":h": html_link},
        )

    def for_executive_between(self, executive_id: str, start: datetime, end: datetime) -> list[dict]:
        resp = aws_call(
            self.table.query,
            KeyConditionExpression=Key("executiveId").eq(executive_id)
            & Key("startUtc").between(iso_utc(start), iso_utc(end)),
        )
        return resp.get("Items", [])

    def for_user(self, user_sub: str) -> list[dict]:
        resp = aws_call(
            self.table.query, IndexName="userSub-index", KeyConditionExpression=Key("userSub").eq(user_sub)
        )
        return sorted(resp.get("Items", []), key=lambda i: i["startUtc"])


def iso_utc(dt: datetime) -> str:
    """Canonical UTC string used as the Bookings sort key, e.g. 2026-12-15T04:30:00Z."""
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
