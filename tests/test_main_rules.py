from engine.rules import (
    VERDICT_CONDITIONALLY_ELIGIBLE,
    VERDICT_DISPUTED,
    VERDICT_ELIGIBLE,
    VERDICT_EXEMPTION_POSSIBLE,
    VERDICT_OUT_OF_SCOPE,
    evaluate_case,
)


def _base_delay_case(**overrides):
    flight = {
        "airline": "IndiGo",
        "flight_number": "6E-2041",
        "carrier_type": "indian",
        "is_domestic": True,
        "disruption_type": "delay",
        "scheduled_departure": "2026-12-18T10:00:00+05:30",
        "revised_departure": "2026-12-18T12:30:00+05:30",
        "block_time_minutes": 120,
        "stated_cause": "Operational delay",
        "cause_category": "operational",
        "checked_in_on_time": True,
        "payment_mode": "credit_card",
    }
    flight.update(overrides)
    return {
        "flight": flight,
        "evidence_types": ["boarding_pass", "delay_notice"],
    }


def test_exact_2h_boundary_for_short_block_time():
    # 119 minutes -> below 2h threshold
    case_119 = _base_delay_case(revised_departure="2026-12-18T11:59:00+05:30")
    res_119 = evaluate_case(case_119)
    assert res_119["computed"]["delay_minutes"] == 119
    assert not any(e["type"] == "meals" for e in res_119["entitlements"])

    # 120 minutes -> exact 2:00 boundary triggers meals
    case_120 = _base_delay_case(revised_departure="2026-12-18T12:00:00+05:30")
    res_120 = evaluate_case(case_120)
    assert res_120["verdict"] == VERDICT_ELIGIBLE
    assert res_120["computed"]["delay_minutes"] == 120
    assert any(e["type"] == "meals" for e in res_120["entitlements"])


def test_meal_thresholds_scale_with_block_time():
    # 3h block time (180 min) -> needs 3h (180 min) delay
    case_medium = _base_delay_case(
        block_time_minutes=180,
        revised_departure="2026-12-18T12:45:00+05:30",  # 165 min
    )
    assert not any(e["type"] == "meals" for e in evaluate_case(case_medium)["entitlements"])

    case_medium_hit = _base_delay_case(
        block_time_minutes=180,
        revised_departure="2026-12-18T13:00:00+05:30",  # 180 min
    )
    assert any(e["type"] == "meals" for e in evaluate_case(case_medium_hit)["entitlements"])

    # >5h block time (330 min) -> needs 4h (240 min) delay
    case_long = _base_delay_case(
        block_time_minutes=330,
        revised_departure="2026-12-18T14:00:00+05:30",  # 240 min
    )
    assert any(e["type"] == "meals" for e in evaluate_case(case_long)["entitlements"])


def test_exact_6h_boundary_and_midnight_night_window_hotel():
    # Scheduled 23:30 across midnight, delay exactly 6:00 (360 min) -> no hotel/refund yet
    case_360 = _base_delay_case(
        scheduled_departure="2026-12-18T23:30:00+05:30",
        revised_departure="2026-12-19T05:30:00+05:30",
    )
    res_360 = evaluate_case(case_360)
    assert res_360["computed"]["night_window"] is True
    assert res_360["computed"]["delay_minutes"] == 360
    assert not any(e["type"] == "hotel" for e in res_360["entitlements"])

    # Delay 6:01 (361 min) -> triggers hotel + refund/rebooking
    case_361 = _base_delay_case(
        scheduled_departure="2026-12-18T23:30:00+05:30",
        revised_departure="2026-12-19T05:31:00+05:30",
    )
    res_361 = evaluate_case(case_361)
    assert res_361["verdict"] == VERDICT_ELIGIBLE
    assert any(e["type"] == "hotel" for e in res_361["entitlements"])
    assert any(e["type"] == "refund_or_rebooking" for e in res_361["entitlements"])

    # Scheduled 02:30 (between 20:00 and 03:00) -> night window True
    case_early = _base_delay_case(
        scheduled_departure="2026-12-19T02:30:00+05:30",
        revised_departure="2026-12-19T08:45:00+05:30",
    )
    res_early = evaluate_case(case_early)
    assert res_early["computed"]["night_window"] is True
    assert any(e["type"] == "hotel" for e in res_early["entitlements"])


def test_fog_delay_exemption_keeps_refund_rights():
    case = _base_delay_case(
        stated_cause="Dense fog at Delhi IGI (CAT IIIB low visibility)",
        cause_category="extraordinary",
        revised_departure="2026-12-18T17:00:00+05:30",  # 7h delay
    )
    res = evaluate_case(case)
    assert res["verdict"] == VERDICT_EXEMPTION_POSSIBLE
    assert any(e["type"] == "refund_or_rebooking" for e in res["entitlements"])
    assert any("1.4" in c["clause"] for c in res["clauses"])


def test_ambiguous_third_party_outage_is_disputed():
    case = _base_delay_case(
        stated_cause="Third-party cloud / Azure check-in outage",
        cause_category="ambiguous_third_party",
        revised_departure="2026-12-18T14:00:00+05:30",
    )
    res = evaluate_case(case)
    assert res["verdict"] == VERDICT_DISPUTED


def test_operational_cancellation_under_24h_with_cap():
    case = {
        "flight": {
            "airline": "Air India",
            "flight_number": "AI-805",
            "carrier_type": "indian",
            "disruption_type": "cancellation",
            "scheduled_departure": "2026-12-19T09:00:00+05:30",
            "cancellation_noticed_at": "2026-12-19T05:00:00+05:30",  # 4h notice
            "block_time_minutes": 150,  # >2h -> cap 10,000
            "basic_fare_inr": 4200,
            "fuel_surcharge_inr": 800,
            "contact_details_provided": True,
            "checked_in_on_time": True,
            "alternate_offered": False,
            "cause_category": "operational",
            "stated_cause": "Crew rostering / operational",
            "payment_mode": "credit_card",
        },
        "evidence_types": ["boarding_pass", "cancellation_notice"],
    }
    res = evaluate_case(case)
    assert res["verdict"] == VERDICT_ELIGIBLE
    assert res["computed"]["compensation_cap_inr"] == 5000.0
    assert any(e["type"] == "cash_compensation" for e in res["entitlements"])


def test_cancellation_missing_contact_details_excludes_compensation():
    case = {
        "flight": {
            "airline": "SpiceJet",
            "flight_number": "SG-112",
            "carrier_type": "indian",
            "disruption_type": "cancellation",
            "scheduled_departure": "2026-12-19T09:00:00+05:30",
            "cancellation_noticed_at": "2026-12-19T06:00:00+05:30",
            "block_time_minutes": 90,
            "basic_fare_inr": 6000,
            "fuel_surcharge_inr": 1000,
            "contact_details_provided": False,
            "cause_category": "operational",
        },
        "evidence_types": ["ticket", "cancellation_notice"],
    }
    res = evaluate_case(case)
    assert not any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert any(e["type"] == "refund_or_alternate" for e in res["entitlements"])


def test_out_of_scope_foreign_carrier_and_denied_boarding():
    foreign_case = _base_delay_case(airline="Lufthansa", carrier_type="foreign")
    res_foreign = evaluate_case(foreign_case)
    assert res_foreign["verdict"] == VERDICT_OUT_OF_SCOPE
    assert "Not modeled in v1." in res_foreign["summary"]

    denied = _base_delay_case(disruption_type="connecting_leg")
    assert evaluate_case(denied)["verdict"] == VERDICT_OUT_OF_SCOPE


def test_event_sourced_as_of_evaluation_and_effective_date():
    case = {
        "flight": {
            "airline": "IndiGo",
            "flight_number": "6E-501",
            "carrier_type": "indian",
            "disruption_type": "delay",
            "scheduled_departure": "2026-12-18T14:00:00+05:30",
            "block_time_minutes": 120,
            "checked_in_on_time": True,
            "contact_details_provided": True,
            "basic_fare_inr": 5000,
            "fuel_surcharge_inr": 500,
        },
        "events": [
            {
                "timestamp": "2026-12-18T13:30:00+05:30",
                "type": "delay_notice",
                "details": {"revised_departure": "2026-12-18T16:30:00+05:30", "cause_category": "operational"},
            },
            {
                "timestamp": "2026-12-18T15:30:00+05:30",
                "type": "cancellation_notice",
                "details": {"noticed_at": "2026-12-18T15:30:00+05:30", "cause_category": "operational"},
            },
        ],
        "evidence_types": ["boarding_pass", "delay_notice"],
    }

    # As of 14:00 -> only delay_notice has occurred
    res_t1 = evaluate_case(case, as_of="2026-12-18T14:00:00+05:30")
    assert res_t1["computed"]["events_applied"] == 1
    assert any(e["type"] == "meals" for e in res_t1["entitlements"])

    # As of 16:00 -> cancellation_notice has also occurred
    res_t2 = evaluate_case(case, as_of="2026-12-18T16:00:00+05:30")
    assert res_t2["computed"]["events_applied"] == 2
    assert any(e["type"] == "refund_or_alternate" for e in res_t2["entitlements"])

    # Pre-Part II Rev. 3 date check
    old_case = _base_delay_case(scheduled_departure="2025-12-18T10:00:00+05:30")
    assert evaluate_case(old_case)["rules_effective"]["part_ii_active"] is False

def test_cancellation_missing_notice_timestamp_is_conditional_without_cash_comp():
    case = {
        "flight": {
            "airline": "IndiGo",
            "flight_number": "6E-900",
            "carrier_type": "indian",
            "disruption_type": "cancellation",
            "scheduled_departure": "2026-12-19T09:00:00+05:30",
            "block_time_minutes": 120,
            "basic_fare_inr": 4000,
            "fuel_surcharge_inr": 500,
            "contact_details_provided": True,
            "cause_category": "operational",
        },
        "evidence_types": ["ticket", "cancellation_notice"],
    }
    res = evaluate_case(case)
    assert res["computed"]["notice_hours"] is None
    assert not any(e["type"] == "cash_compensation" for e in res["entitlements"])
    assert res["verdict"] == VERDICT_CONDITIONALLY_ELIGIBLE


def test_decimal_fares_and_extraordinary_cancellation_still_report_missing_evidence():
    from decimal import Decimal

    case = {
        "flight": {
            "airline": "Air India",
            "flight_number": "AI-101",
            "carrier_type": "indian",
            "disruption_type": "cancellation",
            "scheduled_departure": "2026-12-19T09:00:00+05:30",
            "cancellation_noticed_at": "2026-12-19T05:00:00+05:30",
            "block_time_minutes": Decimal("150"),
            "basic_fare_inr": Decimal("3500"),
            "fuel_surcharge_inr": Decimal("500"),
            "cause_category": "extraordinary",
            "stated_cause": "Dense fog",
        },
        "evidence_types": [],
    }
    res = evaluate_case(case)
    assert res["verdict"] == VERDICT_EXEMPTION_POSSIBLE
    assert res["computed"]["compensation_cap_inr"] == 4000.0
    assert len(res["missing_evidence"]) >= 2