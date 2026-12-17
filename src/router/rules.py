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

    # TODO: delay rules (para 3.4), then cancellations, denied boarding, downgrading.

    return {
        "eligible": bool(entitlements),
        "entitlements": entitlements,
        "exemptions_applied": exemptions_applied,
        "warnings": warnings,
    }