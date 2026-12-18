"""DGCA passenger-rights rules engine.

Based on DGCA CAR Section 3, Series M, Part IV, Rev. 4 (25.01.2023).
Pure Python: no AWS, no file access, no network.
Do not import anything from the rest of `router` (cases.py needs boto3).
"""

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

