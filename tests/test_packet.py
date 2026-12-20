import json
import os

import pytest

from engine.rules import evaluate_case
from router.packet import build_packet

os.environ.setdefault("AWS_DEFAULT_REGION", "ap-southeast-2")
os.environ.setdefault("TABLE_NAME", "unused-in-these-tests")
os.environ.setdefault("BUCKET_NAME", "unused-in-these-tests")

CANCEL = {
    "airline": "Air India", "flight_number": "AI-805", "carrier_type": "indian", "is_domestic": True,
    "origin": "DEL", "destination": "BLR", "disruption_type": "cancellation",
    "scheduled_departure": "2026-12-19T09:00", "cancellation_noticed_at": "2026-12-19T05:00",
    "block_time_minutes": 165, "cause_category": "operational", "stated_cause": "Crew rostering",
    "basic_fare_inr": 5400, "fuel_surcharge_inr": 950, "contact_details_provided": True,
    "checked_in_on_time": True, "alternate_offered": False, "payment_mode": "credit_card",
}
FOG = dict(CANCEL, disruption_type="delay", cancellation_noticed_at=None, revised_departure="2026-12-19T16:30",
           cause_category="extraordinary", stated_cause="Dense fog")
GOOD_MANIFEST = {
    "case_id": "abc123", "count": 1, "chain_valid": True, "head_hash": "f" * 64,
    "entries": [{"seq": 1, "recorded_at": "2026-12-19T06:00:00Z", "file_sha256": "a" * 64, "size_bytes": 1234}],
}


def _packet(flight, manifest=None, case_id="", evidence=("boarding_pass", "cancellation_notice", "delay_notice")):
    result = evaluate_case({"flight": flight, "evidence_types": list(evidence)})
    return build_packet(flight, result, manifest, case_id)


def test_packet_contains_the_clause_and_the_rupee_amount():
    text = _packet(CANCEL)
    assert "Para 3.3.2" in text
    assert "INR 6,350" in text


def test_packet_lists_the_evidence_hash_and_head_hash():
    text = _packet(CANCEL, GOOD_MANIFEST, "abc123")
    assert "a" * 64 in text and "f" * 64 in text
    assert "Case reference: abc123" in text
    assert "verified as intact" in text


def test_packet_warns_loudly_when_the_chain_does_not_verify():
    bad = dict(GOOD_MANIFEST, chain_valid=False)
    assert "did NOT verify" in _packet(CANCEL, bad)


def test_packet_without_evidence_says_so():
    assert "No evidence files have been recorded" in _packet(CANCEL, {})


def test_fog_packet_shows_the_exemption_honestly():
    text = _packet(FOG)
    assert "EXEMPTION_POSSIBLE" in text
    assert "extraordinary" in text.lower()


def test_packet_ends_with_the_not_legal_advice_line():
    assert "not legal advice" in _packet(CANCEL).lower()


def test_packet_route_keeps_airport_codes_intact():
    assert "Route:** DEL to BLR" in _packet(CANCEL)


def test_packet_lists_open_points_from_the_engine():
    flight = dict(CANCEL, checked_in_on_time=None)
    text = _packet(flight, evidence=("boarding_pass", "cancellation_notice"))
    assert "reported for the original flight" in text


def test_packet_cites_only_the_car_redress_path():
    text = _packet(CANCEL)
    assert "CAR 3.9.2" in text and "Air Sewa" in text
    assert "lakh" not in text  # no uncheckable court-jurisdiction claims


def test_table_cells_cannot_be_broken_by_pipes_or_newlines_in_user_text():
    text = _packet(dict(CANCEL, stated_cause="Crew | rostering\nissue"))
    for line in text.splitlines():
        if line.startswith("| Para") or line.startswith("| 1"):
            assert line.count("|") == 4


def test_packet_rejects_non_dict_input():
    with pytest.raises(ValueError):
        build_packet([], {}, {})


# ---- the public stateless /packet route --------------------------------------
def test_public_packet_route_returns_markdown_without_a_chain():
    from router.app import lambda_handler

    res = lambda_handler({"requestContext": {"http": {"method": "POST"}}, "rawPath": "/packet",
                          "body": json.dumps({"flight": CANCEL, "evidence_types": ["ticket"]}), "headers": {}}, None)
    assert res["statusCode"] == 200
    payload = json.loads(res["body"])
    assert payload["verdict"] in ("ELIGIBLE", "CONDITIONALLY_ELIGIBLE")
    assert "# Passenger Grievance Packet" in payload["packet_markdown"]
    assert payload["chain_valid"] is None
