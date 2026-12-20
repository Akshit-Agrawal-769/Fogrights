"""Deterministic, table-driven DGCA passenger-rights rules engine (v3).

Source text: DGCA CAR Section 3, Series M, Part IV (Rev. 4 dated 2023-01-25,
effective 2023-02-15) - the PDF is committed in docs/. Refund timelines come
from Part II (Rev. 3, effective 2026-03-26); that PDF is NOT in the repo yet, so
those timelines are labelled "per project spec" until it is added.

Design rules:
- Pure Python, zero AWS dependencies, event-sourced over `events` up to `as_of`.
- NO silent defaults for legally material facts. Anything the engine needs but was
  not supplied is reported in `missing_inputs`; if it blocks a safe verdict the
  result is INSUFFICIENT_INFO instead of a guess.
- All clock times are read in IST (UTC+05:30). Naive timestamps are IST; timestamps
  with an offset (e.g. "Z") are converted to IST first.
- Money is whole rupees (amounts are rounded DOWN to whole rupees).

Covered: delays (3.4), cancellations (3.3), denied boarding (3.2), involuntary
downgrade (3.5). Not modeled: connecting-leg disruption as its own type, foreign
carriers (CAR 1.2/3.6.1 apply to them; this engine labels them out of scope).

This is decision support, NOT legal advice.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST

PART_IV_REV4_DATED = "2023-01-25"
PART_IV_EFFECTIVE = datetime(2023, 2, 15, tzinfo=IST)  # PDF header: "EFFECTIVE: 15th February 2023"
PART_II_REV3_EFFECTIVE = datetime(2026, 3, 26, tzinfo=IST)

# (max_block_minutes_inclusive, required_delay_minutes_inclusive, label)  CAR 3.4.1
MEAL_THRESHOLDS: list[tuple[int | None, int, str]] = [
    (150, 120, "Block time <= 2h30m: delay >= 2 hours"),
    (300, 180, "Block time > 2h30m and <= 5h: delay >= 3 hours"),
    (None, 240, "Block time > 5h: delay >= 4 hours"),
]

# (max_block_minutes_inclusive, max_inr, label)  CAR 3.3.2(a)-(c)
CANCELLATION_COMP_CAPS: list[tuple[int | None, int, str]] = [
    (60, 5000, "Block time <= 1 hour: up to INR 5,000 or basic fare + fuel charge"),
    (120, 7500, "Block time > 1h and <= 2h: up to INR 7,500 or basic fare + fuel charge"),
    (None, 10000, "Block time > 2h: up to INR 10,000 or basic fare + fuel charge"),
]

# CAR 3.2.2
DENIED_BOARDING_NO_COMP_WITHIN_MINUTES = 60
DENIED_BOARDING_TIER_A_MAX_MINUTES = 24 * 60  # "within the 24 hours" is inclusive
DB_TIER_A = (2, 10000, "3.2.2(a)")  # 200%, cap INR 10,000
DB_TIER_B = (4, 20000, "3.2.2(b)")  # 400%, cap INR 20,000
DB_TIER_C = (4, 20000, "3.2.2(c)")  # no alternate taken: full refund + 400%, cap INR 20,000

# CAR 3.5.1 (percent of ticket cost including taxes)
DOWNGRADE_DOMESTIC_PCT = 75
DOWNGRADE_INTL_BANDS = [(1500, 30), (3500, 50), (None, 75)]  # <=1500 km, 1500-3500 km, >3500 km

REFUND_TIMELINE_TABLE: dict[str, str] = {
    "cash": "Immediate refund at the airline office where the ticket was purchased (Part II Rev. 3, 3(b), per project spec).",
    "credit_card": "Refund to the credit card account within 7 days (Part II Rev. 3, 3(a), per project spec).",
    "agent": "Airline remains responsible; refund within 14 working days for travel-agent/OTA bookings (Part II Rev. 3, 3(c), per project spec).",
}
GENERIC_REFUND_NOTE = (
    "Refund timeline depends on how the ticket was paid (Part II Rev. 3 per project spec: credit card within 7 days, "
    "cash immediately at the airline office, travel agent/OTA within 14 working days). "
    "Payment mode not specified or not encoded; check Part II 3(a)-(c)."
)
PRE_REV3_REFUND_NOTE = (
    "Part II Rev. 3 was not in force on the scheduled date; refund timelines for earlier revisions "
    "are not encoded. Check the revision that applied on that date."
)

CARRIER_TYPES = {"indian", "foreign"}
CAUSE_CATEGORIES = {"extraordinary", "operational", "ambiguous_third_party", "unspecified"}
SUPPORTED_DISRUPTIONS = {"delay", "cancellation", "denied_boarding", "downgrade"}
UNSUPPORTED_DISRUPTIONS = {"connecting_leg"}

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


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return Decimal(raw)
        except InvalidOperation:
            return None
    return None


def _to_positive_int(value: Any) -> int | None:
    num = _to_decimal(value)
    if num is None or num <= 0:
        return None
    return int(num)


def _to_nonneg_int(value: Any) -> int | None:
    num = _to_decimal(value)
    if num is None or num < 0:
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
    """Scheduled departure between 20:00 and 03:00 IST, both ends inclusive.

    CAR 3.4.3 says "between 2000 and 0300 hrs" without saying whether the ends count;
    this engine counts them and warns when a flight sits exactly on a boundary.
    """
    local = scheduled_dt.astimezone(IST)
    if local.hour >= 20 or local.hour < 3:
        return True
    return local.hour == 3 and local.minute == 0


def _on_night_boundary(scheduled_dt: datetime) -> bool:
    local = scheduled_dt.astimezone(IST)
    return local.minute == 0 and local.hour in (20, 3)


def _meal_threshold_minutes(block_minutes: int) -> tuple[int, str]:
    for max_block, req_delay, label in MEAL_THRESHOLDS:
        if max_block is None or block_minutes <= max_block:
            return req_delay, label
    return MEAL_THRESHOLDS[-1][1], MEAL_THRESHOLDS[-1][2]


def _fare_base(basic_fare: Any, fuel: Any) -> Decimal | None:
    """Booked one-way basic fare + airline fuel charge, or None when not (fully) known."""
    fare_val, fuel_val = _to_decimal(basic_fare), _to_decimal(fuel)
    if fare_val is None or fuel_val is None or fare_val < 0 or fuel_val < 0:
        return None
    total = fare_val + fuel_val
    return total if total > 0 else None


def _cancellation_cap_inr(block_minutes: int, basic_fare: Any, fuel: Any) -> tuple[int, str, bool]:
    cap_inr, label = CANCELLATION_COMP_CAPS[-1][1], CANCELLATION_COMP_CAPS[-1][2]
    for max_block, amt, desc in CANCELLATION_COMP_CAPS:
        if max_block is None or block_minutes <= max_block:
            cap_inr, label = amt, desc
            break
    base = _fare_base(basic_fare, fuel)
    if base is None:
        return cap_inr, label, False
    return int(min(Decimal(cap_inr), base)), label, True


def _ent(
    type_: str, label: str, details: str, caution: str = "", amount_inr: int | None = None
) -> dict[str, Any]:
    return {"type": type_, "label": label, "details": details, "caution": caution, "amount_inr": amount_inr}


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
        "carrier_type": _clean_enum(flight.get("carrier_type"), CARRIER_TYPES),
        "disruption_raw": _clean_str(flight.get("disruption_type")).lower(),
        "disruption_type": None,
        "is_domestic": _tri(flight.get("is_domestic")),
        "scheduled_departure": flight.get("scheduled_departure"),
        "revised_departure": flight.get("revised_departure"),
        "previous_revised_departure": flight.get("previous_revised_departure"),
        "previous_revised_communicated_at": flight.get("previous_revised_communicated_at"),
        "cancellation_noticed_at": flight.get("cancellation_noticed_at"),
        "block_time_minutes": _to_positive_int(flight.get("block_time_minutes")),
        "stated_cause": _clean_str(flight.get("stated_cause")),
        "cause_category": _clean_enum(flight.get("cause_category"), CAUSE_CATEGORIES),
        "checked_in_on_time": _tri(flight.get("checked_in_on_time")),
        "contact_details_provided": _tri(flight.get("contact_details_provided")),
        "alternate_offered": _tri(flight.get("alternate_offered")),
        "alternate_refused": _tri(flight.get("alternate_refused")) is True,
        "missed_connection_same_ticket": _tri(flight.get("missed_connection_same_ticket")),
        "voluntary": _tri(flight.get("voluntary")),
        "alternate_taken": _tri(flight.get("alternate_taken")),
        "alternate_departure_delay_minutes": _to_nonneg_int(flight.get("alternate_departure_delay_minutes")),
        "final_arrival_delay_minutes": _to_nonneg_int(flight.get("final_arrival_delay_minutes")),
        "involuntary_downgrade": _tri(flight.get("involuntary_downgrade")),
        "ticket_price_inr": flight.get("ticket_price_inr"),
        "distance_km": _to_positive_int(flight.get("distance_km")),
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
    disruption = state["disruption_type"]
    if "boarding_pass" not in uploaded_types and "ticket" not in uploaded_types:
        reason = {
            "downgrade": "Needed to show the class booked and the class you were actually carried in (CAR 3.5.1).",
            "denied_boarding": "Needed to prove a confirmed booking and that you presented for boarding in time (CAR 2.6, 3.2.1).",
        }.get(disruption, "Needed to prove confirmed booking and timely check-in (CAR 3.4).")
        missing.append({"item": "Boarding pass or confirmed e-ticket", "reason": reason})
    if disruption in ("delay", "cancellation") and not ({"delay_notice", "cancellation_notice"} & uploaded_types):
        missing.append({
            "item": "Airline SMS / email notice or departure-board photo",
            "reason": "Establishes the airline's stated cause and notice timestamp.",
        })
    if disruption == "cancellation" and not has_fare_breakup:
        missing.append({
            "item": "Ticket fare breakup (basic fare + fuel surcharge)",
            "reason": "Required to compute the exact compensation cap under CAR 3.3.2.",
        })
    if disruption in ("delay", "denied_boarding") and state["checked_in_on_time"] is None:
        missing.append({
            "item": "Check-in confirmation",
            "reason": "Delay facilities (CAR 3.4.1) and denied boarding (CAR 2.6) both assume you were checked in / "
                      "presented for boarding on time.",
        })
    if disruption == "cancellation" and state["contact_details_provided"] is None:
        missing.append({
            "item": "Booking contact-detail confirmation",
            "reason": "CAR 3.3.3: no financial compensation without an email or phone number given at booking.",
        })
    return missing


def _missing_inputs(state: dict[str, Any], disruption: str, sched_dt: datetime | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def need(field: str, label: str, reason: str) -> None:
        out.append({"field": field, "label": label, "reason": reason})

    if disruption in ("delay", "cancellation"):
        if sched_dt is None:
            need("scheduled_departure", "Scheduled departure time",
                 "Every threshold is measured from the originally scheduled departure.")
        if state["block_time_minutes"] is None:
            need("block_time_minutes", "Block time (minutes)",
                 "Sets the meal threshold and the cancellation compensation cap (CAR 2.9).")
        if state["cause_category"] is None:
            need("cause_category", "Cause given by the airline",
                 "Extraordinary circumstances change which entitlements apply (CAR 1.4, 1.5).")
        if disruption == "delay" and _parse_dt(state["revised_departure"]) is None:
            need("revised_departure", "Revised departure time",
                 "The delay length is revised minus scheduled departure.")

    elif disruption == "denied_boarding":
        if state["voluntary"] is None:
            need("voluntary", "Did you volunteer to give up the seat?",
                 "Volunteers get whatever the airline offers; involuntary denial has fixed compensation (CAR 3.2.1/3.2.2).")
        elif state["voluntary"] is False:
            if _fare_base(state["basic_fare_inr"], state["fuel_surcharge_inr"]) is None:
                need("basic_fare_inr", "Basic fare and fuel charge (INR)",
                     "Compensation is a percentage of the booked one-way basic fare plus fuel charge (CAR 3.2.2).")
            if state["alternate_taken"] is None:
                need("alternate_taken", "Did you take an alternate flight?",
                     "Compensation differs if you took an alternate flight or not (CAR 3.2.2(a)-(c)).")
            elif state["alternate_taken"] is True and state["alternate_departure_delay_minutes"] is None:
                need("alternate_departure_delay_minutes", "How long after the original departure the alternate left (minutes)",
                     "Within 1 hour: no compensation; within 24 hours: 200%; later: 400% (CAR 3.2.2).")

    elif disruption == "downgrade":
        if state["involuntary_downgrade"] is None:
            need("involuntary_downgrade", "Were you downgraded against your will?",
                 "Only involuntary downgrades are covered (CAR 3.5.1).")
        elif state["involuntary_downgrade"] is True:
            if state["is_domestic"] is None:
                need("is_domestic", "Domestic or international sector",
                     "Domestic: 75% of ticket cost; international rates depend on distance (CAR 3.5.1).")
            elif _to_decimal(state["ticket_price_inr"]) is None or _to_decimal(state["ticket_price_inr"]) <= 0:
                need("ticket_price_inr", "Ticket cost including taxes (INR)",
                     "The refund is a percentage of the ticket cost including taxes (CAR 3.5.1).")
            elif state["is_domestic"] is False and state["distance_km"] is None:
                need("distance_km", "Flight distance (km)",
                     "International downgrade rates depend on distance (CAR 3.5.1(b)).")
    return out


def _result(
    verdict: str,
    summary: str,
    rules_effective: dict[str, Any],
    as_of_dt: datetime | None,
    computed: dict[str, Any],
    clauses: list[dict[str, str]],
    entitlements: list[dict[str, Any]],
    missing_evidence: list[dict[str, str]],
    missing_inputs: list[dict[str, str]] | None = None,
    warnings: list[str] | None = None,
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
        "warnings": warnings or [],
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
    case = case if isinstance(case, dict) else {}
    as_of_dt = _parse_dt(as_of)
    state = _reconstruct_state(case, as_of_dt)
    uploaded_types = {str(t).strip().lower() for t in (case.get("evidence_types") or []) if t}

    sched_dt = _parse_dt(state["scheduled_departure"])
    ref_dt = sched_dt or as_of_dt
    part_ii_active = bool(ref_dt and ref_dt >= PART_II_REV3_EFFECTIVE)
    rules_effective = {
        "part_iv": f"DGCA CAR Section 3, Series M, Part IV (Rev. 4 dated {PART_IV_REV4_DATED}, effective 2023-02-15)",
        "part_ii": "DGCA CAR Section 3, Series M, Part II (Rev. 3, 2026-03-26; text not yet in repo)",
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
        return _result(VERDICT_INSUFFICIENT_INFO, "Cannot evaluate yet: carrier type is missing.",
                       rules_effective, as_of_dt, {}, [], [], [], miss)
    if state["carrier_type"] == "foreign":
        return out_of_scope(
            f"carrier_type=foreign ({state['airline'] or 'foreign carrier'})",
            "Not modeled in v1. CAR 1.2 extends protection to foreign carriers operating to/from India and 3.6.1 sets "
            "compensation by home-country rules or the Indian amounts; check those and Part II 3(k).",
            "Not modeled in v1. Foreign carriers are outside the scope of this Indian-carrier v1 engine.",
        )

    if not state["disruption_raw"]:
        miss = [{"field": "disruption_type", "label": "Type of disruption",
                 "reason": "Delay, cancellation, denied boarding and downgrade follow different rules."}]
        return _result(VERDICT_INSUFFICIENT_INFO, "Cannot evaluate yet: disruption type is missing.",
                       rules_effective, as_of_dt, {}, [], [], [], miss)
    if state["disruption_type"] not in SUPPORTED_DISRUPTIONS:
        raw = state["disruption_raw"]
        extra = " Use cancellation (with 'missed connection') or denied boarding instead." if raw == "connecting_leg" else ""
        return out_of_scope(
            f"disruption_type={raw}",
            f"Disruption type '{raw}' is not modeled in v1.{extra}",
            f"Disruption type '{raw}' is outside v1 scope. Please review manually.",
        )
    disruption = state["disruption_type"]

    if sched_dt is not None and sched_dt < PART_IV_EFFECTIVE:
        return out_of_scope(
            f"scheduled_departure={sched_dt.isoformat()}",
            "Scheduled before Part IV Rev. 4 took effect (2023-02-15); earlier revisions are not encoded.",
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

    if disruption == "denied_boarding":
        return _evaluate_denied_boarding(state, uploaded_types, rules_effective, as_of_dt, part_iv)
    if disruption == "downgrade":
        return _evaluate_downgrade(state, uploaded_types, rules_effective, as_of_dt, part_iv)

    block_minutes: int = state["block_time_minutes"]
    cause_cat: str = state["cause_category"]
    stated_cause = state["stated_cause"] or "Not specified"
    refund_note = _refund_note(state, part_ii_active)
    warnings: list[str] = []
    if sched_dt is not None and _on_night_boundary(sched_dt):
        warnings.append(
            "The flight was scheduled exactly at 20:00 or 03:00 IST. CAR 3.4.3 says 'between 2000 and 0300 hrs' "
            "without saying whether the ends count; this engine counts them as inside the window."
        )

    clauses: list[dict[str, str]] = []
    entitlements: list[dict[str, Any]] = []

    def cause_clause(is_cancellation: bool) -> dict[str, str]:
        cite_prefix = "Para 3.3.4 & " if is_cancellation else "Para 3.4.4 & "
        if cause_cat == "extraordinary":
            what = ("may exempt cash compensation, though full refund or alternate flight still applies."
                    if is_cancellation else
                    "may exempt the airline from the Para 3.8 facilities (meals, hotel); the CAR does not say this waives "
                    "the Para 3.4.2 refund/alternate-flight option.")
            return {
                "clause": f"{cite_prefix}1.4 & 1.5",
                "regulation": part_iv,
                "fact_used": f"stated_cause={stated_cause} (extraordinary)",
                "conclusion": f"Extraordinary circumstances (e.g., dense fog, ATC, severe weather) {what}",
            }
        if cause_cat == "ambiguous_third_party":
            return {
                "clause": f"{cite_prefix}1.4 & 1.5",
                "regulation": part_iv,
                "fact_used": f"stated_cause={stated_cause} (ambiguous third-party outage)",
                "conclusion": "Third-party IT/cloud outages are neither automatically exempt nor automatically "
                              "non-exempt; this depends on whether the airline took all reasonable measures.",
            }
        return {
            "clause": "Para 3.4.5 & 1.4/1.5" if not is_cancellation else "Para 1.4/1.5 & 3.3.4",
            "regulation": part_iv,
            "fact_used": f"stated_cause={stated_cause} (generic or unspecified)",
            "conclusion": "The stated reason is too generic to classify as extraordinary or not. "
                          + ("The airline carries the burden of proving whether and when you were informed of a delay "
                             "(Para 3.4.5); " if not is_cancellation else "")
                          + "check the notice and the cause manually.",
        }

    unspecified_evidence = {
        "item": "Written airline reason and the time you were informed",
        "reason": "For delays the airline must prove whether and when it informed you (Para 3.4.5); keep your copy of the notice.",
    }

    # 3. DELAY (CAR 3.4) ---------------------------------------------------------
    if disruption == "delay":
        rev_dt = _parse_dt(state["revised_departure"])
        delay_minutes = max(0, int((rev_dt - sched_dt).total_seconds() // 60))
        night_window = _is_night_schedule(sched_dt)
        meal_req, meal_label = _meal_threshold_minutes(block_minutes)

        # CAR 3.4.2 baseline: the published scheduled time, or a previously revised time that was
        # communicated MORE than 24 hours before the original scheduled departure.
        baseline_dt = sched_dt
        baseline_label = "published scheduled departure"
        open_conditions: list[dict[str, str]] = []
        prev_rev_dt = _parse_dt(state["previous_revised_departure"])
        prev_comm_dt = _parse_dt(state["previous_revised_communicated_at"])
        if prev_rev_dt is not None:
            if prev_comm_dt is None:
                open_conditions.append({
                    "item": "When the earlier revised departure time was communicated to you",
                    "reason": "CAR 3.4.2 measures the 6-hour delay from an earlier revised time only if it was communicated "
                              "more than 24 hours before the original departure.",
                })
            elif (sched_dt - prev_comm_dt) > timedelta(hours=24):
                baseline_dt = prev_rev_dt
                baseline_label = "earlier revised departure (communicated >24h before original departure)"
        refund_delay_minutes = max(0, int((rev_dt - baseline_dt).total_seconds() // 60))

        computed = {
            "delay_minutes": delay_minutes,
            "refund_delay_minutes": refund_delay_minutes,
            "refund_baseline": baseline_label,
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
        missing = _collect_missing_evidence(state, uploaded_types, True) + open_conditions

        hedge = " (if non-exempt)" if cause_cat in DISPUTED_CAUSES else ""
        caution_exempt = (
            "Passenger may be entitled if the airline cannot establish extraordinary circumstances."
            if cause_cat in DISPUTED_CAUSES else "Subject to timely check-in (Para 3.4.1)."
        )

        facilities: list[dict[str, Any]] = []
        facility_clauses: list[dict[str, str]] = []
        if delay_minutes >= meal_req:
            facility_clauses.append({
                "clause": "Para 3.4.1 & 3.8.1(a)", "regulation": part_iv,
                "fact_used": f"delay_minutes={delay_minutes}, {meal_label}",
                "conclusion": "Passenger may be entitled to free meals and refreshments.",
            })
            facilities.append(_ent("meals", f"Meals & refreshments{hedge}", meal_label, caution_exempt))
        if (night_window and delay_minutes > 360) or delay_minutes > 1440:
            reason = ("Scheduled between 20:00 and 03:00 (IST) with delay > 6 hours"
                      if night_window and delay_minutes > 360 else "Delay > 24 hours")
            facility_clauses.append({
                "clause": "Para 3.4.3 & 3.8.1(b)", "regulation": part_iv,
                "fact_used": f"night_window={night_window}, delay_minutes={delay_minutes}",
                "conclusion": f"{reason}: passenger may be entitled to free hotel accommodation and transfers.",
            })
            facilities.append(_ent("hotel", f"Hotel accommodation & transfers{hedge}", reason, caution_exempt))

        # Para 3.4.2: refund / alternate flight - DOMESTIC flights only, delay > 6h from the baseline.
        refund_clause: dict[str, str] | None = None
        refund_entitlement: dict[str, Any] | None = None
        if refund_delay_minutes > 360:
            if state["is_domestic"] is True:
                refund_clause = {
                    "clause": "Para 3.4.2", "regulation": part_iv,
                    "fact_used": f"refund_delay_minutes={refund_delay_minutes} (> 360 min) from {baseline_label}; domestic",
                    "conclusion": "Domestic flight delayed more than 6 hours: passenger may choose an alternate flight "
                                  "within 6 hours or a full refund.",
                }
                refund_entitlement = _ent(
                    "refund_or_rebooking", f"Alternate flight or full refund{hedge}",
                    f"Delay exceeds 6 hours. {refund_note}",
                    "No forced credit shell (Part II Rev. 3)." if part_ii_active else "Verify the revision in force.",
                )
            elif state["is_domestic"] is False:
                clauses.append({
                    "clause": "Para 3.4.2", "regulation": part_iv,
                    "fact_used": f"refund_delay_minutes={refund_delay_minutes}, international sector",
                    "conclusion": "The Para 3.4.2 refund/alternate-flight option is written for domestic flights only; "
                                  "it is not shown for this international flight.",
                })
            else:
                missing = missing + [{
                    "item": "Whether the flight was domestic or international",
                    "reason": "Para 3.4.2's refund/alternate-flight option applies to domestic flights only.",
                }]

        if cause_cat == "extraordinary":
            clauses.append(cause_clause(False))
            if refund_entitlement and refund_clause:
                clauses.append(refund_clause)
                refund_entitlement["caution"] = ("May be entitled to a refund or alternate flight even when fog/weather "
                                                  "is invoked (Para 3.4.4 names only Para 3.8).")
                entitlements.append(refund_entitlement)
            else:
                entitlements.append(_ent(
                    "rebooking_support", "Rebooking / schedule tracking",
                    "Keep delay notices; on a domestic flight, a delay over 6 hours brings refund or alternate-flight rights.",
                    "The airline may claim an extraordinary-circumstances exemption for meals and hotel.",
                ))
            return _result(
                VERDICT_EXEMPTION_POSSIBLE,
                "The airline may claim an extraordinary-circumstances exemption for delay facilities, "
                "but refund and rebooking rights remain for qualifying delays.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
            )

        if cause_cat in DISPUTED_CAUSES:
            clauses.append(cause_clause(False))
            clauses.extend(facility_clauses)
            if refund_clause:
                clauses.append(refund_clause)
            entitlements.extend(facilities)
            if refund_entitlement:
                entitlements.append(refund_entitlement)
            if cause_cat == "unspecified":
                missing = missing + [unspecified_evidence]
            return _result(
                VERDICT_DISPUTED,
                "The cause is ambiguous or too generic to classify. Whether the airline is exempt is disputed; "
                "check manually, using the airline's burden of proof as your starting point.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
            )

        clauses.extend(facility_clauses)
        if refund_clause:
            clauses.append(refund_clause)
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
                rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
            )
        if missing or state["checked_in_on_time"] is not True:
            verdict = VERDICT_CONDITIONALLY_ELIGIBLE
            summary = ("Passenger may be entitled to DGCA delay facilities/refund, subject to confirming "
                       "check-in and the open points below.")
        else:
            verdict = VERDICT_ELIGIBLE
            summary = "Passenger may be entitled to the listed DGCA delay facilities and/or refund/rebooking options."
        return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings)

    # 4. CANCELLATION (CAR 3.3) --------------------------------------------------
    noticed_dt = _parse_dt(state["cancellation_noticed_at"])
    has_notice = noticed_dt is not None
    notice_hours = max(0.0, (sched_dt - noticed_dt).total_seconds() / 3600.0) if has_notice else 0.0
    cap_inr, cap_label, has_fare_breakup = _cancellation_cap_inr(
        block_minutes, state["basic_fare_inr"], state["fuel_surcharge_inr"]
    )
    if not has_notice:
        tier = "unknown"
    elif notice_hours >= 336:
        tier = "long"
    elif notice_hours >= 24:
        tier = "mid"
    else:
        tier = "short"
    computed = {
        "notice_hours": round(notice_hours, 2) if has_notice else None,
        "notice_tier": tier,
        "block_time_minutes": block_minutes,
        "compensation_cap_inr": cap_inr,
        "has_fare_breakup": has_fare_breakup,
        "events_applied": state["events_applied"],
    }

    clauses.append({
        "clause": "Para 3.3.1 & 3.3.5 (Part II Rev. 3)",
        "regulation": f"{part_iv} / {rules_effective['part_ii']}",
        "fact_used": f"disruption=cancellation, notice_hours={computed['notice_hours']}",
        "conclusion": "Passenger may choose a full refund (with statutory taxes/UDF/ADF/PSF) or an alternate flight.",
    })
    entitlements.append(_ent(
        "refund_or_alternate", "Full refund or alternate flight",
        f"{refund_note} Statutory taxes (UDF/ADF/PSF) must be refunded; no forced credit shell.",
        "Applies regardless of notice period or cause (CAR 3.3.4 waives compensation only).",
    ))
    missing = _collect_missing_evidence(state, uploaded_types, has_fare_breakup)

    if cause_cat == "extraordinary":
        clauses.append(cause_clause(True))
        return _result(
            VERDICT_EXEMPTION_POSSIBLE,
            "Airline may claim extraordinary circumstances to exempt cash compensation, "
            "but full refund or alternate flight rights still apply.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
        )
    if cause_cat in DISPUTED_CAUSES:
        clauses.append(cause_clause(True))
        if cause_cat == "unspecified":
            missing = missing + [unspecified_evidence]
        return _result(
            VERDICT_DISPUTED,
            "The cancellation cause is ambiguous or too generic to classify; compensation eligibility "
            "needs manual review, while refund/alternate flight remains available.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
        )

    # Is the CAR 3.3.2 package (alternate flight OR compensation + refund) triggered?
    triggers_332 = False
    open_conditions = []
    if tier == "unknown":
        clauses.append({
            "clause": "Para 3.3.1 / 3.3.2", "regulation": part_iv,
            "fact_used": "cancellation_noticed_at=missing",
            "conclusion": "Notice timestamp is missing; whether you were 'informed as per 3.3.1' cannot be checked "
                          "until the notice time is documented.",
        })
    elif tier == "long":
        clauses.append({
            "clause": "Para 3.3.1", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (>= 336h / 2 weeks)",
            "conclusion": "Informed at least two weeks ahead: alternate flight or refund, no cash compensation.",
        })
    elif tier == "mid":
        clauses.append({
            "clause": "Para 3.3.1", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (24h to 2 weeks)",
            "conclusion": "Informed less than 2 weeks and up to 24 hours ahead: the airline shall offer an alternate "
                          "flight or refund, as acceptable to the passenger.",
        })
        warnings.append(
            "CAR 3.3.1 gives only 'alternate flight or refund' for notice between 2 weeks and 24 hours, while 3.3.2 pays "
            "passengers 'not informed as per 3.3.1'. This engine reads the 24h-to-2-weeks window as informed, so no "
            "compensation is shown. The CAR is unclear; confirm with the airline, Air Sewa or DGCA before relying on it."
        )
    else:
        triggers_332 = True
        clauses.append({
            "clause": "Para 3.3.2", "regulation": part_iv,
            "fact_used": f"notice_hours={round(notice_hours, 2)} (< 24h)",
            "conclusion": "Informed less than 24 hours ahead: the airline must provide an alternate flight acceptable to "
                          "you, or compensation in addition to a full refund.",
        })

    if state["missed_connection_same_ticket"] is True:
        if not triggers_332:
            clauses.append({
                "clause": "Para 3.3.2", "regulation": part_iv,
                "fact_used": "missed_connection_same_ticket=True",
                "conclusion": "Missing a connecting flight booked on the same ticket number triggers the Para 3.3.2 "
                              "package whatever the notice period.",
            })
        triggers_332 = True
    elif state["missed_connection_same_ticket"] is None and tier in ("long", "mid"):
        pass  # not asked / not applicable; nothing to assume

    comp_eligible = False
    if triggers_332:
        comp_eligible = True
        if state["alternate_offered"] is True and not state["alternate_refused"]:
            comp_eligible = False
            clauses.append({
                "clause": "Para 3.3.2", "regulation": part_iv,
                "fact_used": "alternate_offered=True, alternate_refused=False",
                "conclusion": "The airline provided an alternate flight; Para 3.3.2 gives 'alternate flight OR "
                              "compensation plus refund', so compensation is not shown.",
            })
        elif state["alternate_offered"] is True and state["alternate_refused"]:
            open_conditions.append({
                "item": "Whether the alternate flight offered was acceptable to you",
                "reason": "CAR 3.3.2 says the alternate flight must be 'as acceptable to the passenger'.",
            })
        elif state["alternate_offered"] is None:
            open_conditions.append({
                "item": "Whether the airline offered an alternate flight",
                "reason": "Para 3.3.2 gives either an acceptable alternate flight or compensation plus refund.",
            })

    if comp_eligible and state["contact_details_provided"] is False:
        clauses.append({
            "clause": "Para 3.3.3", "regulation": part_iv,
            "fact_used": "contact_details_provided=False",
            "conclusion": "No email or phone number was given at booking; no financial compensation is payable. "
                          "The airline must refund the ticket or make reasonable alternate arrangements.",
        })
        comp_eligible = False

    if comp_eligible:
        entitlements.append(_ent(
            "cash_compensation", f"Cash compensation (up to INR {cap_inr:,})", cap_label,
            "Paid in cash or bank transfer, or vouchers only with your signed agreement (CAR 3.7.1). Subject to contact "
            "details given at booking (CAR 3.3.3) and fare breakup verification.",
            amount_inr=cap_inr,
        ))

    # Meals while waiting for the alternate flight (CAR 3.3.2 and 3.3.3).
    wants_meals = triggers_332 or state["contact_details_provided"] is False
    if wants_meals:
        if state["checked_in_on_time"] is True:
            entitlements.append(_ent(
                "meals", "Meals & refreshments while waiting for the alternate flight",
                "Para 3.3.2 / 3.3.3 with Para 3.8.1(a): applies once you have reported for the original flight.",
                "Applies while you wait at the airport for the alternate flight.",
            ))
        elif state["checked_in_on_time"] is None:
            open_conditions.append({
                "item": "Whether you had reported for the original flight",
                "reason": "Meals while waiting for the alternate flight apply once you have reported (CAR 3.3.2).",
            })

    missing = missing + open_conditions
    if missing or tier == "unknown" or (comp_eligible and state["contact_details_provided"] is not True):
        verdict = VERDICT_CONDITIONALLY_ELIGIBLE
        summary = ("Passenger may be entitled to cancellation refund/alternate flight and potential compensation, "
                   "subject to the open points below.")
    else:
        verdict = VERDICT_ELIGIBLE
        summary = "Passenger may be entitled to cancellation refund/alternate flight and applicable DGCA compensation."
    return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings)


# --------------------------------------------------------------------------- denied boarding (3.2)
def _evaluate_denied_boarding(state, uploaded_types, rules_effective, as_of_dt, part_iv):
    """CAR 3.2. The extraordinary-circumstances exemption (1.4/1.5, 3.3.4, 3.4.4) is written for
    cancellations and delays only, so weather or ATC does NOT waive denied-boarding compensation."""
    clauses: list[dict[str, str]] = []
    entitlements: list[dict[str, Any]] = []
    warnings: list[str] = []
    missing = _collect_missing_evidence(state, uploaded_types, True)
    computed: dict[str, Any] = {"events_applied": state["events_applied"]}

    if state["voluntary"] is True:
        clauses.append({
            "clause": "Para 3.2.1", "regulation": part_iv,
            "fact_used": "voluntary=True",
            "conclusion": "A volunteer receives whatever benefits the airline offered; the CAR sets no fixed amount.",
        })
        entitlements.append(_ent(
            "volunteer_benefits", "Benefits agreed with the airline",
            "You volunteered to give up the seat; the CAR leaves the benefits to the airline's discretion.",
            "Keep a written record of what the airline offered.",
        ))
        return _result(
            VERDICT_CONDITIONALLY_ELIGIBLE,
            "You volunteered, so there is no fixed CAR amount; you are entitled to whatever the airline offered.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
        )

    base = _fare_base(state["basic_fare_inr"], state["fuel_surcharge_inr"])
    computed["fare_base_inr"] = int(base)
    taken = state["alternate_taken"]

    if taken is True:
        delay = state["alternate_departure_delay_minutes"]
        computed["alternate_departure_delay_minutes"] = delay
        if delay <= DENIED_BOARDING_NO_COMP_WITHIN_MINUTES:
            clauses.append({
                "clause": "Para 3.2.2", "regulation": part_iv,
                "fact_used": f"alternate_departure_delay_minutes={delay} (<= 60)",
                "conclusion": "The alternate flight leaves within one hour of the original departure; no compensation is due.",
            })
            return _result(
                VERDICT_NO_ENTITLEMENT_YET,
                "The alternate flight departs within one hour of the original, so the CAR gives no compensation.",
                rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings,
            )
        pct, cap, sub = DB_TIER_A if delay <= DENIED_BOARDING_TIER_A_MAX_MINUTES else DB_TIER_B
        amount = int(min(base * pct, Decimal(cap)))
        clauses.append({
            "clause": f"Para {sub}", "regulation": part_iv,
            "fact_used": f"alternate_departure_delay_minutes={delay}, fare_base_inr={int(base)}",
            "conclusion": f"{pct * 100}% of booked one-way basic fare plus fuel charge, capped at INR {cap:,}.",
        })
        entitlements.append(_ent(
            "compensation", f"Denied-boarding compensation (INR {amount:,})",
            f"{pct * 100}% of INR {int(base):,} (basic fare + fuel charge), capped at INR {cap:,}.",
            "Paid in cash or bank transfer, or vouchers only with your signed agreement (CAR 3.7.1).",
            amount_inr=amount,
        ))
    else:
        pct, cap, sub = DB_TIER_C
        amount = int(min(base * pct, Decimal(cap)))
        clauses.append({
            "clause": f"Para {sub}", "regulation": part_iv,
            "fact_used": f"alternate_taken=False, fare_base_inr={int(base)}",
            "conclusion": f"No alternate flight taken: full refund plus {pct * 100}% of basic fare + fuel charge, capped at INR {cap:,}.",
        })
        entitlements.append(_ent(
            "refund", "Full refund of the ticket", "Because you did not take an alternate flight (CAR 3.2.2(c)).",
            "Refund mechanics follow Part II.",
        ))
        entitlements.append(_ent(
            "compensation", f"Denied-boarding compensation (INR {amount:,})",
            f"{pct * 100}% of INR {int(base):,} (basic fare + fuel charge), capped at INR {cap:,}.",
            "Paid in cash or bank transfer, or vouchers only with your signed agreement (CAR 3.7.1).",
            amount_inr=amount,
        ))
        warnings.append(
            "If the airline offered an alternate flight leaving within one hour of the original and you declined it, "
            "CAR 3.2.2 may give no compensation. Confirm what was offered."
        )

    final_delay = state["final_arrival_delay_minutes"]
    if final_delay is not None and final_delay >= 180:
        clauses.append({
            "clause": "Para 3.2.3", "regulation": part_iv,
            "fact_used": f"final_arrival_delay_minutes={final_delay} (>= 180)",
            "conclusion": "On connecting flights, the airline of the first flight compensates under Para 3.2.2 when you "
                          "reached the final destination at least three hours late.",
        })

    if missing or state["checked_in_on_time"] is not True:
        verdict = VERDICT_CONDITIONALLY_ELIGIBLE
        summary = "Passenger may be entitled to denied-boarding compensation, subject to the open points below."
    else:
        verdict = VERDICT_ELIGIBLE
        summary = "Passenger may be entitled to denied-boarding compensation under CAR 3.2.2."
    return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing, None, warnings)


# --------------------------------------------------------------------------- downgrade (3.5)
def _evaluate_downgrade(state, uploaded_types, rules_effective, as_of_dt, part_iv):
    """CAR 3.5.1: only involuntary downgrades are covered. No extraordinary-circumstances exemption."""
    clauses: list[dict[str, str]] = []
    entitlements: list[dict[str, Any]] = []
    missing = _collect_missing_evidence(state, uploaded_types, True)
    computed: dict[str, Any] = {"events_applied": state["events_applied"]}

    if state["involuntary_downgrade"] is False:
        clauses.append({
            "clause": "Para 3.5.1", "regulation": part_iv,
            "fact_used": "involuntary_downgrade=False",
            "conclusion": "The CAR covers only involuntary downgrades.",
        })
        return _result(
            VERDICT_NO_ENTITLEMENT_YET, "A voluntary downgrade is not covered by CAR 3.5.1.",
            rules_effective, as_of_dt, computed, clauses, entitlements, missing,
        )

    price = _to_decimal(state["ticket_price_inr"])
    if state["is_domestic"] is True:
        pct, sub = DOWNGRADE_DOMESTIC_PCT, "3.5.1(a)"
    else:
        km = state["distance_km"]
        pct = next(p for limit, p in DOWNGRADE_INTL_BANDS if limit is None or km <= limit)
        sub = "3.5.1(b)"
        computed["distance_km"] = km
    amount = int(price * pct // 100)
    computed["ticket_price_inr"] = int(price)
    computed["downgrade_percent"] = pct

    clauses.append({
        "clause": f"Para {sub}", "regulation": part_iv,
        "fact_used": f"involuntary_downgrade=True, domestic={state['is_domestic']}, ticket_price_inr={int(price)}",
        "conclusion": f"Reimbursement of {pct}% of the ticket cost including taxes.",
    })
    entitlements.append(_ent(
        "refund", f"Downgrade reimbursement (INR {amount:,})",
        f"{pct}% of the ticket cost including taxes (INR {int(price):,}).",
        "Rounded down to whole rupees.", amount_inr=amount,
    ))
    verdict = VERDICT_CONDITIONALLY_ELIGIBLE if missing else VERDICT_ELIGIBLE
    summary = ("Passenger may be entitled to a downgrade reimbursement, subject to the open points below."
               if missing else "Passenger may be entitled to a downgrade reimbursement under CAR 3.5.1.")
    return _result(verdict, summary, rules_effective, as_of_dt, computed, clauses, entitlements, missing)
