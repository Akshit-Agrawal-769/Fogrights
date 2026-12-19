"""Deterministic, table-driven DGCA passenger-rights rules engine.

Encodes:
- DGCA CAR Section 3, Series M, Part IV (Rev. 4, January 25, 2023):
  Facilities to be provided to passengers by airlines due to denied boarding,
  cancellation of flights and delays in flights.
- DGCA CAR Section 3, Series M, Part II (Rev. 3, effective March 26, 2026):
  Refund of airline tickets to passengers of public transport undertakings.

Design rules (v2):
- Pure Python, zero AWS dependencies, event-sourced over `events` up to `as_of`.
- NO silent defaults for legally material facts. Anything the engine needs but
  was not supplied is reported in `missing_inputs`; if it blocks a safe verdict
  the result is INSUFFICIENT_INFO instead of a guess.
- All clock times are read in IST (UTC+05:30). Naive timestamps are assumed to
  be IST; timestamps with an offset (e.g. "Z") are converted to IST first, so
  the 20:00-03:00 night window is always evaluated on the Indian wall clock.

Clause numbers and thresholds must be verified against the official CAR PDFs
(see docs/rules-sources.md). This module is decision support, NOT legal advice.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST

PART_IV_EFFECTIVE = datetime(2023, 1, 25, tzinfo=IST)
PART_II_REV3_EFFECTIVE = datetime(2026, 3, 26, tzinfo=IST)

# (max_block_minutes_inclusive, required_delay_minutes_inclusive, label)
MEAL_THRESHOLDS: list[tuple[int | None, int, str]] = [
    (150, 120, "Block time <= 2h30m: delay >= 2 hours"),
    (300, 180, "Block time > 2h30m and <= 5h: delay >= 3 hours"),
    (None, 240, "Block time > 5h: delay >= 4 hours"),
]

# (max_block_minutes_inclusive, max_inr, label)
CANCELLATION_COMP_CAPS: list[tuple[int | None, int, str]] = [
    (60, 5000, "Block time <= 1 hour: up to INR 5,000 or basic fare + fuel charge"),
    (120, 7500, "Block time > 1h and <= 2h: up to INR 7,500 or basic fare + fuel charge"),
    (None, 10000, "Block time > 2h: up to INR 10,000 or basic fare + fuel charge"),
]

# Refund timelines that are explicitly encoded from Part II Rev. 3 (3(a)-(c)).
# Any other payment mode (UPI, debit card, net banking, unknown) gets the generic note.
REFUND_TIMELINE_TABLE: dict[str, str] = {
    "cash": "Immediate refund at the airline office where the ticket was purchased (Part II Rev. 3, 3(b)).",
    "credit_card": "Refund to the credit card account within 7 days (Part II Rev. 3, 3(a)).",
    "agent": "Airline remains responsible; refund within 14 working days for travel-agent/OTA bookings (Part II Rev. 3, 3(c)).",
}
GENERIC_REFUND_NOTE = (
    "Refund timeline depends on how the ticket was paid (Part II Rev. 3: credit card within 7 days, "
    "cash immediately at the airline office, travel agent/OTA within 14 working days). "
    "Payment mode not specified or not encoded; check Part II 3(a)-(c)."
)
PRE_REV3_REFUND_NOTE = (
    "Part II Rev. 3 was not in force on the scheduled date; refund timelines for earlier revisions "
    "are not encoded. Check the revision that applied on that date."
)

CARRIER_TYPES = {"indian", "foreign"}
CAUSE_CATEGORIES = {"extraordinary", "operational", "ambiguous_third_party", "unspecified"}
SUPPORTED_DISRUPTIONS = {"delay", "cancellation"}
UNSUPPORTED_DISRUPTIONS = {"denied_boarding", "downgrade", "connecting_leg"}

# Generic reasons that do not let anyone classify the cause (treated as "unspecified").
VAGUE_CAUSE_PHRASES = {
    "operational",
    "operational reason",
    "operational reasons",
    "operational issue",
    "operational issues",
    "operational exigencies",
    "operational exigency",
    "unavoidable reasons",
}

VERDICT_ELIGIBLE = "ELIGIBLE"
VERDICT_CONDITIONALLY_ELIGIBLE = "CONDITIONALLY_ELIGIBLE"
VERDICT_EXEMPTION_POSSIBLE = "EXEMPTION_POSSIBLE"
VERDICT_DISPUTED = "DISPUTED_CHECK_MANUALLY"
VERDICT_OUT_OF_SCOPE = "OUT_OF_SCOPE"
VERDICT_INSUFFICIENT_INFO = "INSUFFICIENT_INFO"
VERDICT_NO_ENTITLEMENT_YET = "NO_ENTITLEMENT_YET"

DISPUTED_CAUSES = {"ambiguous_third_party", "unspecified"}


# --------------------------------------------------------------------------- parsing
def _parse_dt(value: Any) -> datetime | None:
    """Parse to an aware datetime in IST. Naive input is read as IST."""
    if isinstance(value, datetime):
        dt = value
    else:
        if not value or not isinstance(value, str):
            return None
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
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


def _to_positive_int(value: Any) -> int | None:
    num = _to_float(value)
    if num is None or num <= 0:
        return None
    return int(num)


def _tri(value: Any) -> bool | None:
    """True / False / None (unknown)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in {"yes", "true", "1", "y"}:
            return True
        if raw in {"no", "false", "0", "n"}:
            return False
    return None


def _clean_enum(value: Any, allowed: set[str]) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower()
    return raw if raw in allowed else None


def _clean_str(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _is_vague_cause(text: str) -> bool:
    return text.strip().lower().rstrip(".") in VAGUE_CAUSE_PHRASES


def _is_night_schedule(scheduled_dt: datetime) -> bool:
    """True if scheduled departure (IST wall clock) is 20:00-03:00 inclusive of 03:00."""
    local = scheduled_dt.astimezone(IST)
    if local.hour >= 20 or local.hour < 3:
        return True
    return local.hour == 3 and local.minute == 0


def _meal_threshold_minutes(block_minutes: int) -> tuple[int, str]:
    for max_block, req_delay, label in MEAL_THRESHOLDS:
        if max_block is None or block_minutes <= max_block:
            return req_delay, label
    return MEAL_THRESHOLDS[-1][1], MEAL_THRESHOLDS[-1][2]


def _cancellation_cap_inr(
    block_minutes: int, basic_fare: Any, fuel_surcharge: Any
) -> tuple[float, str, bool]:
    cap_inr, label = CANCELLATION_COMP_CAPS[-1][1], CANCELLATION_COMP_CAPS[-1][2]
    for max_block, amt, desc in CANCELLATION_COMP_CAPS:
        if max_block is None or block_minutes <= max_block:
            cap_inr, label = amt, desc
            break

    fare_val = _to_float(basic_fare)
    fuel_val = _to_float(fuel_surcharge)
    if fare_val is not None and fuel_val is not None and (fare_val + fuel_val) > 0:
        return min(float(cap_inr), fare_val + fuel_val), label, True
    return float(cap_inr), label, False


# --------------------------------------------------------------------------- state
def _reconstruct_state(case: dict[str, Any], as_of: datetime | None) -> dict[str, Any]:
    """Event-source flight disruption state up to `as_of`. No defaults are injected."""
    flight = case.get("flight") if isinstance(case.get("flight"), dict) else {}
    events = case.get("events") if isinstance(case.get("events"), list) else []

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
        "airline": _clean_str(flight.get("airline")),
        "flight_number": _clean_str(flight.get("flight_number")),
        "carrier_type_raw": _clean_str(flight.get("carrier_type")).lower(),
        "carrier_type": _clean_enum(flight.get("carrier_type"), CARRIER_TYPES),
        "disruption_raw": _clean_str(flight.get("disruption_type")).lower(),
        "disruption_type": None,
        "scheduled_departure": flight.get("scheduled_departure"),
        "revised_departure": flight.get("revised_departure"),
        "cancellation_noticed_at": flight.get("cancellation_noticed_at"),
        "block_time_minutes": _to_positive_int(flight.get("block_time_minutes")),
        "stated_cause": _clean_str(flight.get("stated_cause")),
        "cause_category": _clean_enum(flight.get("cause_category"), CAUSE_CATEGORIES),
        "checked_in_on_time": _tri(flight.get("checked_in_on_time")),
        "contact_details_provided": _tri(flight.get("contact_details_provided")),
        "alternate_offered": _tri(flight.get("alternate_offered")),
        "alternate_refused": _tri(flight.get("alternate_refused")) is True,
        "basic_fare_inr": flight.get("basic_fare_inr"),
        "fuel_surcharge_inr": flight.get("fuel_surcharge_inr"),
        "payment_mode": _clean_str(flight.get("payment_mode")).lower() or None,
        "booked_via_agent": _tri(flight.get("booked_via_agent")) is True,
        "events_applied": len(parsed_events),
    }
    if state["disruption_raw"] in SUPPORTED_DISRUPTIONS | UNSUPPORTED_DISRUPTIONS:
        state["disruption_type"] = state["disruption_raw"]

    for ev_dt, _, ev in parsed_events:
        ev_type = _clean_str(ev.get("type")).lower()
        details = ev.get("details") if isinstance(ev.get("details"), dict) else {}
        new_cause_cat = _clean_enum(details.get("cause_category"), CAUSE_CATEGORIES)

        if ev_type == "delay_notice":
            if details.get("revised_departure"):
                state["revised_departure"] = details["revised_departure"]
        elif ev_type == "cancellation_notice":
            state["disruption_type"] = "cancellation"
            state["disruption_raw"] = "cancellation"
            state["cancellation_noticed_at"] = details.get("noticed_at") or ev_dt.isoformat()
        elif ev_type == "alternate_offer":
            state["alternate_offered"] = _tri(details.get("alternate_offered", True))
            if "refused" in details:
                state["alternate_refused"] = _tri(details["refused"]) is True

        if ev_type in {"delay_notice", "cancellation_notice", "cause_update"}:
            if details.get("stated_cause"):
                state["stated_cause"] = _clean_str(details["stated_cause"])
            if new_cause_cat:
                state["cause_category"] = new_cause_cat

    # A generic reason ("operational reasons") cannot be classified; do not guess.
    if state["cause_category"] == "operational" and _is_vague_cause(state["stated_cause"]):
        state["cause_category"] = "unspecified"
        state["cause_downgraded_from_vague_text"] = True
    return state


def _refund_note(state: dict[str, Any], part_ii_active: bool) -> str:
    if not part_ii_active:
        return PRE_REV3_REFUND_NOTE
    if state["booked_via_agent"] or state["payment_mode"] == "agent":
        return REFUND_TIMELINE_TABLE["agent"]
    return REFUND_TIMELINE_TABLE.get(state["payment_mode"] or "", GENERIC_REFUND_NOTE)


def _collect_missing_evidence(
    state: dict[str, Any], uploaded_types: set[str], has_fare_breakup: bool
) -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    if "boarding_pass" not in uploaded_types and "ticket" not in uploaded_types:
        missing.append({
            "item": "Boarding pass or confirmed e-ticket",
            "reason": "Needed to prove confirmed booking and timely check-in (Para 3.4).",
        })
    if "delay_notice" not in uploaded_types and "cancellation_notice" not in uploaded_types:
        missing.append({
            "item": "Airline SMS / email notice or departure-board photo",
            "reason": "Establishes the airline's stated cause and notice timestamp.",
        })
    if state["disruption_type"] == "cancellation" and not has_fare_breakup:
        missing.append({
            "item": "Ticket fare breakup (basic fare + fuel surcharge)",
            "reason": "Required to compute the exact compensation cap under Para 3.3.1/3.3.2.",
        })
    if state["checked_in_on_time"] is None and state["disruption_type"] == "delay":
        missing.append({
            "item": "Check-in confirmation",
            "reason": "Delay facilities under Para 3.4 apply when the passenger checked in on time.",
        })
    if state["contact_details_provided"] is None and state["disruption_type"] == "cancellation":
        missing.append({
            "item": "Booking contact-detail confirmation",
            "reason": "Para 3.3.3 requires accurate contact details at booking for cancellation compensation.",
        })
    return missing


def _missing_inputs(state: dict[str, Any], disruption: str, sched_dt: datetime | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def need(field: str, label: str, reason: str) -> None:
        out.append({"field": field, "label": label, "reason": reason})

    if sched_dt is None:
        need("scheduled_departure", "Scheduled departure time",
             "Every threshold is measured from the originally scheduled departure.")
    if state["block_time_minutes"] is None:
        need("block_time_minutes", "Block time (minutes)",
             "Sets the meal threshold and the cancellation compensation cap.")
    if state["cause_category"] is None:
        need("cause_category", "Cause given by the airline",
             "Extraordinary circumstances change which entitlements apply.")
    if disruption == "delay" and _parse_dt(state["revised_departure"]) is None:
        need("revised_departure", "Revised departure time",
             "The delay length is revised minus scheduled departure.")
    return out


def _result(
    verdict: str,
    summary: str,
    rules_effective: dict[str, Any],
    as_of_dt: datetime | None,
    computed: dict[str, Any],
    clauses: list[dict[str, str]],
    entitlements: list[dict[str, str]],
    missing_evidence: list[dict[str, str]],
    missing_inputs: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "summary": summary,
        "rules_effective": rules_effective,
        "as_of": as_of_dt.isoformat() if as_of_dt else None,
        "computed": computed,
        "clauses": clauses,
        "entitlements": entitlements,
        "missing_evidence": missing_evidence,
        "missing_inputs": missing_inputs or [],
    }


def _scope_clause(fact: str, conclusion: str) -> dict[str, str]:
    return {
        "clause": "Scope (v1)",
        "regulation": "FogRights Engine Scope",
        "fact_used": fact,
        "conclusion": conclusion,
    }


# --------------------------------------------------------------------------- evaluation
def evaluate_case(case: dict[str, Any], as_of: str | None = None) -> dict[str, Any]:
    """Evaluate a passenger disruption case deterministically against DGCA CAR rules."""
    as_of_dt = _parse_dt(as_of)
    state = _reconstruct_state(case if isinstance(case, dict) else {}, as_of_dt)
    uploaded_types = {
        str(t).strip().lower() for t in (case.get("evidence_types") or []) if t
    } if isinstance(case, dict) else set()

    sched_dt = _parse_dt(state["scheduled_departure"])
    ref_dt = sched_dt or as_of_dt
    part_ii_active = bool(ref_dt and ref_dt >= PART_II_REV3_EFFECTIVE)
    rules_effective = {
        "part_iv": "DGCA CAR Section 3, Series M, Part IV (Rev. 4, 2023-01-25)",
        "part_ii": "DGCA CAR Section 3, Series M, Part II (Rev. 3, 2026-03-26)",
        "part_ii_active": part_ii_active,
        "timezone": "IST (UTC+05:30); timestamps without an offset are read as IST",
    }
    part_iv = rules_effective["part_iv"]

    def out_of_scope(fact: str, why: str, summary: str) -> dict[str, Any]:
        return _result(VERDICT_OUT_OF_SCOPE, summary, rules_effective, as_of_dt, {},
                       [_scope_clause(fact, why)], [], [])

    # 1. Scope gates -------------------------------------------------------------
    if state["carrier_type"] is None:
        miss = [{"field": "carrier_type", "label": "Carrier type (Indian / foreign)",
                 "reason": "Foreign carriers are outside this engine's v1 scope."}]
        return _result(VERDICT_INSUFFICIENT_INFO,
                       "Cannot evaluate yet: carrier type is missing.",
                       rules_effective, as_of_dt, {}, [], [], [], miss)
    if state["carrier_type"] == "foreign":
        return out_of_scope(
            f"carrier_type=foreign ({state['airline'] or 'foreign carrier'})",
            "Not modeled in v1. Check the rules of the country of origin and Part II 3(k).",
            "Not modeled in v1. Foreign carriers are outside the scope of this DGCA Indian-carrier v1 engine.",
        )

    if not state["disruption_raw"]:
        miss = [{"field": "disruption_type", "label": "Type of disruption",
                 "reason": "Delay and cancellation follow different rules."}]
        return _result(VERDICT_INSUFFICIENT_INFO,
                       "Cannot evaluate yet: disruption type is missing.",
                       rules_effective, as_of_dt, {}, [], [], [], miss)
    if state["disruption_type"] not in SUPPORTED_DISRUPTIONS:
        raw = state["disruption_raw"]
        return out_of_scope(
            f"disruption_type={raw}",
            f"Disruption type '{raw}' is not modeled in v1; only delays and cancellations are supported.",
            f"Disruption type '{raw}' is outside v1 scope. Please review manually.",
        )
    disruption = state["disruption_type"]

    if sched_dt is not None and sched_dt < PART_IV_EFFECTIVE:
        return out_of_scope(
            f"scheduled_departure={sched_dt.isoformat()}",
            "Scheduled before Part IV Rev. 4 took effect; earlier revisions are not encoded.",
            "Scheduled before the encoded revision took effect. Please review manually.",
        )

    # 2. Required inputs ---------------------------------------------------------
    missing_inputs = _missing_inputs(state, disruption, sched_dt)
    if missing_inputs:
        names = ", ".join(m["label"].lower() for m in missing_inputs)
        return _result(
            VERDICT_INSUFFICIENT_INFO,
            f"Cannot give a safe answer yet. Please provide: {names}.",
            rules_effective, as_of_dt,
            {"events_applied": state["events_applied"]}, [], [],
            _collect_missing_evidence(state, uploaded_types, False), missing_inputs,
        )

    block_minutes: int = state["block_time_minutes"]
    cause_cat: str = state["cause_category"]
    stated_cause = state["stated_cause"] or "Not specified"
    refund_note = _refund_note(state, part_ii_active)

    clauses: list[dict[str, str]] = []
    entitlements: list[dict[str, str]] = []

    def cause_clause(is_cancellation: bool) -> dict[str, str]:
        cite_prefix = "Para 3.3.4 & " if is_cancellation else ""
        if cause_cat == "extraordinary":
            what = ("may exempt cash compensation, though full refund or alternate flight still applies."
                    if is_cancellation else
                    "may exempt the airline from delay facilities, but do not erase refund and rebooking rights.")
            return {
                "clause": f"{cite_prefix}Para 1.4 & 1.5",
                "regulation": part_iv,
                "fact_used": f"stated_cause={stated_cause} (extraordinary)",
                "conclusion": f"Extraordinary circumstances (e.g., dense fog, severe weather, ATC) {what}",
            }
        if cause_cat == "ambiguous_third_party":
            return {
                "clause": f"{cite_prefix}Para 1.4 & 1.5",
                "regulation": part_iv,
                "fact_used": f"stated_cause={stated_cause} (ambiguous third-party outage)",
                "conclusion": "Third-party IT/cloud outages are neither automatically exempt nor automatically "
                              "non-exempt; this depends on whether the airline took all reasonable measures.",
            }
        return {
            "clause": f"{cite_prefix}Para 3.4.5 & 1.4/1.5",
            "regulation": part_iv,
            "fact_used": f"stated_cause={stated_cause} (generic or unspecified)",
            "conclusion": "The stated reason is too generic to classify as extraordinary or not. The airline carries "
                          "the burden of proving whether and when you were informed; check the notice manually.",
        }

    unspecified_evidence = {
        "item": "Written airline reason and the time you were informed",
        "reason": "The airline must prove when and whether it informed you (Para 3.4.5); keep your copy of the notice.",
    }

    # 3. DELAY -------------------------------------------------------------------
    if disruption == "delay":
        rev_dt = _parse_dt(state["revised_departure"])
        delay_minutes = max(0, int((rev_dt - sched_dt).total_seconds() // 60))
        night_window = _is_night_schedule(sched_dt)
        meal_req, meal_label = _meal_threshold_minutes(block_minutes)
        computed = {
            "delay_minutes": delay_minutes,
            "block_time_minutes": block_minutes,
            "meal_threshold_minutes": meal_req,
            "night_window": night_window,
            "events_applied": state["events_applied"],
        }

        clauses.append({
            "clause": "Para 3.4",
            "regulation": part_iv,
            "fact_used": f"disruption=delay, delay_minutes={delay_minutes}",
            "conclusion": "Delays do not carry cash compensation under DGCA CAR Part IV; only facilities and refund/rebooking rights apply.",
        })
        missing = _collect_missing_evidence(state, uploaded_types, True)

        hedge = " (if non-exempt)" if cause_cat in DISPUTED_CAUSES else ""
        caution_exempt = (
            "Passenger may be entitled if the airline cannot establish extraordinary circumstances."
            if cause_cat in DISPUTED_CAUSES else "Subject to timely check-in (Para 3.4)."
        )

        facilities: list[dict[str, str]] = []
        facility_clauses: list[dict[str, str]] = []
        if delay_minutes >= meal_req:
            facility_clauses.append({
                "clause": "Para 3.4.1", "regulation": part_iv,
                "fact_used": f"delay_minutes={delay_minutes}, {meal_label}",
                "conclusion": "Passenger may be entitled to free meals and refreshments.",
            })
            facilities.append({"type": "meals", "label": f"Meals & refreshments{hedge}",
                               "details": meal_label, "caution": caution_exempt})
        refund_entitlement = None
        if delay_minutes > 360:
            facility_clauses.append({
                "clause": "Para 3.4.2", "regulation": part_iv,
                "fact_used": f"delay_minutes={delay_minutes} (> 360 min / 6h)",
                "conclusion": "Passenger may request an alternate flight within 6 hours or a full refund.",
            })
            refund_entitlement = {
                "type": "refund_or_rebooking", "label": "Alternate flight or full refund",
                "details": f"Delay exceeds 6 hours. {refund_note}",
                "caution": "No forced credit shell (Part II Rev. 3)." if part_ii_active else "Verify the revision in force.",
            }
        if (night_window and delay_minutes > 360) or delay_minutes > 1440:
            reason = ("Scheduled between 20:00 and 03:00 (IST) with delay > 6 hours"
                      if night_window and delay_minutes > 360 else "Delay > 24 hours")
            facility_clauses.append({
                "clause": "Para 3.4.3", "regulation": part_iv,
                "fact_used": f"night_window={night_window}, delay_minutes={delay_minutes}",
                "conclusion": f"{reason}: passenger may be entitled to free hotel accommodation and transfers.",
            })
            facilities.append({"type": "hotel", "label": f"Hotel accommodation & transfers{hedge}",
                               "details": reason, "caution": caution_exempt})

        # Extraordinary: facilities are exempt, refund/rebooking is not.
        if cause_cat == "extraordinary":
            clauses.append(cause_clause(False))
            if refund_entitlement:
                clauses.append(next(c for c in facility_clauses if c["clause"] == "Para 3.4.2"))
                refund_entitlement["caution"] = "May be entitled to a refund or alternate flight even when fog/weather is invoked."
                entitlements.append(refund_entitlement)
            else:
                entitlements.append({
                    "type": "rebooking_support", "label": "Rebooking / schedule tracking",
                    "details": "Keep delay notices; if the delay crosses 6 hours, refund or alternate-flight rights apply.",
                    "caution": "The airline may claim an extraordinary-circumstances exemption for meals and hotel.",
                })
            return _result(
                VERDICT_EXEMPTION_POSSIBLE,
                "The airline may claim an extraordinary-circumstances exemption for delay facilities, "
                "but refund and rebooking rights remain for qualifying delays.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing,
            )

        # Disputed: show everything as conditional on the airline failing to prove an exemption.
        if cause_cat in DISPUTED_CAUSES:
            clauses.append(cause_clause(False))
            clauses.extend(facility_clauses)
            entitlements.extend(facilities)
            if refund_entitlement:
                refund_entitlement["label"] += hedge
                entitlements.append(refund_entitlement)
            if cause_cat == "unspecified":
                missing = missing + [unspecified_evidence]
            return _result(
                VERDICT_DISPUTED,
                "The cause is ambiguous or too generic to classify. Whether the airline is exempt is disputed; "
                "check manually, using the airline's burden of proof as your starting point.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing,
            )

        # Operational (non-exempt).
        clauses.extend(facility_clauses)
        entitlements.extend(facilities)
        if refund_entitlement:
            entitlements.append(refund_entitlement)

        if not entitlements:
            clauses.append({
                "clause": "Para 3.4.1", "regulation": part_iv,
                "fact_used": f"delay_minutes={delay_minutes} (< {meal_req} min threshold)",
                "conclusion": "The delay has not crossed the meal/refreshment threshold for this block time.",
            })
            return _result(
                VERDICT_NO_ENTITLEMENT_YET,
                "No DGCA delay facility is triggered at the current delay length. Keep your notices and re-check if the delay grows.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing,
            )
        if missing or state["checked_in_on_time"] is not True:
            verdict = VERDICT_CONDITIONALLY_ELIGIBLE
            summary = ("Passenger may be entitled to DGCA delay facilities/refund, subject to confirming "
                       "check-in and uploading missing evidence.")
        else:
            verdict = VERDICT_ELIGIBLE
            summary = "Passenger may be entitled to the listed DGCA delay facilities and/or refund/rebooking options."
        return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing)

    # 4. CANCELLATION ------------------------------------------------------------
    noticed_dt = _parse_dt(state["cancellation_noticed_at"])
    has_notice = noticed_dt is not None
    notice_hours = max(0.0, (sched_dt - noticed_dt).total_seconds() / 3600.0) if has_notice else 0.0
    cap_inr, cap_label, has_fare_breakup = _cancellation_cap_inr(
        block_minutes, state["basic_fare_inr"], state["fuel_surcharge_inr"]
    )
    computed = {
        "notice_hours": round(notice_hours, 2) if has_notice else None,
        "block_time_minutes": block_minutes,
        "compensation_cap_inr": cap_inr,
        "has_fare_breakup": has_fare_breakup,
        "events_applied": state["events_applied"],
    }

    clauses.append({
        "clause": "Para 3.3.2 & Part II Rev. 3",
        "regulation": f"{part_iv} / {rules_effective['part_ii']}",
        "fact_used": f"disruption=cancellation, notice_hours={computed['notice_hours']}",
        "conclusion": "Passenger may choose a full refund (with statutory taxes/UDF/ADF/PSF) or an alternate flight.",
    })
    entitlements.append({
        "type": "refund_or_alternate", "label": "Full refund or alternate flight",
        "details": f"{refund_note} Statutory taxes (UDF/ADF/PSF) must be refunded; no forced credit shell.",
        "caution": "Applies regardless of notice period or cause.",
    })
    missing = _collect_missing_evidence(state, uploaded_types, has_fare_breakup)

    if cause_cat == "extraordinary":
        clauses.append(cause_clause(True))
        return _result(
            VERDICT_EXEMPTION_POSSIBLE,
            "Airline may claim extraordinary circumstances to exempt cash compensation, "
            "but full refund or alternate flight rights still apply.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing,
        )
    if cause_cat in DISPUTED_CAUSES:
        clauses.append(cause_clause(True))
        if cause_cat == "unspecified":
            missing = missing + [unspecified_evidence]
        return _result(
            VERDICT_DISPUTED,
            "The cancellation cause is ambiguous or too generic to classify; compensation eligibility "
            "needs manual review, while refund/alternate flight remains available.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing,
        )

    comp_eligible = False
    open_conditions: list[dict[str, str]] = []
    if not has_notice:
        clauses.append({
            "clause": "Para 3.3.1 / 3.3.2", "regulation": part_iv,
            "fact_used": "cancellation_noticed_at=missing",
            "conclusion": "Notice timestamp is missing; cash compensation cannot be verified until notice time is documented.",
        })
    elif notice_hours >= 336:
        clauses.append({
            "clause": "Para 3.3.1", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (>= 336h / 14 days)",
            "conclusion": "Notice given >= 2 weeks ahead: no cash compensation, only refund or alternate flight.",
        })
    elif notice_hours >= 24:
        clauses.append({
            "clause": "Para 3.3.1", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (24h to 14 days)",
            "conclusion": "Notice given 24h to 2 weeks ahead: an alternate flight close to the original departure, "
                          "or a refund, is expected; compensation may apply if no qualifying alternate is provided.",
        })
        if state["alternate_offered"] is False:
            comp_eligible = True
        elif state["alternate_offered"] is None:
            open_conditions.append({
                "item": "Whether the airline offered an alternate flight, and when it departed",
                "reason": "In this notice tier, compensation depends on whether a qualifying alternate flight was offered.",
            })
    else:
        clauses.append({
            "clause": "Para 3.3.2", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (< 24h)",
            "conclusion": f"Notice < 24 hours: passenger may be entitled to cash compensation ({cap_label}) in addition to refund/alternate flight.",
        })
        comp_eligible = True

    if comp_eligible:
        if state["contact_details_provided"] is False:
            clauses.append({
                "clause": "Para 3.3.3", "regulation": part_iv,
                "fact_used": "contact_details_provided=False",
                "conclusion": "Accurate contact details were not provided at booking; cash compensation is excluded.",
            })
            comp_eligible = False
        else:
            caution = "Subject to accurate contact details at booking (Para 3.3.3) and fare breakup verification."
            if state["alternate_refused"]:
                caution += (" You indicated you refused an alternate flight; whether that affects compensation "
                            "is not confirmed against the CAR text in this version, so check it manually.")
                open_conditions.append({
                    "item": "Effect of refusing the offered alternate flight",
                    "reason": "Not confirmed against the CAR text; check before relying on the compensation figure.",
                })
            entitlements.append({
                "type": "cash_compensation",
                "label": f"Cash compensation (up to INR {int(cap_inr):,})",
                "details": cap_label, "caution": caution,
            })

    missing = missing + open_conditions
    if missing or not has_notice or (comp_eligible and state["contact_details_provided"] is not True):
        verdict = VERDICT_CONDITIONALLY_ELIGIBLE
        summary = ("Passenger may be entitled to cancellation refund/alternate flight and potential compensation, "
                   "subject to verifying missing evidence/conditions.")
    else:
        verdict = VERDICT_ELIGIBLE
        summary = "Passenger may be entitled to cancellation refund/alternate flight and applicable DGCA compensation."
    return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing)
