"""Rules fixed against the actual CAR text (docs/DGCA_CAR_Section3_SeriesM_PartIV_Rev4.pdf)."""

from engine.rules import (
    VERDICT_CONDITIONALLY_ELIGIBLE,
    VERDICT_ELIGIBLE,
    VERDICT_INSUFFICIENT_INFO,
    VERDICT_OUT_OF_SCOPE,
    evaluate_case,
)

EVIDENCE = ["boarding_pass", "delay_notice", "cancellation_notice"]


def _delay(**over):
    flight = {
        "airline": "IndiGo", "carrier_type": "indian", "is_domestic": True, "disruption_type": "delay",
        "scheduled_departure": "2026-12-18T10:00", "revised_departure": "2026-12-18T17:00",  # 7h
        "block_time_minutes": 120, "cause_category": "operational", "stated_cause": "Crew duty limits",
        "checked_in_on_time": True, "payment_mode": "credit_card",
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _cancel(**over):
    flight = {
        "airline": "Air India", "carrier_type": "indian", "is_domestic": True, "disruption_type": "cancellation",
        "scheduled_departure": "2026-12-20T09:00", "cancellation_noticed_at": "2026-12-20T05:00",
        "block_time_minutes": 120, "cause_category": "operational", "stated_cause": "Crew rostering",
        "basic_fare_inr": 4000, "fuel_surcharge_inr": 500, "contact_details_provided": True,
        "checked_in_on_time": True, "alternate_offered": False, "payment_mode": "credit_card",
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _types(res):
    return [e["type"] for e in res["entitlements"]]


# ---- CAR 3.4.2: domestic only, baseline rule ---------------------------------
def test_refund_option_needs_a_domestic_flight_and_more_than_six_hours():
    assert "refund_or_rebooking" in _types(evaluate_case(_delay()))
    assert "refund_or_rebooking" not in _types(evaluate_case(_delay(revised_departure="2026-12-18T16:00")))  # exactly 6h


def test_international_flight_gets_no_para_3_4_2_refund_but_a_clause_explains_why():
    res = evaluate_case(_delay(is_domestic=False))
    assert "refund_or_rebooking" not in _types(res)
    assert any(c["clause"] == "Para 3.4.2" and "domestic flights only" in c["conclusion"] for c in res["clauses"])
    assert "meals" in _types(res)


def test_unknown_domestic_flag_is_an_open_point_not_a_guess():
    res = evaluate_case(_delay(is_domestic=None))
    assert "refund_or_rebooking" not in _types(res)
    assert any("domestic or international" in m["item"] for m in res["missing_evidence"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE


def test_earlier_revised_time_communicated_over_24h_ahead_becomes_the_refund_baseline():
    # scheduled 10:00, earlier revision to 14:00 told 2 days ahead, now 19:00 -> 9h from schedule but only 5h from 14:00
    res = evaluate_case(_delay(revised_departure="2026-12-18T19:00",
                               previous_revised_departure="2026-12-18T14:00",
                               previous_revised_communicated_at="2026-12-16T12:00"))
    assert res["computed"]["delay_minutes"] == 540
    assert res["computed"]["refund_delay_minutes"] == 300
    assert "refund_or_rebooking" not in _types(res)
    assert "meals" in _types(res)  # meals and hotel still count from the scheduled time


def test_earlier_revised_time_communicated_within_24h_does_not_move_the_baseline():
    res = evaluate_case(_delay(revised_departure="2026-12-18T19:00",
                               previous_revised_departure="2026-12-18T14:00",
                               previous_revised_communicated_at="2026-12-17T12:00"))
    assert res["computed"]["refund_delay_minutes"] == 540
    assert "refund_or_rebooking" in _types(res)


def test_earlier_revised_time_without_a_communication_time_is_flagged():
    res = evaluate_case(_delay(revised_departure="2026-12-18T19:00", previous_revised_departure="2026-12-18T14:00"))
    assert any("earlier revised departure" in m["item"] for m in res["missing_evidence"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE


def test_extraordinary_delay_keeps_refund_only_on_domestic_flights():
    assert "refund_or_rebooking" in _types(evaluate_case(_delay(cause_category="extraordinary", stated_cause="Dense fog")))
    assert "refund_or_rebooking" not in _types(
        evaluate_case(_delay(cause_category="extraordinary", stated_cause="Dense fog", is_domestic=False)))


# ---- night window boundaries --------------------------------------------------
def test_flights_scheduled_exactly_on_a_night_boundary_carry_a_warning():
    for sched, rev in (("2026-12-18T20:00", "2026-12-19T03:30"), ("2026-12-19T03:00", "2026-12-19T10:30")):
        res = evaluate_case(_delay(scheduled_departure=sched, revised_departure=rev))
        assert res["computed"]["night_window"] is True
        assert any("20:00 or 03:00" in w for w in res["warnings"])
    assert evaluate_case(_delay())["warnings"] == []


# ---- effective date -----------------------------------------------------------
def test_part_iv_takes_effect_on_15_feb_2023_not_on_the_revision_date():
    before = evaluate_case(_delay(scheduled_departure="2023-02-14T10:00", revised_departure="2023-02-14T17:00"))
    on = evaluate_case(_delay(scheduled_departure="2023-02-15T10:00", revised_departure="2023-02-15T17:00"))
    assert before["verdict"] == VERDICT_OUT_OF_SCOPE
    assert on["verdict"] != VERDICT_OUT_OF_SCOPE


# ---- cancellations: 3.3.2 / 3.3.3 ---------------------------------------------
def test_missed_connection_on_the_same_ticket_triggers_compensation_even_with_long_notice():
    long_notice = _cancel(cancellation_noticed_at="2026-12-01T09:00")
    assert "cash_compensation" not in _types(evaluate_case(long_notice))
    res = evaluate_case(_cancel(cancellation_noticed_at="2026-12-01T09:00", missed_connection_same_ticket=True))
    assert "cash_compensation" in _types(res)
    assert any("connecting flight" in c["conclusion"] for c in res["clauses"])


def test_waiting_cancelled_passengers_get_meals_when_they_had_reported():
    assert "meals" in _types(evaluate_case(_cancel()))
    assert "meals" not in _types(evaluate_case(_cancel(checked_in_on_time=False)))
    res = evaluate_case(_cancel(checked_in_on_time=None))
    assert any("reported for the original flight" in m["item"] for m in res["missing_evidence"])


def test_no_contact_details_means_no_compensation_but_refund_and_meals_remain():
    res = evaluate_case(_cancel(contact_details_provided=False))
    assert "cash_compensation" not in _types(res)
    assert "refund_or_alternate" in _types(res) and "meals" in _types(res)
    assert any(c["clause"] == "Para 3.3.3" for c in res["clauses"])


def test_two_week_notice_gives_no_compensation_and_no_warning_noise():
    res = evaluate_case(_cancel(cancellation_noticed_at="2026-12-01T09:00"))
    assert "cash_compensation" not in _types(res)
    assert res["warnings"] == []


# ---- money ---------------------------------------------------------------------
def test_money_is_whole_rupees_and_every_entitlement_has_an_amount_key():
    res = evaluate_case(_cancel(basic_fare_inr=4000.99, fuel_surcharge_inr=0.5))
    comp = next(e for e in res["entitlements"] if e["type"] == "cash_compensation")
    assert comp["amount_inr"] == 4001 and isinstance(comp["amount_inr"], int)
    assert all("amount_inr" in e for e in res["entitlements"])


def test_connecting_leg_is_out_of_scope_with_a_pointer_to_the_right_type():
    res = evaluate_case(_delay(disruption_type="connecting_leg"))
    assert res["verdict"] == VERDICT_OUT_OF_SCOPE
    assert "missed connection" in res["clauses"][0]["conclusion"]


def test_denied_boarding_and_downgrade_no_longer_need_a_cause_or_block_time():
    res = evaluate_case({"flight": {"carrier_type": "indian", "disruption_type": "downgrade",
                                    "involuntary_downgrade": True, "is_domestic": True, "ticket_price_inr": 8000}})
    assert res["verdict"] in (VERDICT_ELIGIBLE, VERDICT_CONDITIONALLY_ELIGIBLE)
    assert res["verdict"] != VERDICT_INSUFFICIENT_INFO
