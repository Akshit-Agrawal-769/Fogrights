import pytest
from router.rules import evaluate


def test_rejects_unknown_disruption_type():
    with pytest.raises(ValueError):
        evaluate({"disruption_type": "banana", "cause": "weather"})


def test_rejects_unknown_cause():
    with pytest.raises(ValueError):
        evaluate({"disruption_type": "delay", "cause": "banana"})


def test_valid_input_returns_expected_shape():
    result = evaluate({"disruption_type": "delay", "cause": "weather", "delay_minutes": 0, "block_time_minutes": 120})
    assert result["eligible"] is False
    assert result["entitlements"] == []
    assert result["exemptions_applied"] == []
    assert result["warnings"] == []

def _delay(delay_minutes, block_time_minutes, cause="airline_control", **extra):
    facts = {
        "disruption_type": "delay",
        "cause": cause,
        "delay_minutes": delay_minutes,
        "block_time_minutes": block_time_minutes,
        "checked_in_on_time": True,
    }
    facts.update(extra)
    return evaluate(facts)


def test_short_flight_meals_at_exactly_2h():
    assert _delay(120, 120)["entitlements"][0]["type"] == "meals"


def test_short_flight_no_meals_at_119_min():
    assert _delay(119, 120)["entitlements"] == []


def test_medium_flight_needs_3h():
    assert _delay(179, 200)["entitlements"] == []
    assert _delay(180, 200)["entitlements"][0]["type"] == "meals"


def test_long_flight_needs_4h():
    assert _delay(239, 400)["entitlements"] == []
    assert _delay(240, 400)["entitlements"][0]["type"] == "meals"


def test_block_time_boundaries():
    assert _delay(120, 150)["entitlements"][0]["type"] == "meals"   # 2.5h is "up to"
    assert _delay(120, 151)["entitlements"] == []                   # now needs 3h
    assert _delay(180, 300)["entitlements"][0]["type"] == "meals"   # 5h is "up to"
    assert _delay(180, 301)["entitlements"] == []                   # now needs 4h


def test_fog_delay_exempts_meals():
    result = _delay(300, 120, cause="weather")
    assert result["entitlements"] == []
    assert result["exemptions_applied"][0]["clause_ref"].startswith("CAR 3.4.4")


def test_not_checked_in_gets_warning_not_meals():
    result = _delay(300, 120, checked_in_on_time=False)
    assert result["entitlements"] == []
    assert len(result["warnings"]) == 1


def test_decimal_inputs_work():
    from decimal import Decimal
    assert _delay(Decimal("120"), Decimal("120"))["entitlements"][0]["type"] == "meals"

def test_delay_over_6h_domestic_offers_refund():
    r = _delay(361, 120, is_domestic=True)
    assert "refund" in [e["type"] for e in r["entitlements"]]


def test_delay_exactly_6h_no_refund():
    r = _delay(360, 120, is_domestic=True)
    assert "refund" not in [e["type"] for e in r["entitlements"]]


def test_fog_delay_still_offers_refund_with_warning():
    r = _delay(400, 120, cause="weather", is_domestic=True, scheduled_departure="2026-12-17T10:00:00+05:30")
    types = [e["type"] for e in r["entitlements"]]
    assert "refund" in types
    assert "meals" not in types
    assert len(r["warnings"]) == 1


def test_hotel_after_24h():
    r = _delay(1441, 120, scheduled_departure="2026-12-17T10:00:00+05:30")
    assert "hotel" in [e["type"] for e in r["entitlements"]]
    r = _delay(1440, 120, scheduled_departure="2026-12-17T10:00:00+05:30")
    assert "hotel" not in [e["type"] for e in r["entitlements"]]


def test_hotel_night_flight_after_6h():
    r = _delay(361, 120, scheduled_departure="2026-12-17T22:00:00+05:30")
    assert "hotel" in [e["type"] for e in r["entitlements"]]


def test_hotel_day_flight_not_due_at_7h():
    r = _delay(420, 120, scheduled_departure="2026-12-17T10:00:00+05:30")
    assert "hotel" not in [e["type"] for e in r["entitlements"]]


def test_fog_hotel_is_exempted():
    r = _delay(1500, 120, cause="weather", scheduled_departure="2026-12-17T10:00:00+05:30")
    assert "hotel" not in [e["type"] for e in r["entitlements"]]
    assert any("3.4.3" in x["explanation"] for x in r["exemptions_applied"])