import hashlib
import os

import boto3
from boto3.dynamodb.conditions import Attr, Key

_dynamodb = boto3.resource("dynamodb")
GENESIS_HASH = "0" * 64


def _table():
    return _dynamodb.Table(os.environ["TABLE_NAME"])


def _compute_entry_hash(item: dict) -> str:
    payload = (
        f"{item.get('prev_hash', '')}|{item['seq']}|{item['s3_key']}|"
        f"{item.get('version_id') or ''}|{item['file_sha256']}|{item['recorded_at']}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_manifest(case_id: str) -> dict:
    resp = _table().query(
        KeyConditionExpression=Key("case_id").eq(case_id) & Key("seq").gt(0),
        ScanIndexForward=True,
    )
    items = resp.get("Items", [])

    expected_prev = GENESIS_HASH
    chain_valid = True
    entries = []

    for item in items:
        seq = int(item["seq"])
        prev_hash = item.get("prev_hash", "")
        entry_hash = item.get("entry_hash", "")
        link_ok = (prev_hash == expected_prev) and (_compute_entry_hash(item) == entry_hash)
        if not link_ok:
            chain_valid = False

        entries.append(
            {
                "seq": seq,
                "s3_key": item["s3_key"],
                "version_id": item.get("version_id", ""),
                "file_sha256": item["file_sha256"],
                "size_bytes": int(item.get("size_bytes", 0)),
                "prev_hash": prev_hash,
                "entry_hash": entry_hash,
                "recorded_at": item["recorded_at"],
                "link_valid": link_ok,
            }
        )
        expected_prev = entry_hash

    head_hash = entries[-1]["entry_hash"] if entries else GENESIS_HASH
    return {
        "case_id": case_id,
        "count": len(entries),
        "chain_valid": chain_valid,
        "head_hash": head_hash,
        "entries": entries,
    }


def verify_file_hash(file_sha256: str) -> dict:
    target = (file_sha256 or "").strip().lower()
    if len(target) != 64 or any(c not in "0123456789abcdef" for c in target):
        return {"valid_format": False, "matched": False, "error": "file_sha256 must be a 64-char hex string"}

    table = _table()
    kwargs = {"FilterExpression": Key("seq").gt(0) & Attr("file_sha256").eq(target)}
    matches = []

    while True:
        resp = table.scan(**kwargs)
        matches.extend(resp.get("Items", []))
        if matches or "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    if not matches:
        return {"valid_format": True, "matched": False}

    hit = matches[0]
    return {
        "valid_format": True,
        "matched": True,
        "seq": int(hit["seq"]),
        "entry_hash": hit["entry_hash"],
        "recorded_at": hit["recorded_at"],
    }