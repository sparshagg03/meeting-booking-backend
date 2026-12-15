"""Upsert seed/executives.json into DynamoDB with profile embeddings.

Usage: python -m scripts.seed_executives [--skip-calendar-check]
"""

import argparse
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import boto3

from app.calendar_svc import CalendarService
from app.config import get_settings
from app.db import check_account
from app.embeddings import Embedder, profile_hash
from app.schemas import Executive

SEED = Path(__file__).resolve().parents[1] / "seed" / "executives.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-calendar-check", action="store_true")
    args = ap.parse_args()

    s = get_settings()
    print("AWS identity:", check_account())
    execs = [Executive(**e) for e in json.loads(SEED.read_text(encoding="utf-8"))]
    texts = [e.profile_text() for e in execs]
    vectors = Embedder().embed_documents(texts)
    table = (
        boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region)
        .resource("dynamodb")
        .Table(s.executives_table)
    )
    cal = None if args.skip_calendar_check else CalendarService()
    now = datetime.now(UTC)

    for e, text, vec in zip(execs, texts, vectors, strict=True):
        item = e.model_dump()
        item["email"] = e.email.lower()
        item["profileHash"] = profile_hash(text, s.ollama_embed_model)
        item["embedding"] = [Decimal(str(round(x, 7))) for x in vec]
        table.put_item(Item=item)
        status = "skipped"
        if cal:
            try:
                cal.busy(e.calendarId, now, now + timedelta(days=1))
                status = "ok"
            except Exception as err:
                status = f"{getattr(err, 'error', type(err).__name__)}: {getattr(err, 'detail', err)}"
        print(f"upserted {e.executiveId:<10} {e.name:<14} dims={len(vec)} calendar={status}")


if __name__ == "__main__":
    main()
