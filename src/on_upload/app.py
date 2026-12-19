import hashlib
import os
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

_s3 = boto3.client("s3")
_dynamodb = boto3.resource("dynamodb")

GENESIS_HASH = "0" * 64
MAX_RETRIES = 5


def _table():
    return _dynamodb.Table(os.environ["TABLE_NAME"])


def _sha256_s3_object(bucket: str, key: str, version_id: str) -> tuple[str, int]:
    kwargs = {"Bucket": bucket, "Key": key}
    if version_id:
        kwargs["VersionId"] = version_id

    obj = _s3.get_object(**kwargs)
    hasher = hashlib.sha256()
    size = 0
    for chunk in obj["Body"].iter_chunks(chunk_size=64 * 1024):
        hasher.update(chunk)
        size += len(chunk)
    return hasher.hexdigest(), size


def _compute_entry_hash(
    prev_hash: str,
    seq: int,
    key: str,
    version_id: str,
    file_hash: str,
    recorded_at: str,
) -> str:
    payload = f"{prev_hash}|{seq}|{key}|{version_id}|{file_hash}|{recorded_at}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _record_evidence(case_id: str, key: str, version_id: str, file_hash: str, size: int) -> None:
    table = _table()

    for attempt in range(MAX_RETRIES):
        resp = table.query(
            KeyConditionExpression=Key("case_id").eq(case_id),
            ScanIndexForward=False,
        )
        items = resp.get("Items", [])

        for item in items:
            if (
                int(item.get("seq", 0)) > 0
                and item.get("s3_key") == key
                and (item.get("version_id") or "") == version_id
            ):
                print(f"already recorded {key} ({version_id}), skipping")
                return

        chain_items = [it for it in items if int(it.get("seq", 0)) > 0]
        if chain_items:
            head = chain_items[0]
            next_seq = int(head["seq"]) + 1
            prev_hash = head.get("entry_hash") or GENESIS_HASH
        else:
            next_seq = 1
            prev_hash = GENESIS_HASH

        recorded_at = datetime.now(timezone.utc).isoformat()
        entry_hash = _compute_entry_hash(prev_hash, next_seq, key, version_id, file_hash, recorded_at)

        try:
            table.put_item(
                Item={
                    "case_id": case_id,
                    "seq": next_seq,
                    "s3_key": key,
                    "version_id": version_id,
                    "file_sha256": file_hash,
                    "size_bytes": size,
                    "prev_hash": prev_hash,
                    "entry_hash": entry_hash,
                    "recorded_at": recorded_at,
                },
                ConditionExpression="attribute_not_exists(seq)",
            )
            print(f"recorded case={case_id} seq={next_seq} sha256={file_hash[:12]}")
            return
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException":
                print(f"seq {next_seq} race on {case_id}, retry {attempt + 1}")
                continue
            raise

    raise RuntimeError(f"failed to append chain entry for case {case_id} after {MAX_RETRIES} retries")


def lambda_handler(event, context):
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        version_id = record["s3"]["object"].get("versionId") or ""

        parts = key.split("/")
        if len(parts) < 3 or parts[0] != "evidence":
            print(f"ignoring key outside evidence/: {key}")
            continue

        case_id = parts[1]
        file_hash, size = _sha256_s3_object(bucket, key, version_id)
        _record_evidence(case_id, key, version_id, file_hash, size)

    return {"ok": True}