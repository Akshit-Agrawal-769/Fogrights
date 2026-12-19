"""Deterministic, table-driven DGCA passenger-rights rules engine.

Encodes:
- DGCA CAR Section 3, Series M, Part IV (Rev. 4, January 25, 2023):
  Facilities to be provided to passengers by airlines due to denied boarding,
  cancellation of flights and delays in flights.
- DGCA CAR Section 3, Series M, Part II (Rev. 3, effective March 26, 2026):
  Refund of airline tickets to passengers of public transport undertakings.

Pure Python, zero AWS dependencies, event-sourced over `events` up to `as_of`.
This module provides decision support only and is NOT legal advice.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

# Effective dates of encoded regulations
PART_IV_EFFECTIVE = datetime(2023, 1, 25, tzinfo=timezone.utc)
PART_II_REV3_EFFECTIVE = datetime(2026, 3, 26, tzinfo=timezone.utc)

# Table-driven meal & refreshment thresholds (DGCA CAR Sec 3, Ser M, Part IV, Para 3.4.1)
# (max_block_minutes_inclusive, required_delay_minutes_inclusive, label)
MEAL_THRESHOLDS: list[tuple[int | None, int, str]] = [
    (150, 120, "Block time <= 2h30m: delay >= 2 hours"),
    (300, 180, "Block time > 2h30m and <= 5h: delay >= 3 hours"),
    (None, 240, "Block time > 5h: delay >= 4 hours"),
]

# Table-driven cancellation compensation caps (DGCA CAR Sec 3, Ser M, Part IV, Para 3.3.1 / 3.3.2)
# (max_block_minutes_inclusive, max_inr, label)
CANCELLATION_COMP_CAPS: list[tuple[int | None, int, str]] = [
    (60, 5000, "Block time <= 1 hour: up to INR 5,000 or basic fare + fuel charge"),
    (120, 7500, "Block time > 1h and <= 2h: up to INR 7,500 or basic fare + fuel charge"),
    (None, 10000, "Block time > 2h: up to INR 10,000 or basic fare + fuel charge"),
]

# Refund timelines (DGCA CAR Sec 3, Ser M, Part II, Rev. 3)
REFUND_TIMELINE_TABLE: dict[str, str] = {
    "cash": "Immediate refund at the airline office where the ticket was purchased.",
    "credit_card": "Refund to the cardholder account within 7 days of cancellation.",
    "debit_card": "Refund to the cardholder account within 7 days of cancellation.",
    "upi": "Refund to the original payment source within 7 days of cancellation.",
    "agent": "Airline must ensure refund completion within 14 working days via travel agent/OTA.",
}

SUPPORTED_DISRUPTIONS = {"delay", "cancellation"}
UNSUPPORTED_DISRUPTIONS = {"denied_boarding", "downgrade", "connecting_leg"}

VERDICT_ELIGIBLE = "ELIGIBLE"
VERDICT_CONDITIONALLY_ELIGIBLE = "CONDITIONALLY_ELIGIBLE"
VERDICT_EXEMPTION_POSSIBLE = "EXEMPTION_POSSIBLE"
VERDICT_DISPUTED = "DISPUTED_CHECK_MANUALLY"
VERDICT_OUT_OF_SCOPE = "OUT_OF_SCOPE"


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return float(Decimal(raw))
        except InvalidOperation:
            return None
    return None


def _to_int(value: Any, default: int) -> int:
    num = _to_float(value)
    if num is None:
        return default
    return int(num)


def _is_night_schedule(scheduled_dt: datetime) -> bool:
    """Return True if scheduled departure is between 20:00 and 03:00 (inclusive of 03:00)."""
    hour = scheduled_dt.hour
    minute = scheduled_dt.minute
    if hour >= 20 or hour < 3:
        return True
    return hour == 3 and minute == 0


def _meal_threshold_minutes(block_minutes: int) -> tuple[int, str]:
    for max_block, req_delay, label in MEAL_THRESHOLDS:
        if max_block is None or block_minutes <= max_block:
            return req_delay, label
    return 240, MEAL_THRESHOLDS[-1][2]


def _cancellation_cap_inr(
    block_minutes: int,
    basic_fare: Any,
    fuel_surcharge: Any,
) -> tuple[float, str, bool]:
    cap_inr = 10000
    label = CANCELLATION_COMP_CAPS[-1][2]
    for max_block, amt, desc in CANCELLATION_COMP_CAPS:
        if max_block is None or block_minutes <= max_block:
            cap_inr = amt
            label = desc
            break

    fare_val = _to_float(basic_fare)
    fuel_val = _to_float(fuel_surcharge)
    if fare_val is not None and fuel_val is not None:
        fare_component = max(0.0, fare_val + fuel_val)
        return min(float(cap_inr), fare_component), label, True
    return float(cap_inr), label, False


def _reconstruct_state(case: dict[str, Any], as_of: datetime | None) -> dict[str, Any]:
    """Event-source flight disruption state up to `as_of`."""
    flight = dict(case.get("flight") or {})
    events = list(case.get("events") or [])

    parsed_events: list[tuple[datetime, int, dict[str, Any]]] = []
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            continue
        ev_dt = _parse_dt(ev.get("timestamp"))
        if ev_dt is None:
            continue
        if as_of is not None and ev_dt > as_of:
            continue
        parsed_events.append((ev_dt, idx, ev))

    parsed_events.sort(key=lambda pair: (pair[0], pair[1]))

    state: dict[str, Any] = {
        "airline": flight.get("airline", ""),
        "flight_number": flight.get("flight_number", ""),
        "carrier_type": str(flight.get("carrier_type") or "indian").strip().lower(),
        "disruption_type": str(flight.get("disruption_type") or "delay").strip().lower(),
        "scheduled_departure": flight.get("scheduled_departure"),
        "revised_departure": flight.get("revised_departure"),
        "cancellation_noticed_at": flight.get("cancellation_noticed_at"),
        "block_time_minutes": flight.get("block_time_minutes"),
        "stated_cause": flight.get("stated_cause", ""),
        "cause_category": str(flight.get("cause_category") or "operational").strip().lower(),
        "checked_in_on_time": flight.get("checked_in_on_time"),
        "contact_details_provided": flight.get("contact_details_provided"),
        "alternate_offered": flight.get("alternate_offered"),
        "alternate_refused": bool(flight.get("alternate_refused", False)),
        "basic_fare_inr": flight.get("basic_fare_inr"),
        "fuel_surcharge_inr": flight.get("fuel_surcharge_inr"),
        "taxes_fees_inr": flight.get("taxes_fees_inr"),
        "payment_mode": str(flight.get("payment_mode") or "credit_card").strip().lower(),
        "booked_via_agent": bool(flight.get("booked_via_agent", False)),
        "events_applied": len(parsed_events),
    }

    for ev_dt, _, ev in parsed_events:
        ev_type = str(ev.get("type") or "").strip().lower()
        details = ev.get("details") if isinstance(ev.get("details"), dict) else {}

        if ev_type == "delay_notice":
            if details.get("revised_departure"):
                state["revised_departure"] = details["revised_departure"]
            if details.get("stated_cause"):
                state["stated_cause"] = details["stated_cause"]
            if details.get("cause_category"):
                state["cause_category"] = str(details["cause_category"]).strip().lower()
        elif ev_type == "cancellation_notice":
            state["disruption_type"] = "cancellation"
            state["cancellation_noticed_at"] = details.get("noticed_at") or ev_dt.isoformat()
            if details.get("stated_cause"):
                state["stated_cause"] = details["stated_cause"]
            if details.get("cause_category"):
                state["cause_category"] = str(details["cause_category"]).strip().lower()
        elif ev_type == "cause_update":
            if details.get("stated_cause"):
                state["stated_cause"] = details["stated_cause"]
            if details.get("cause_category"):
                state["cause_category"] = str(details["cause_category"]).strip().lower()
        elif ev_type == "alternate_offer":
            state["alternate_offered"] = bool(details.get("alternate_offered", True))
            if "refused" in details:
                state["alternate_refused"] = bool(details["refused"])

    return state


def _collect_missing_evidence(
    state: dict[str, Any],
    uploaded_types: set[str],
    has_fare_breakup: bool,
) -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    if "boarding_pass" not in uploaded_types and "ticket" not in uploaded_types:
        missing.append(
            {
                "item": "Boarding pass or confirmed e-ticket",
                "reason": "Needed to prove confirmed booking and timely check-in (Para 3.4).",
            }
        )
    if "delay_notice" not in uploaded_types and "cancellation_notice" not in uploaded_types:
        missing.append(
            {
                "item": "Airline SMS / email notice or departure-board photo",
                "reason": "Establishes the airline's stated cause and notice timestamp.",
            }
        )
    if state["disruption_type"] == "cancellation" and not has_fare_breakup:
        missing.append(
            {
                "item": "Ticket fare breakup (basic fare + fuel surcharge)",
                "reason": "Required to compute the exact compensation cap under Para 3.3.1/3.3.2.",
            }
        )
    if state["checked_in_on_time"] is None and state["disruption_type"] == "delay":
        missing.append(
            {
                "item": "Check-in confirmation",
                "reason": "Delay facilities under Para 3.4 apply when the passenger checked in on time.",
            }
        )
    if state["contact_details_provided"] is None and state["disruption_type"] == "cancellation":
        missing.append(
            {
                "item": "Booking contact-detail confirmation",
                "reason": "Para 3.3.3 requires accurate contact details at booking for cancellation compensation.",
            }
        )
    return missing


def evaluate_case(case: dict[str, Any], as_of: str | None = None) -> dict[str, Any]:
    """Evaluate a passenger disruption case deterministically against DGCA CAR rules."""
    as_of_dt = _parse_dt(as_of)
    state = _reconstruct_state(case, as_of_dt)

    uploaded_types = {
        str(t).strip().lower()
        for t in (case.get("evidence_types") or [])
        if t
    }

    clauses: list[dict[str, str]] = []
    entitlements: list[dict[str, str]] = []

    sched_dt = _parse_dt(state["scheduled_departure"])
    ref_dt = sched_dt or as_of_dt
    part_ii_active = ref_dt >= PART_II_REV3_EFFECTIVE if ref_dt else True
    rules_effective = {
        "part_iv": "DGCA CAR Section 3, Series M, Part IV (Rev. 4, 2023-01-25)",
        "part_ii": "DGCA CAR Section 3, Series M, Part II (Rev. 3, 2026-03-26)",
        "part_ii_active": part_ii_active,
    }

    # 1. Scope checks
    if state["carrier_type"] == "foreign":
        clauses.append(
            {
                "clause": "Scope (v1)",
                "regulation": "FogRights Engine Scope",
                "fact_used": f"carrier_type={state['carrier_type']} ({state['airline'] or 'foreign carrier'})",
                "conclusion": "Not modeled in v1. Foreign carriers departing outside India or governed by foreign/bilateral regimes are out of scope.",
            }
        )
        return {
            "verdict": VERDICT_OUT_OF_SCOPE,
            "summary": "Not modeled in v1. Foreign carriers are outside the scope of this DGCA domestic/Indian-carrier v1 engine.",
            "rules_effective": rules_effective,
            "as_of": as_of_dt.isoformat() if as_of_dt else None,
            "computed": {},
            "clauses": clauses,
            "entitlements": [],
            "missing_evidence": [],
        }

    disruption = state["disruption_type"]
    if disruption in UNSUPPORTED_DISRUPTIONS or disruption not in SUPPORTED_DISRUPTIONS:
        clauses.append(
            {
                "clause": "Scope (v1)",
                "regulation": "FogRights Engine Scope",
                "fact_used": f"disruption_type={disruption}",
                "conclusion": f"Disruption type '{disruption}' is not modeled in v1; only delays and cancellations are supported.",
            }
        )
        return {
            "verdict": VERDICT_OUT_OF_SCOPE,
            "summary": f"Disruption type '{disruption}' is outside v1 scope. Please review manually.",
            "rules_effective": rules_effective,
            "as_of": as_of_dt.isoformat() if as_of_dt else None,
            "computed": {},
            "clauses": clauses,
            "entitlements": [],
            "missing_evidence": [],
        }

    block_minutes = max(0, _to_int(state["block_time_minutes"], 120))
    cause_cat = state["cause_category"]
    stated_cause = state["stated_cause"] or "Not specified"

    refund_note = (
        REFUND_TIMELINE_TABLE["agent"]
        if state["booked_via_agent"]
        else REFUND_TIMELINE_TABLE.get(state["payment_mode"], REFUND_TIMELINE_TABLE["credit_card"])
    )

    # 2. DELAY EVALUATION
    if disruption == "delay":
        rev_dt = _parse_dt(state["revised_departure"])
        delay_minutes = (
            max(0, int((rev_dt - sched_dt).total_seconds() // 60))
            if (sched_dt and rev_dt)
            else 0
        )
        night_window = _is_night_schedule(sched_dt) if sched_dt else False
        meal_req, meal_rule_label = _meal_threshold_minutes(block_minutes)

        computed = {
            "delay_minutes": delay_minutes,
            "block_time_minutes": block_minutes,
            "meal_threshold_minutes": meal_req,
            "night_window": night_window,
            "events_applied": state["events_applied"],
        }

        clauses.append(
            {
                "clause": "Para 3.4",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"disruption=delay, delay_minutes={delay_minutes}",
                "conclusion": "Delays do not carry cash compensation under DGCA CAR Part IV; only facilities and refund/rebooking rights apply.",
            }
        )

        if cause_cat == "extraordinary":
            clauses.append(
                {
                    "clause": "Para 1.4 & 1.5",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"stated_cause={stated_cause} (extraordinary)",
                    "conclusion": "Extraordinary circumstances (e.g., dense fog, severe weather, ATC) may exempt the airline from delay facilities/compensation, but do not erase refund and rebooking rights.",
                }
            )
            if delay_minutes > 360:
                clauses.append(
                    {
                        "clause": "Para 3.4.2",
                        "regulation": rules_effective["part_iv"],
                        "fact_used": f"delay_minutes={delay_minutes} (> 360 min / 6h)",
                        "conclusion": "For delays exceeding 6 hours, passenger may request an alternate flight within 6 hours or a full refund.",
                    }
                )
                entitlements.append(
                    {
                        "type": "refund_or_rebooking",
                        "label": "Full refund or alternate flight",
                        "details": f"Delay exceeds 6 hours. {refund_note}",
                        "caution": "Passenger may be entitled to full refund or alternate flight even when fog/weather is invoked.",
                    }
                )
            else:
                entitlements.append(
                    {
                        "type": "rebooking_support",
                        "label": "Rebooking / schedule tracking",
                        "details": "Keep delay notices; if delay crosses 6 hours, full refund or alternate flight rights trigger.",
                        "caution": "Airline may claim extraordinary circumstances exemption for meals/hotel.",
                    }
                )

            missing = _collect_missing_evidence(state, uploaded_types, True)
            return {
                "verdict": VERDICT_EXEMPTION_POSSIBLE,
                "summary": "The airline may claim an extraordinary-circumstances exemption (e.g., dense fog) for delay facilities, but refund and rebooking rights remain intact for qualifying delays.",
                "rules_effective": rules_effective,
                "as_of": as_of_dt.isoformat() if as_of_dt else None,
                "computed": computed,
                "clauses": clauses,
                "entitlements": entitlements,
                "missing_evidence": missing,
            }

        if cause_cat == "ambiguous_third_party":
            clauses.append(
                {
                    "clause": "Para 1.4 & 1.5",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"stated_cause={stated_cause} (ambiguous third-party outage)",
                    "conclusion": "Third-party IT/cloud outages are neither automatically exempt nor automatically non-exempt; requires manual assessment of airline reasonable measures.",
                }
            )
            if delay_minutes >= meal_req:
                entitlements.append(
                    {
                        "type": "meals",
                        "label": "Meals & refreshments (if non-exempt)",
                        "details": f"Delay {delay_minutes}m meets {meal_rule_label} (Para 3.4.1).",
                        "caution": "Passenger may be entitled if the airline cannot establish extraordinary circumstances.",
                    }
                )
            if delay_minutes > 360:
                entitlements.append(
                    {
                        "type": "refund_or_rebooking",
                        "label": "Full refund or alternate flight",
                        "details": f"Delay exceeds 6 hours (Para 3.4.2). {refund_note}",
                        "caution": "Passenger may be entitled to full refund or alternate flight.",
                    }
                )
            missing = _collect_missing_evidence(state, uploaded_types, True)
            return {
                "verdict": VERDICT_DISPUTED,
                "summary": "Cause is an ambiguous third-party outage. Exemption is disputed and requires manual review of whether the airline took all reasonable measures.",
                "rules_effective": rules_effective,
                "as_of": as_of_dt.isoformat() if as_of_dt else None,
                "computed": computed,
                "clauses": clauses,
                "entitlements": entitlements,
                "missing_evidence": missing,
            }

        # Operational delay
        if delay_minutes >= meal_req:
            clauses.append(
                {
                    "clause": "Para 3.4.1",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"delay_minutes={delay_minutes}, {meal_rule_label}",
                    "conclusion": "Passenger may be entitled to free meals and refreshments.",
                }
            )
            entitlements.append(
                {
                    "type": "meals",
                    "label": "Meals & refreshments",
                    "details": meal_rule_label,
                    "caution": "Subject to timely check-in (Para 3.4).",
                }
            )

        if delay_minutes > 360:
            clauses.append(
                {
                    "clause": "Para 3.4.2",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"delay_minutes={delay_minutes} (> 360 min)",
                    "conclusion": "Passenger may be entitled to an alternate flight within 6 hours or a full refund.",
                }
            )
            entitlements.append(
                {
                    "type": "refund_or_rebooking",
                    "label": "Alternate flight or full refund",
                    "details": f"Delay > 6 hours. {refund_note}",
                    "caution": "No forced credit shell (Part II Rev. 3).",
                }
            )

        hotel_triggered = (night_window and delay_minutes > 360) or (delay_minutes > 1440)
        if hotel_triggered:
            reason = (
                "Scheduled between 20:00 and 03:00 with delay > 6 hours"
                if night_window and delay_minutes > 360
                else "Delay > 24 hours"
            )
            clauses.append(
                {
                    "clause": "Para 3.4.3",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"night_window={night_window}, delay_minutes={delay_minutes}",
                    "conclusion": f"{reason}: passenger may be entitled to free hotel accommodation and transfers.",
                }
            )
            entitlements.append(
                {
                    "type": "hotel",
                    "label": "Hotel accommodation & transfers",
                    "details": reason,
                    "caution": "Subject to timely check-in.",
                }
            )

        if not entitlements:
            clauses.append(
                {
                    "clause": "Para 3.4.1",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": f"delay_minutes={delay_minutes} (< {meal_req}m threshold)",
                    "conclusion": "Delay has not yet crossed the meal/refreshment threshold for this block time.",
                }
            )

        missing = _collect_missing_evidence(state, uploaded_types, True)
        if not entitlements:
            verdict = VERDICT_CONDITIONALLY_ELIGIBLE
            summary = "Delay is currently below DGCA facility thresholds; monitor for further delay."
        elif missing or state["checked_in_on_time"] is not True:
            verdict = VERDICT_CONDITIONALLY_ELIGIBLE
            summary = "Passenger may be entitled to DGCA delay facilities/refund, subject to confirming check-in and uploading missing evidence."
        else:
            verdict = VERDICT_ELIGIBLE
            summary = "Passenger may be entitled to the listed DGCA delay facilities and/or refund/rebooking options."

        return {
            "verdict": verdict,
            "summary": summary,
            "rules_effective": rules_effective,
            "as_of": as_of_dt.isoformat() if as_of_dt else None,
            "computed": computed,
            "clauses": clauses,
            "entitlements": entitlements,
            "missing_evidence": missing,
        }

    # 3. CANCELLATION EVALUATION
    noticed_dt = _parse_dt(state["cancellation_noticed_at"])
    has_notice_timestamp = noticed_dt is not None and sched_dt is not None
    notice_hours = (
        max(0.0, (sched_dt - noticed_dt).total_seconds() / 3600.0)
        if has_notice_timestamp
        else 0.0
    )

    cap_inr, cap_label, has_fare_breakup = _cancellation_cap_inr(
        block_minutes,
        state["basic_fare_inr"],
        state["fuel_surcharge_inr"],
    )

    computed = {
        "notice_hours": round(notice_hours, 2) if has_notice_timestamp else None,
        "block_time_minutes": block_minutes,
        "compensation_cap_inr": cap_inr,
        "has_fare_breakup": has_fare_breakup,
        "events_applied": state["events_applied"],
    }

    clauses.append(
        {
            "clause": "Para 3.3.2 & Part II Rev. 3",
            "regulation": f"{rules_effective['part_iv']} / {rules_effective['part_ii']}",
            "fact_used": f"disruption=cancellation, notice_hours={computed['notice_hours']}",
            "conclusion": "Passenger may choose a full refund (with statutory taxes/UDF/ADF/PSF) or an alternate flight.",
        }
    )
    entitlements.append(
        {
            "type": "refund_or_alternate",
            "label": "Full refund or alternate flight",
            "details": f"{refund_note} Statutory taxes (UDF/ADF/PSF) must be refunded; no forced credit shell.",
            "caution": "Applies regardless of notice period or cause.",
        }
    )

    missing = _collect_missing_evidence(state, uploaded_types, has_fare_breakup)

    if cause_cat == "extraordinary":
        clauses.append(
            {
                "clause": "Para 3.3.4 & 1.4/1.5",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"stated_cause={stated_cause} (extraordinary)",
                "conclusion": "Extraordinary circumstances may exempt cash compensation, though full refund or alternate flight still applies.",
            }
        )
        return {
            "verdict": VERDICT_EXEMPTION_POSSIBLE,
            "summary": "Airline may claim extraordinary circumstances to exempt cash compensation, but full refund or alternate flight rights still apply.",
            "rules_effective": rules_effective,
            "as_of": as_of_dt.isoformat() if as_of_dt else None,
            "computed": computed,
            "clauses": clauses,
            "entitlements": entitlements,
            "missing_evidence": missing,
        }

    if cause_cat == "ambiguous_third_party":
        clauses.append(
            {
                "clause": "Para 3.3.4 & 1.4/1.5",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"stated_cause={stated_cause} (ambiguous third-party outage)",
                "conclusion": "Third-party outage exemption is ambiguous and requires manual review.",
            }
        )
        return {
            "verdict": VERDICT_DISPUTED,
            "summary": "Cancellation cause is an ambiguous third-party outage; compensation eligibility requires manual review, while refund/alternate flight remains available.",
            "rules_effective": rules_effective,
            "as_of": as_of_dt.isoformat() if as_of_dt else None,
            "computed": computed,
            "clauses": clauses,
            "entitlements": entitlements,
            "missing_evidence": missing,
        }

    comp_eligible = False
    if not has_notice_timestamp:
        clauses.append(
            {
                "clause": "Para 3.3.1 / 3.3.2",
                "regulation": rules_effective["part_iv"],
                "fact_used": "cancellation_noticed_at=missing",
                "conclusion": "Notice timestamp is missing; cash compensation cannot be verified until notice time is documented.",
            }
        )
    elif notice_hours >= 336:
        clauses.append(
            {
                "clause": "Para 3.3.1",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"notice_hours={round(notice_hours, 2)} (>= 336h / 14 days)",
                "conclusion": "Notice given >= 2 weeks ahead: no cash compensation, only refund or alternate flight.",
            }
        )
    elif notice_hours >= 24:
        clauses.append(
            {
                "clause": "Para 3.3.1",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"notice_hours={round(notice_hours, 2)} (24h to 14 days)",
                "conclusion": "Notice given 24h to 2 weeks ahead: alternate flight within 2 hours of scheduled departure or full refund; compensation applies if no qualifying alternate flight is provided.",
            }
        )
        if not state["alternate_offered"]:
            comp_eligible = True
    else:
        clauses.append(
            {
                "clause": "Para 3.3.2",
                "regulation": rules_effective["part_iv"],
                "fact_used": f"notice_hours={round(notice_hours, 2)} (< 24h)",
                "conclusion": f"Notice < 24 hours: passenger may be entitled to cash compensation ({cap_label}) in addition to refund/alternate flight.",
            }
        )
        comp_eligible = True

    if comp_eligible:
        if state["contact_details_provided"] is False:
            clauses.append(
                {
                    "clause": "Para 3.3.3",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": "contact_details_provided=False",
                    "conclusion": "Passenger did not provide accurate contact details at booking; cash compensation is excluded.",
                }
            )
            comp_eligible = False
        elif state["alternate_refused"]:
            clauses.append(
                {
                    "clause": "Para 3.3.4",
                    "regulation": rules_effective["part_iv"],
                    "fact_used": "alternate_refused=True",
                    "conclusion": "Passenger refused offered alternate travel arrangement; cash compensation may be excluded.",
                }
            )
            comp_eligible = False
        else:
            entitlements.append(
                {
                    "type": "cash_compensation",
                    "label": f"Cash compensation (up to INR {int(cap_inr):,})",
                    "details": cap_label,
                    "caution": "Subject to accurate contact details at booking (Para 3.3.3) and fare breakup verification.",
                }
            )

    if missing or not has_notice_timestamp or (comp_eligible and state["contact_details_provided"] is not True):
        verdict = VERDICT_CONDITIONALLY_ELIGIBLE
        summary = "Passenger may be entitled to cancellation refund/alternate flight and potential compensation, subject to verifying missing evidence/conditions."
    else:
        verdict = VERDICT_ELIGIBLE
        summary = "Passenger may be entitled to cancellation refund/alternate flight and applicable DGCA compensation."

    return {
        "verdict": verdict,
        "summary": summary,
        "rules_effective": rules_effective,
        "as_of": as_of_dt.isoformat() if as_of_dt else None,
        "computed": computed,
        "clauses": clauses,
        "entitlements": entitlements,
        "missing_evidence": missing,
    }