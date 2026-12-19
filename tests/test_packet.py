from router.packet import build_packet
from router.rules import evaluate

MANIFEST = {
    "case_id": "abc123",
    "count": 1,
    "chain_valid": True,
    "head_hash": "h" * 64,
    "entries": [
        {"seq": 1, "recorded_at": "2026-12-17T08:00:00+00:00",
         "file_sha256": "a" * 64, "size_bytes": 2048},
    ],
}


def _facts(**extra):
    f = {
        "disruption_type": "cancellation",
        "cause": "airline_control",
        "block_time_minutes": 90,
        "notice_hours_before": 2,
        "contact_info_provided": True,
        "basic_fare_inr": 4000,
        "fuel_charge_inr": 500,
        "checked_in_on_time": True,
        "origin": "DEL",
        "destination": "BOM",
    }
    f.update(extra)
    return f


def test_packet_contains_clause_and_amount():
    f = _facts()
    text = build_packet(f, evaluate(f), MANIFEST)
    assert "CAR 3.3.2(b)" in text
    assert "INR 4500" in text
    assert "Air Sewa" in text


def test_packet_lists_evidence_hash():
    f = _facts()
    assert "a" * 64 in build_packet(f, evaluate(f), MANIFEST)


def test_packet_warns_when_chain_invalid():
    f = _facts()
    bad = dict(MANIFEST, chain_valid=False)
    assert "did NOT verify" in build_packet(f, evaluate(f), bad)


def test_packet_fog_shows_exemption():
    f = _facts(cause="weather")
    text = build_packet(f, evaluate(f), MANIFEST)
    assert "Exemption" in text
    assert "CAR 3.3.4" in text


def test_packet_without_evidence():
    f = _facts()
    text = build_packet(f, evaluate(f), {"entries": []})
    assert "No evidence files" in text


def test_packet_not_legal_advice_line():
    f = _facts()
    assert "not legal advice" in build_packet(f, evaluate(f), MANIFEST)

def test_packet_route_keeps_airport_codes_intact():
    f = _facts(origin="TOK", destination="BOM")
    assert "TOK to BOM" in build_packet(f, evaluate(f), MANIFEST)