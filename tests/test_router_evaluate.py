import json
import os

os.environ.setdefault("AWS_DEFAULT_REGION", "ap-southeast-2")
os.environ.setdefault("TABLE_NAME", "unused-in-these-tests")
os.environ.setdefault("BUCKET_NAME", "unused-in-these-tests")

from router.app import lambda_handler  # noqa: E402


def _post(path, body):
    return lambda_handler(
        {
            "requestContext": {"http": {"method": "POST"}},
            "rawPath": path,
            "body": json.dumps(body),
            "headers": {},
        },
        None,
    )


def test_public_evaluate_runs_the_python_engine_and_reports_missing_inputs():
    res = _post("/evaluate", {"flight": {"carrier_type": "indian", "disruption_type": "delay"}})
    assert res["statusCode"] == 200
    payload = json.loads(res["body"])
    assert payload["verdict"] == "INSUFFICIENT_INFO"
    fields = {m["field"] for m in payload["missing_inputs"]}
    assert {"scheduled_departure", "block_time_minutes", "cause_category", "revised_departure"} <= fields


def test_public_evaluate_accepts_float_fares_without_crashing():
    flight = {
        "carrier_type": "indian",
        "disruption_type": "cancellation",
        "scheduled_departure": "2026-12-19T09:00",
        "cancellation_noticed_at": "2026-12-19T05:00",
        "block_time_minutes": 150,
        "cause_category": "operational",
        "stated_cause": "Crew rostering",
        "basic_fare_inr": 4500.5,
        "fuel_surcharge_inr": 500.25,
        "contact_details_provided": True,
    }
    res = _post("/evaluate", {"flight": flight, "evidence_types": ["ticket", "cancellation_notice"]})
    assert res["statusCode"] == 200
    assert json.loads(res["body"])["computed"]["compensation_cap_inr"] == 5000  # whole rupees, rounded down


def test_public_evaluate_rejects_non_object_body():
    res = _post("/evaluate", [1, 2, 3])
    assert res["statusCode"] == 400
