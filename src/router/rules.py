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

