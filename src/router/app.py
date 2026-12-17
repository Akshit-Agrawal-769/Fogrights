import json


def _respond(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload),
    }


def lambda_handler(event, context):
    http = event.get("requestContext", {}).get("http", {})
    method = http.get("method", "GET").upper()
    path = event.get("rawPath", "/")

    if method == "GET" and path in ("/", "/health"):
        return _respond(200, {"message": "hello", "service": "fogrights"})

    return _respond(404, {"error": f"No route for {method} {path}"})