import json

from router import cases, manifest, uploads


def _respond(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload, default=str),
    }


def _parse_body(event: dict) -> dict:
    raw = event.get("body") or "{}"
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def lambda_handler(event, context):
    http = event.get("requestContext", {}).get("http", {})
    method = http.get("method", "GET").upper()
    path = (event.get("rawPath") or "/").rstrip("/") or "/"

    if method == "GET" and path in ("/", "/health"):
        return _respond(200, {"message": "hello", "service": "fogrights"})

    if method == "POST" and path == "/cases":
        body = _parse_body(event)
        result = cases.create_case(body)
        return _respond(201, result)

    if method == "POST" and path == "/verify":
        body = _parse_body(event)
        result = manifest.verify_file_hash(body.get("file_sha256", ""))
        if not result.get("valid_format", True):
            return _respond(400, result)
        return _respond(200, result)

    parts = path.strip("/").split("/")

    # GET /cases/{case_id}
    if method == "GET" and len(parts) == 2 and parts[0] == "cases":
        case_id = parts[1]
        item = cases.get_case(case_id)
        if not item:
            return _respond(404, {"error": "case not found"})
        if not cases.verify_token(event, item):
            return _respond(401, {"error": "invalid or missing token"})
        return _respond(
            200,
            {
                "case_id": item["case_id"],
                "created_at": item["created_at"],
                "flight": item.get("flight", {}),
            },
        )

    # POST /cases/{case_id}/presign
    if method == "POST" and len(parts) == 3 and parts[0] == "cases" and parts[2] == "presign":
        case_id = parts[1]
        item = cases.get_case(case_id)
        if not item:
            return _respond(404, {"error": "case not found"})
        if not cases.verify_token(event, item):
            return _respond(401, {"error": "invalid or missing token"})

        body = _parse_body(event)
        result = uploads.create_presigned_post(case_id, body)
        if not result:
            return _respond(400, {"error": "unsupported or missing content_type"})
        return _respond(200, result)

    # GET /cases/{case_id}/manifest
    if method == "GET" and len(parts) == 3 and parts[0] == "cases" and parts[2] == "manifest":
        case_id = parts[1]
        item = cases.get_case(case_id)
        if not item:
            return _respond(404, {"error": "case not found"})
        if not cases.verify_token(event, item):
            return _respond(401, {"error": "invalid or missing token"})

        return _respond(200, manifest.build_manifest(case_id))

    return _respond(404, {"error": f"No route for {method} {path}"})