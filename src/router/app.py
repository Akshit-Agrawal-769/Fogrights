import base64
from decimal import Decimal
import json

from router import cases, manifest, uploads

MAX_BODY_BYTES = 65536


def _json_default(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _respond(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload, default=_json_default),
    }


def _parse_body(event: dict) -> tuple[dict | None, str | None]:
    raw = event.get("body")
    if raw is None or raw == "":
        return {}, None
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except Exception:
            return None, "invalid base64 body"
    if not isinstance(raw, str):
        return None, "invalid body type"
    if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
        return None, "request body too large"
    try:
        parsed = json.loads(raw, parse_float=Decimal)
    except json.JSONDecodeError:
        return None, "invalid json body"
    if not isinstance(parsed, dict):
        return None, "json body must be an object"
    return parsed, None


def _pick_flight(body: dict, stored_flight: dict | None) -> dict:
    return body.get("flight") if isinstance(body.get("flight"), dict) else (stored_flight or {})


def _run_evaluate(body: dict, stored_flight: dict | None = None) -> dict:
    from engine.rules import evaluate_case

    flight = _pick_flight(body, stored_flight)
    case_doc = {
        "flight": flight,
        "events": body.get("events") if isinstance(body.get("events"), list) else [],
        "evidence_types": body.get("evidence_types") if isinstance(body.get("evidence_types"), list) else [],
    }
    as_of = body.get("as_of") if isinstance(body.get("as_of"), str) else None
    return evaluate_case(case_doc, as_of=as_of)


def _run_packet(body: dict, stored_flight: dict | None, manifest_doc: dict, case_id: str = "") -> dict:
    from router.packet import build_packet

    result = _run_evaluate(body, stored_flight)
    text = build_packet(_pick_flight(body, stored_flight), result, manifest_doc, case_id=case_id)
    return {
        "packet_markdown": text,
        "verdict": result["verdict"],
        "chain_valid": manifest_doc.get("chain_valid") if manifest_doc else None,
        "head_hash": manifest_doc.get("head_hash") if manifest_doc else None,
    }


def lambda_handler(event, context):
    http = event.get("requestContext", {}).get("http", {})
    method = http.get("method", "GET").upper()
    path = (event.get("rawPath") or "/").rstrip("/") or "/"

    if method == "GET" and path in ("/", "/health"):
        return _respond(200, {"message": "hello", "service": "fogrights"})

    if method == "POST" and path == "/cases":
        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})
        result = cases.create_case(body)
        return _respond(201, result)

    if method == "POST" and path == "/evaluate":
        # Stateless and public: pure function of the request body, nothing is stored.
        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})
        return _respond(200, _run_evaluate(body))

    if method == "POST" and path == "/packet":
        # Stateless draft packet: no case, so no evidence chain is included.
        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})
        return _respond(200, _run_packet(body, None, {}))

    if method == "POST" and path == "/verify":
        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})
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

        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})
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

    # POST /cases/{case_id}/evaluate
    if method == "POST" and len(parts) == 3 and parts[0] == "cases" and parts[2] == "evaluate":
        case_id = parts[1]
        item = cases.get_case(case_id)
        if not item:
            return _respond(404, {"error": "case not found"})
        if not cases.verify_token(event, item):
            return _respond(401, {"error": "invalid or missing token"})

        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})

        return _respond(200, _run_evaluate(body, item.get("flight", {})))

    # POST /cases/{case_id}/packet  (server-side: verdict and chain come from the engine and DynamoDB)
    if method == "POST" and len(parts) == 3 and parts[0] == "cases" and parts[2] == "packet":
        case_id = parts[1]
        item = cases.get_case(case_id)
        if not item:
            return _respond(404, {"error": "case not found"})
        if not cases.verify_token(event, item):
            return _respond(401, {"error": "invalid or missing token"})

        body, err = _parse_body(event)
        if err:
            return _respond(400, {"error": err})

        return _respond(200, _run_packet(body, item.get("flight", {}), manifest.build_manifest(case_id), case_id))

    return _respond(404, {"error": f"No route for {method} {path}"})