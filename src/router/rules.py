"""DGCA passenger-rights rules engine.

Based on DGCA CAR Section 3, Series M, Part IV, Rev. 4 (25.01.2023).
Pure Python: no AWS, no file access, no network.
Do not import anything from the rest of `router` (cases.py needs boto3).
"""
from datetime import datetime

DISRUPTION_TYPES = {"delay", "cancellation", "denied_boarding", "downgrade"}
CAUSES = {
    "weather",
    "atc",
    "security",
    "airline_control",
    "other_extraordinary",
    "unknown",
}
# Causes the CAR treats as extraordinary circumstances (paras 1.4 and 1.5)
EXTRAORDINARY_CAUSES = {"weather", "atc", "security", "other_extraordinary"}


def evaluate(facts: dict) -> dict:
    if not isinstance(facts, dict):
        raise ValueError("facts must be a dict")
    if facts.get("disruption_type") not in DISRUPTION_TYPES:
        raise ValueError(
            "disruption_type must be one of: " + ", ".join(sorted(DISRUPTION_TYPES))
        )
    if facts.get("cause") not in CAUSES:
        raise ValueError("cause must be one of: " + ", ".join(sorted(CAUSES)))

    entitlements = []
    exemptions_applied = []
    warnings = []

    if facts["disruption_type"] == "delay":
        _evaluate_delay(facts, entitlements, exemptions_applied, warnings)
    if facts["disruption_type"] == "cancellation":
        _evaluate_cancellation(facts, entitlements, exemptions_applied, warnings)
    if facts["disruption_type"] == "denied_boarding":
        _evaluate_denied_boarding(facts, entitlements, exemptions_applied, warnings)
    if facts["disruption_type"] == "downgrade":
        _evaluate_downgrade(facts, entitlements, exemptions_applied, warnings)

    return {
        "eligible": bool(entitlements),
        "entitlements": entitlements,
        "exemptions_applied": exemptions_applied,
        "warnings": warnings,
    }

def _meals_threshold_minutes(block_time_minutes):
    """CAR 3.4.1: delay needed before meals are owed, by block time."""
    if block_time_minutes <= 150:      # up to 2.5 hours
        return 120                     # 2 hours, para 3.4.1(a)
    if block_time_minutes <= 300:      # more than 2.5h, up to 5h
        return 180                     # 3 hours, para 3.4.1(b)
    return 240                         # 4 hours, para 3.4.1(c)


def _evaluate_delay(facts, entitlements, exemptions_applied, warnings):
    block = facts.get("block_time_minutes")
    delay = facts.get("delay_minutes")
    if block is None or delay is None:
        raise ValueError("delay needs block_time_minutes and delay_minutes")
    if block <= 0 or delay < 0:
        raise ValueError("block_time_minutes must be > 0 and delay_minutes >= 0")
    _evaluate_delay_options(facts, delay, entitlements, exemptions_applied, warnings)

    threshold = _meals_threshold_minutes(block)
    if delay < threshold:
        return

    if not facts.get("checked_in_on_time", False):
        warnings.append(
            "Meals under para 3.4.1 need the passenger to have checked in on time."
        )
        return

    if facts["cause"] in EXTRAORDINARY_CAUSES:
        exemptions_applied.append(
            {
                "reason": "extraordinary_circumstances",
                "clause_ref": "CAR 3.4.4, 1.4, 1.5",
                "explanation": (
                    "Delay caused by '" + facts["cause"] + "'. The airline need not "
                    "provide the para 3.8 facilities (meals, hotel)."
                ),
            }
        )
        return

    entitlements.append(
        {
            "type": "meals",
            "amount_inr": None,
            "clause_ref": "CAR 3.4.1, 3.8.1(a)",
            "explanation": (
                "Delay of " + str(delay) + " minutes meets the "
                + str(threshold) + "-minute threshold for this block time."
            ),
        }
    )

def _in_night_window(scheduled_departure):
    """CAR 3.4.3: flights scheduled to depart between 2000 and 0300 hrs."""
    if not scheduled_departure:
        return None  # unknown
    try:
        hour = datetime.fromisoformat(scheduled_departure).hour
    except (TypeError, ValueError):
        raise ValueError("scheduled_departure must be an ISO date-time string")
    return hour >= 20 or hour < 3


def _evaluate_delay_options(facts, delay, entitlements, exemptions_applied, warnings):
    """Refund/alternate (3.4.2) and hotel (3.4.3). Called from _evaluate_delay."""
    extraordinary = facts["cause"] in EXTRAORDINARY_CAUSES

    # D4: domestic, delay more than 6 hours. NOT waived by 3.4.4 (it only names para 3.8).
    if facts.get("is_domestic", False) and delay > 360:
        entitlements.append(
            {
                "type": "refund",
                "amount_inr": None,
                "clause_ref": "CAR 3.4.2",
                "explanation": (
                    "Delay of " + str(delay) + " minutes is more than 6 hours. "
                    "The passenger may choose an alternate flight within 6 hours "
                    "or a full refund."
                ),
            }
        )
        if extraordinary:
            warnings.append(
                "Para 3.4.4 exempts only para 3.8 facilities (meals, hotel). "
                "It does not mention the 3.4.2 refund/alternate option, so it is "
                "still shown. Confirm with the airline or DGCA."
            )

    # D5: hotel if delay > 24h, or > 6h for flights scheduled 2000-0300.
    night = _in_night_window(facts.get("scheduled_departure"))
    if night is None and delay > 360:
        warnings.append(
            "scheduled_departure missing: cannot check the 2000-0300 hotel rule (3.4.3)."
        )
    hotel_due = delay > 1440 or (night is True and delay > 360)
    if hotel_due:
        if extraordinary:
            exemptions_applied.append(
                {
                    "reason": "extraordinary_circumstances",
                    "clause_ref": "CAR 3.4.4, 1.4, 1.5",
                    "explanation": (
                        "Hotel accommodation (3.4.3) would apply, but the delay was "
                        "caused by '" + facts["cause"] + "', so the airline need not "
                        "provide para 3.8 facilities."
                    ),
                }
            )
        else:
            entitlements.append(
                {
                    "type": "hotel",
                    "amount_inr": None,
                    "clause_ref": "CAR 3.4.3, 3.8.1(b)",
                    "explanation": (
                        "Delay of " + str(delay) + " minutes qualifies for hotel "
                        "accommodation including transfers."
                    ),
                }
            )

def _require_int(facts, name):
    value = facts.get(name)
    if value is None:
        raise ValueError(name + " is required for a cancellation")
    if value < 0:
        raise ValueError(name + " must be >= 0")
    return value


def _compensation_cap_inr(block_time_minutes):
    """CAR 3.3.2: cap by block time."""
    if block_time_minutes <= 60:
        return 5000, "3.3.2(a)"
    if block_time_minutes <= 120:
        return 7500, "3.3.2(b)"
    return 10000, "3.3.2(c)"


def _evaluate_cancellation(facts, entitlements, exemptions_applied, warnings):
    block = facts.get("block_time_minutes")
    if block is None or block <= 0:
        raise ValueError("cancellation needs block_time_minutes > 0")

    notice = facts.get("notice_hours_before")  # None = never informed

    # C6: extraordinary circumstances, no compensation (3.3.4)
    if facts["cause"] in EXTRAORDINARY_CAUSES:
        exemptions_applied.append(
            {
                "reason": "extraordinary_circumstances",
                "clause_ref": "CAR 3.3.4, 1.4, 1.5",
                "explanation": (
                    "Cancellation caused by '" + facts["cause"] + "'. No "
                    "compensation is payable."
                ),
            }
        )
        entitlements.append(
            {
                "type": "refund",
                "amount_inr": None,
                "clause_ref": "CAR 3.3.1",
                "explanation": "Passenger may choose an alternate flight or a refund.",
            }
        )
        return

    # Informed 2+ weeks ahead (C1): alternate or refund only
    if notice is not None and notice >= 336:
        entitlements.append(
            {
                "type": "refund",
                "amount_inr": None,
                "clause_ref": "CAR 3.3.1",
                "explanation": "Informed at least two weeks ahead: alternate flight or refund.",
            }
        )
        return

    # Informed between 24h and 2 weeks (C2): ambiguous in the CAR
    if notice is not None and notice >= 24:
        entitlements.append(
            {
                "type": "refund",
                "amount_inr": None,
                "clause_ref": "CAR 3.3.1",
                "explanation": "Informed 24 hours to 2 weeks ahead: alternate flight or refund.",
            }
        )
        warnings.append(
            "CAR 3.3.1 and 3.3.2 are unclear for notice between 24 hours and 2 "
            "weeks. This result assumes no compensation is due."
        )
        return

    # C3: not informed, or informed under 24h
    entitlements.append(
        {
            "type": "refund",
            "amount_inr": None,
            "clause_ref": "CAR 3.3.2",
            "explanation": "Alternate flight, or full refund plus compensation.",
        }
    )

    if not facts.get("contact_info_provided", False):
        exemptions_applied.append(
            {
                "reason": "no_contact_info",
                "clause_ref": "CAR 3.3.3",
                "explanation": "No contact information was given at booking, so no financial compensation is payable.",
            }
        )
    else:
        basic = _require_int(facts, "basic_fare_inr")
        fuel = _require_int(facts, "fuel_charge_inr")
        cap, sub = _compensation_cap_inr(block)
        amount = min(cap, basic + fuel)
        entitlements.append(
            {
                "type": "compensation",
                "amount_inr": int(amount),
                "clause_ref": "CAR " + sub,
                "explanation": (
                    "Lesser of INR " + str(cap) + " and basic fare plus fuel charge "
                    "(INR " + str(basic + fuel) + ")."
                ),
            }
        )

    if facts.get("missed_connection", False) is False and facts.get("checked_in_on_time", False):
        entitlements.append(
            {
                "type": "meals",
                "amount_inr": None,
                "clause_ref": "CAR 3.3.2, 3.8.1(a)",
                "explanation": "Meals and refreshments while waiting for the alternate flight.",
            }
        )

def _evaluate_denied_boarding(facts, entitlements, exemptions_applied, warnings):
    # No extraordinary-circumstances exemption here: CAR 1.4, 1.5 and 3.3.4/3.4.4
    # cover cancellations and delays only. Weather does NOT waive denied boarding.

    # B1: volunteer, no fixed amount (3.2.1)
    if facts.get("voluntary", False):
        entitlements.append(
            {
                "type": "compensation",
                "amount_inr": None,
                "clause_ref": "CAR 3.2.1",
                "explanation": "Passenger volunteered. Benefits are whatever the airline offered; the CAR sets no fixed amount.",
            }
        )
        return

    basic = _require_int_for(facts, "basic_fare_inr", "denied boarding")
    fuel = _require_int_for(facts, "fuel_charge_inr", "denied boarding")
    base = basic + fuel
    offered = facts.get("alternate_offered", False)
    alt_delay = facts.get("alternate_delay_minutes")

    if offered:
        if alt_delay is None or alt_delay < 0:
            raise ValueError("alternate_delay_minutes (>= 0) is required when alternate_offered is true")
        if alt_delay <= 60:
            # B2: within 1 hour, no compensation (3.2.2)
            exemptions_applied.append(
                {
                    "reason": "alternate_within_one_hour",
                    "clause_ref": "CAR 3.2.2",
                    "explanation": "Alternate flight departs within one hour of the original, so no compensation is payable.",
                }
            )
            return
        if alt_delay <= 1440:
            pct, cap, sub = 2, 10000, "3.2.2(a)"
        else:
            pct, cap, sub = 4, 20000, "3.2.2(b)"
        amount = min(base * pct, cap)
        entitlements.append(
            {
                "type": "compensation",
                "amount_inr": int(amount),
                "clause_ref": "CAR " + sub,
                "explanation": (
                    str(pct * 100) + "% of basic fare plus fuel charge (INR " + str(base)
                    + "), capped at INR " + str(cap) + "."
                ),
            }
        )
    else:
        # B5: passenger does not take an alternate: full refund + 400%, max 20,000
        amount = min(base * 4, 20000)
        entitlements.append(
            {
                "type": "refund",
                "amount_inr": None,
                "clause_ref": "CAR 3.2.2(c)",
                "explanation": "Full ticket refund because no alternate flight was taken.",
            }
        )
        entitlements.append(
            {
                "type": "compensation",
                "amount_inr": int(amount),
                "clause_ref": "CAR 3.2.2(c)",
                "explanation": "400% of basic fare plus fuel charge (INR " + str(base) + "), capped at INR 20000.",
            }
        )

    # B6: connecting flights (3.2.3)
    arrival = facts.get("final_arrival_delay_minutes")
    if arrival is not None and arrival >= 180:
        warnings.append(
            "Connecting flight: arrival at the final destination was 3+ hours late, so the first-leg airline pays under CAR 3.2.3."
        )


def _require_int_for(facts, name, context):
    value = facts.get(name)
    if value is None:
        raise ValueError(name + " is required for " + context)
    if value < 0:
        raise ValueError(name + " must be >= 0")
    return value

def _evaluate_downgrade(facts, entitlements, exemptions_applied, warnings):
    # CAR 3.5.1: only involuntary downgrades are covered.
    if not facts.get("involuntary_downgrade", False):
        exemptions_applied.append(
            {
                "reason": "voluntary_downgrade",
                "clause_ref": "CAR 3.5.1",
                "explanation": "The CAR covers only involuntary downgrades.",
            }
        )
        return

    price = _require_int_for(facts, "ticket_price_inr", "downgrading")

    if facts.get("is_domestic", False):
        pct, sub = 75, "3.5.1(a)"
    else:
        km = facts.get("distance_km")
        if km is None or km <= 0:
            raise ValueError("distance_km (> 0) is required for an international downgrade")
        if km <= 1500:
            pct = 30
        elif km <= 3500:
            pct = 50
        else:
            pct = 75
        sub = "3.5.1(b)"

    amount = price * pct // 100
    entitlements.append(
        {
            "type": "refund",
            "amount_inr": int(amount),
            "clause_ref": "CAR " + sub,
            "explanation": (
                str(pct) + "% of the ticket cost including taxes (INR " + str(price) + ")."
            ),
        }
    )