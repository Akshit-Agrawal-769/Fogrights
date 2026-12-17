import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timezone

import boto3

_dynamodb = boto3.resource("dynamodb")


def _table():
    return _dynamodb.Table(os.environ["TABLE_NAME"])


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_case(payload: dict) -> dict:
    case_id = uuid.uuid4().hex[:12]
    token = secrets.token_hex(16)  # 128-bit capability token
    now = datetime.now(timezone.utc).isoformat()

    item = {
        "case_id": case_id,
        "seq": 0,
        "token_hash": _hash_token(token),
        "created_at": now,
        "flight": payload.get("flight", {}),
    }
    _table().put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(case_id)",
    )

    return {
        "case_id": case_id,
        "token": token,
        "created_at": now,
        "flight": item["flight"],
    }


def get_case(case_id: str) -> dict | None:
    resp = _table().get_item(Key={"case_id": case_id, "seq": 0})
    return resp.get("Item")


def verify_token(event: dict, case_item: dict) -> bool:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    auth = headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return False
    token = auth[len("Bearer "):].strip()
    if not token:
        return False
    return hmac.compare_digest(_hash_token(token), case_item["token_hash"])