"""Regression tests for the v2 engine: no silent defaults, IST handling, vague causes."""

import copy

from engine.rules import (
    VERDICT_CONDITIONALLY_ELIGIBLE,
    VERDICT_DISPUTED,
    VERDICT_ELIGIBLE,
    VERDICT_INSUFFICIENT_INFO,
    VERDICT_NO_ENTITLEMENT_YET,
    VERDICT_OUT_OF_SCOPE,
    evaluate_case,
)

EVIDENCE = ["boarding_pass", "delay_notice", "cancellation_notice"]


def _delay(**over):
    flight = {
        "airline": "IndiGo",
        "carrier_type": "indian",
        "is_domestic": True,
        "disruption_type": "delay",
        "scheduled_departure": "2026-12-18T10:00",
        "revised_departure": "2026-12-18T13:00",
        "block_time_minutes": 120,
        "cause_category": "operational",
        "stated_cause": "Aircraft late arrival",
        "checked_in_on_time": True,
        "payment_mode": "credit_card",
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _cancel(**over):
    flight = {
        "airline": "Air India",
        "carrier_type": "indian",
        "disruption_type": "cancellation",
        "scheduled_departure": "2026-12-20T09:00",
        "cancellation_noticed_at": "2026-12-18T09:00",  # 48h notice
        "block_time_minutes": 120,
        "cause_category": "operational",
        "stated_cause": "Crew rostering",
        "basic_fare_inr": 4000,
        "fuel_surcharge_inr": 500,
        "contact_details_provided": True,
        "payment_mode": "credit_card",
    }
    flight.update(over)
    return {"flight": flight, "evidence_types": list(EVIDENCE)}


def _drop(case, key):
    case = copy.deepcopy(case)
    case["flight"].pop(key, None)
    return case


# ---- no silent defaults -------------------------------------------------------
def test_missing_block_time_is_insufficient_info_not_a_guess():
    res = evaluate_case(_drop(_delay(), "block_time_minutes"))
    assert res["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert [m["field"] for m in res["missing_inputs"]] == ["block_time_minutes"]
    assert res["entitlements"] == []


def test_missing_times_are_not_treated_as_zero_delay():
    res = evaluate_case(_drop(_drop(_delay(), "scheduled_departure"), "revised_departure"))
    assert res["verdict"] == VERDICT_INSUFFICIENT_INFO
    fields = {m["field"] for m in res["missing_inputs"]}
    assert {"scheduled_departure", "revised_departure"} <= fields
    assert not any("has not crossed" in c["conclusion"] for c in res["clauses"])


def test_missing_cause_is_not_defaulted_to_operational():
    res = evaluate_case(_drop(_delay(), "cause_category"))
    assert res["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert [m["field"] for m in res["missing_inputs"]] == ["cause_category"]


def test_missing_carrier_or_disruption_type_is_insufficient_info():
    assert evaluate_case(_drop(_delay(), "carrier_type"))["verdict"] == VERDICT_INSUFFICIENT_INFO
    assert evaluate_case(_drop(_delay(), "disruption_type"))["verdict"] == VERDICT_INSUFFICIENT_INFO


def test_zero_or_blank_block_time_is_missing():
    for bad in (0, "", None, "abc", -5):
        assert evaluate_case(_delay(block_time_minutes=bad))["verdict"] == VERDICT_INSUFFICIENT_INFO


# ---- vague / unspecified cause ----------------------------------------------
def test_generic_operational_reasons_is_disputed_with_burden_of_proof_clause():
    res = evaluate_case(_delay(stated_cause="Operational reasons", revised_departure="2026-12-18T13:00"))
    assert res["verdict"] == VERDICT_DISPUTED
    assert any("3.4.5" in c["clause"] for c in res["clauses"])
    meals = [e for e in res["entitlements"] if e["type"] == "meals"]
    assert meals and "if non-exempt" in meals[0]["label"]


def test_explicit_unspecified_cancellation_is_disputed_but_keeps_refund():
    res = evaluate_case(_cancel(cause_category="unspecified", stated_cause=""))
    assert res["verdict"] == VERDICT_DISPUTED
    assert any(e["type"] == "refund_or_alternate" for e in res["entitlements"])
    assert not any(e["type"] == "cash_compensation" for e in res["entitlements"])


def test_specific_operational_cause_is_not_treated_as_vague():
    res = evaluate_case(_delay(stated_cause="Crew duty time limitation"))
    assert res["verdict"] != VERDICT_DISPUTED


# ---- IST handling -----------------------------------------------------------
def test_night_window_uses_ist_even_when_timestamps_arrive_as_utc():
    # 15:00Z == 20:30 IST -> inside the 20:00-03:00 window
    res = evaluate_case(_delay(scheduled_departure="2026-12-18T15:00:00Z",
                               revised_departure="2026-12-18T22:30:00Z"))
    assert res["computed"]["night_window"] is True
    assert any(e["type"] == "hotel" for e in res["entitlements"])


def test_night_window_boundaries_in_ist():
    # 21:30Z == 03:00 IST (inclusive), 21:31Z == 03:01 IST (outside)
    assert evaluate_case(_delay(scheduled_departure="2026-12-18T21:30:00Z",
                                revised_departure="2026-12-19T05:00:00Z"))["computed"]["night_window"] is True
    assert evaluate_case(_delay(scheduled_departure="2026-12-18T21:31:00Z",
                                revised_departure="2026-12-19T05:00:00Z"))["computed"]["night_window"] is False
    # naive timestamps are read as IST wall clock
    assert evaluate_case(_delay(scheduled_departure="2026-12-18T19:59",
                                revised_departure="2026-12-19T03:00"))["computed"]["night_window"] is False
    assert evaluate_case(_delay(scheduled_departure="2026-12-18T20:00",
                                revised_departure="2026-12-19T03:00"))["computed"]["night_window"] is True


def test_delay_minutes_identical_across_offset_notations():
    a = evaluate_case(_delay(scheduled_departure="2026-12-18T10:00+05:30", revised_departure="2026-12-18T12:00+05:30"))
    b = evaluate_case(_delay(scheduled_departure="2026-12-18T04:30Z", revised_departure="2026-12-18T06:30Z"))
    c = evaluate_case(_delay(scheduled_departure="2026-12-18T10:00", revised_departure="2026-12-18T12:00"))
    assert a["computed"]["delay_minutes"] == b["computed"]["delay_minutes"] == c["computed"]["delay_minutes"] == 120


# ---- verdict semantics ------------------------------------------------------
def test_below_threshold_delay_is_not_conditionally_eligible():
    res = evaluate_case(_delay(revised_departure="2026-12-18T11:30"))  # 90 min
    assert res["verdict"] == VERDICT_NO_ENTITLEMENT_YET
    assert res["entitlements"] == []


# ---- cancellation conditions ------------------------------------------------
def test_mid_notice_tier_is_refund_or_alternate_only_with_an_ambiguity_warning():
    res = evaluate_case(_cancel())  # 48h notice: CAR 3.3.1 "alternate flight or refund"
    assert not any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert any(e["type"] == "refund_or_alternate" for e in res["entitlements"])
    assert any("unclear" in w for w in res["warnings"])
    assert res["verdict"] == VERDICT_ELIGIBLE


SHORT_NOTICE = "2026-12-20T05:00"  # 4h before the 09:00 departure


def test_short_notice_unknown_alternate_gives_compensation_but_flags_the_open_point():
    res = evaluate_case(_cancel(cancellation_noticed_at=SHORT_NOTICE, checked_in_on_time=True))
    assert any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE
    assert any("alternate flight" in m["item"].lower() for m in res["missing_evidence"])


def test_short_notice_alternate_not_offered_gives_compensation():
    res = evaluate_case(_cancel(cancellation_noticed_at=SHORT_NOTICE, alternate_offered=False, checked_in_on_time=True))
    assert any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert res["verdict"] == VERDICT_ELIGIBLE


def test_short_notice_acceptable_alternate_provided_means_no_compensation():
    res = evaluate_case(_cancel(cancellation_noticed_at=SHORT_NOTICE, alternate_offered=True, checked_in_on_time=True))
    assert not any(e["type"] == "cash_compensation" for e in res["entitlements"])


def test_refused_alternate_keeps_compensation_but_asks_whether_it_was_acceptable():
    res = evaluate_case(_cancel(cancellation_noticed_at=SHORT_NOTICE, alternate_offered=True,
                                alternate_refused=True, checked_in_on_time=True))
    assert any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert any("acceptable" in m["item"].lower() for m in res["missing_evidence"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE
    assert not any(c["clause"] == "Para 3.3.4" for c in res["clauses"])


def test_blank_or_zero_fares_do_not_zero_out_the_cap():
    for fare, fuel in ((None, None), (0, 0), ("", "")):
        res = evaluate_case(_cancel(cancellation_noticed_at="2026-12-20T05:00",
                                    basic_fare_inr=fare, fuel_surcharge_inr=fuel))
        assert res["computed"]["has_fare_breakup"] is False
        assert res["computed"]["compensation_cap_inr"] == 7500.0


# ---- refund notes -----------------------------------------------------------
def _refund_detail(case):
    res = evaluate_case(case)
    return next(e["details"] for e in res["entitlements"] if "refund" in e["type"])


def test_only_encoded_payment_modes_get_a_specific_timeline():
    assert "7 days" in _refund_detail(_cancel(payment_mode="credit_card"))
    assert "14 working days" in _refund_detail(_cancel(payment_mode="agent"))
    assert "immediate refund" in _refund_detail(_cancel(payment_mode="cash")).lower()
    for mode in ("netbanking", "upi", "debit_card", None):
        note = _refund_detail(_cancel(payment_mode=mode))
        assert "not specified or not encoded" in note


def test_part_ii_not_in_force_does_not_claim_rev3_timelines():
    case = _cancel(scheduled_departure="2026-02-20T09:00", cancellation_noticed_at="2026-02-18T09:00")
    res = evaluate_case(case)
    assert res["rules_effective"]["part_ii_active"] is False
    assert "not in force" in _refund_detail(case)


def test_scheduled_before_part_iv_revision_is_out_of_scope():
    res = evaluate_case(_delay(scheduled_departure="2022-12-18T10:00", revised_departure="2022-12-18T13:00"))
    assert res["verdict"] == VERDICT_OUT_OF_SCOPE
