"""Create the two DynamoDB tables (idempotent). Usage: python -m scripts.create_tables"""

import boto3

from app.config import get_settings
from app.db import check_account


def main() -> None:
    s = get_settings()
    print("AWS identity:", check_account())
    ddb = boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region).client("dynamodb")
    existing = set(ddb.list_tables()["TableNames"])

    specs = {
        s.executives_table: dict(
            KeySchema=[{"AttributeName": "executiveId", "KeyType": "HASH"}],
            AttributeDefinitions=[
                {"AttributeName": "executiveId", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "KEYS_ONLY"},
                }
            ],
        ),
        s.bookings_table: dict(
            KeySchema=[
                {"AttributeName": "executiveId", "KeyType": "HASH"},
                {"AttributeName": "startUtc", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "executiveId", "AttributeType": "S"},
                {"AttributeName": "startUtc", "AttributeType": "S"},
                {"AttributeName": "userSub", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "userSub-index",
                    "KeySchema": [
                        {"AttributeName": "userSub", "KeyType": "HASH"},
                        {"AttributeName": "startUtc", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        ),
    }
    for name, spec in specs.items():
        if name in existing:
            print(f"exists:  {name}")
            continue
        ddb.create_table(TableName=name, BillingMode="PAY_PER_REQUEST", **spec)
        ddb.get_waiter("table_exists").wait(TableName=name)
        print(f"created: {name}")


if __name__ == "__main__":
    main()
