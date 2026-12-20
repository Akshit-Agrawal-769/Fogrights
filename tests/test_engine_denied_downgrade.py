"""Denied boarding (CAR 3.2) and downgrade (CAR 3.5), ported from the original rules-engine PR.

The expected values below come from docs/RULES_TABLE.md (B1-B6, G1-G4) and the CAR text.
"""

import pytest

from engine.rules import (
    VERDICT_CONDITIONALLY_ELIGIBLE,
    VERDICT_ELIGIBLE,
    VERDICT_INSUFFICIENT_INFO,
    VERDICT_NO_ENTITLEMENT_YET,
    evaluate_case,
)

EVIDENCE = ["boarding_pass"]


def _denied(**over):
    flight = {
        "carrier_type": "indian",
        "disruption_type": "denied_boarding",
        "voluntary": False,
        "alternate_taken": True,
        "alternate_departure_delay_minutes": 120,
        "basic_fare_inr": 4000,
        "fuel_surcharge_inr": 1000,
        "checked_in_on_time": True,
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _comp(res):
    return next((e for e in res["entitlements"] if e["type"] == "compensation"), None)


# ---- denied boarding ---------------------------------------------------------
@pytest.mark.parametrize("minutes", [0, 59, 60])
def test_alternate_within_one_hour_means_no_compensation(minutes):
    res = evaluate_case(_denied(alternate_departure_delay_minutes=minutes))
    assert res["verdict"] == VERDICT_NO_ENTITLEMENT_YET
    assert _comp(res) is None


def test_just_over_one_hour_pays_200_percent():
    res = evaluate_case(_denied(alternate_departure_delay_minutes=61, basic_fare_inr=4000, fuel_surcharge_inr=800))
    assert _comp(res)["amount_inr"] == 9600  # 200% of 4,800, under the 10,000 cap
    assert res["verdict"] == VERDICT_ELIGIBLE


def test_200_percent_is_capped_at_10000():
    res = evaluate_case(_denied(basic_fare_inr=6000, fuel_surcharge_inr=1000))  # 7000 * 2 = 14000
    assert _comp(res)["amount_inr"] == 10000
    assert any(c["clause"] == "Para 3.2.2(a)" for c in res["clauses"])


def test_200_percent_below_the_cap_is_paid_in_full():
    res = evaluate_case(_denied(basic_fare_inr=3000, fuel_surcharge_inr=500))  # 3500 * 2 = 7000
    assert _comp(res)["amount_inr"] == 7000


def test_exactly_24_hours_is_still_the_200_percent_tier():
    res = evaluate_case(_denied(alternate_departure_delay_minutes=1440))
    assert any(c["clause"] == "Para 3.2.2(a)" for c in res["clauses"])


def test_more_than_24_hours_pays_400_percent():
    res = evaluate_case(_denied(alternate_departure_delay_minutes=1441, basic_fare_inr=3000, fuel_surcharge_inr=500))
    assert _comp(res)["amount_inr"] == 14000  # 3500 * 4
    assert any(c["clause"] == "Para 3.2.2(b)" for c in res["clauses"])


def test_400_percent_is_capped_at_20000():
    res = evaluate_case(_denied(alternate_departure_delay_minutes=2000))  # 5000 * 4 = 20000 -> exactly the cap
    assert _comp(res)["amount_inr"] == 20000
    res = evaluate_case(_denied(alternate_departure_delay_minutes=2000, basic_fare_inr=9000, fuel_surcharge_inr=1000))
    assert _comp(res)["amount_inr"] == 20000


def test_no_alternate_taken_gives_refund_plus_400_percent_with_a_warning():
    res = evaluate_case(_denied(alternate_taken=False, alternate_departure_delay_minutes=None,
                                basic_fare_inr=3000, fuel_surcharge_inr=500))
    types = [e["type"] for e in res["entitlements"]]
    assert "refund" in types and "compensation" in types
    assert _comp(res)["amount_inr"] == 14000
    assert any(c["clause"] == "Para 3.2.2(c)" for c in res["clauses"])
    assert any("within one hour" in w for w in res["warnings"])


def test_weather_or_atc_does_not_waive_denied_boarding_compensation():
    res = evaluate_case(_denied(cause_category="extraordinary", stated_cause="Dense fog"))
    assert _comp(res) is not None
    assert not any("3.4.4" in c["clause"] or "3.3.4" in c["clause"] for c in res["clauses"])


def test_volunteer_gets_no_fixed_amount():
    res = evaluate_case(_denied(voluntary=True))
    assert _comp(res) is None
    assert any(e["type"] == "volunteer_benefits" for e in res["entitlements"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE


def test_missing_fare_is_insufficient_info_not_a_zero_amount():
    res = evaluate_case(_denied(basic_fare_inr=None, fuel_surcharge_inr=None))
    assert res["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert "basic_fare_inr" in {m["field"] for m in res["missing_inputs"]}


def test_missing_voluntary_or_alternate_facts_are_insufficient_info():
    assert evaluate_case(_denied(voluntary=None))["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert evaluate_case(_denied(alternate_taken=None))["verdict"] == VERDICT_INSUFFICIENT_INFO
    res = evaluate_case(_denied(alternate_departure_delay_minutes=None))
    assert res["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert "alternate_departure_delay_minutes" in {m["field"] for m in res["missing_inputs"]}


def test_connecting_flight_three_hours_late_cites_para_3_2_3():
    res = evaluate_case(_denied(final_arrival_delay_minutes=180))
    assert any(c["clause"] == "Para 3.2.3" for c in res["clauses"])
    assert not any(c["clause"] == "Para 3.2.3" for c in evaluate_case(_denied(final_arrival_delay_minutes=179))["clauses"])


def test_not_checked_in_is_conditional_not_eligible():
    res = evaluate_case(_denied(checked_in_on_time=None))
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE


# ---- downgrade ---------------------------------------------------------------
def _down(**over):
    flight = {
        "carrier_type": "indian",
        "disruption_type": "downgrade",
        "involuntary_downgrade": True,
        "is_domestic": True,
        "ticket_price_inr": 10000,
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _refund_amount(res):
    return next(e["amount_inr"] for e in res["entitlements"] if e["type"] == "refund")


def test_domestic_downgrade_is_75_percent():
    res = evaluate_case(_down())
    assert _refund_amount(res) == 7500
    assert res["verdict"] == VERDICT_ELIGIBLE


@pytest.mark.parametrize("km,pct", [(500, 30), (1500, 30), (1501, 50), (3500, 50), (3501, 75), (9000, 75)])
def test_international_downgrade_distance_bands(km, pct):
    res = evaluate_case(_down(is_domestic=False, distance_km=km))
    assert _refund_amount(res) == 10000 * pct // 100


def test_voluntary_downgrade_is_not_covered():
    res = evaluate_case(_down(involuntary_downgrade=False))
    assert res["verdict"] == VERDICT_NO_ENTITLEMENT_YET
    assert res["entitlements"] == []


def test_international_downgrade_needs_distance_and_price_and_domestic_flag():
    assert "distance_km" in {m["field"] for m in evaluate_case(_down(is_domestic=False, distance_km=None))["missing_inputs"]}
    assert "ticket_price_inr" in {m["field"] for m in evaluate_case(_down(ticket_price_inr=None))["missing_inputs"]}
    assert "is_domestic" in {m["field"] for m in evaluate_case(_down(is_domestic=None))["missing_inputs"]}


def test_weather_does_not_waive_downgrade_reimbursement():
    res = evaluate_case(_down(cause_category="extraordinary"))
    assert _refund_amount(res) == 7500


def test_downgrade_amount_is_whole_rupees_rounded_down():
    from decimal import Decimal

    res = evaluate_case(_down(ticket_price_inr=Decimal("3333.33")))  # 75% = 2499.9975
    assert _refund_amount(res) == 2499
