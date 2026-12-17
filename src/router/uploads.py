import os
import re
import uuid

import boto3
from botocore.config import Config

_region = os.environ.get("AWS_REGION", "ap-southeast-2")
_s3 = boto3.client(
    "s3",
    region_name=_region,
    endpoint_url=f"https://s3.{_region}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)

ALLOWED_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/pdf",
    "text/plain",
}
MAX_BYTES = 5 * 1024 * 1024  # 5 MB


def _clean_filename(name: str) -> str:
    base = os.path.basename(name.strip()) or "file"
    return re.sub(r"[^a-zA-Z0-9._-]", "_", base)[:80]


def create_presigned_post(case_id: str, payload: dict) -> dict | None:
    content_type = (payload.get("content_type") or "").strip().lower()
    if content_type not in ALLOWED_TYPES:
        return None

    filename = _clean_filename(payload.get("filename") or "evidence")
    key = f"evidence/{case_id}/{uuid.uuid4().hex[:8]}_{filename}"
    bucket = os.environ["BUCKET_NAME"]

    post = _s3.generate_presigned_post(
        Bucket=bucket,
        Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_BYTES],
        ],
        ExpiresIn=300,
    )

    return {
        "key": key,
        "url": post["url"],
        "fields": post["fields"],
        "max_bytes": MAX_BYTES,
    }