import json
import urllib.parse


def lambda_handler(event, context):
    summary = []
    for rec in event.get("Records", []):
        s3_info = rec.get("s3", {})
        obj = s3_info.get("object", {})
        summary.append(
            {
                "bucket": s3_info.get("bucket", {}).get("name"),
                "key": urllib.parse.unquote_plus(obj.get("key", "")),
                "version_id": obj.get("versionId"),
            }
        )
    print("on_upload received:", json.dumps(summary))
    return {"status": "ok", "count": len(summary)}