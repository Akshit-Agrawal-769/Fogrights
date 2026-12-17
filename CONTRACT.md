# FogRights Interface Contract

evaluate(facts: dict) -> dict   (in src/router/rules.py)

Rules:
- Pure Python: no AWS, no file access, no network.
- Import nothing from the rest of `router` (cases.py needs boto3).
- Numbers may arrive as Decimal. Never mix Decimal with float.
- Money is int rupees.
- Bad input raises ValueError with a clear message.

## Input: facts

```python
{
  "disruption_type": "delay",        # "delay" | "cancellation" | "denied_boarding" | "diversion"
  "delay_minutes": 190,              # int, 0 if not a delay
  "notice_hours_before": None,       # number | None. How early the airline told the passenger (cancellations)
  "block_time_minutes": 120,         # int. Scheduled flight duration
  "ticket_class": "economy",         # "economy" | "business"
  "cause": "weather",                # "weather" | "airline_control" | "atc" | "security" | "unknown"
  "voluntary_denied_boarding": False,# bool, only for denied boarding
  "alternate_offered": False,        # bool
  "scheduled_departure": "2026-12-17T06:30:00+05:30",  # ISO string
  "origin": "DEL",
  "destination": "BOM"
}
```

## Output

```python
{
  "eligible": True,
  "entitlements": [
    {
      "type": "meals",               # "meals" | "refund" | "alternate_flight" | "compensation" | "hotel" | "transport"
      "amount_inr": None,            # int | None
      "clause_ref": "CAR clause number",
      "explanation": "Plain-English reason this applies to this passenger."
    }
  ],
  "exemptions_applied": [
    {
      "reason": "extraordinary_circumstances",
      "clause_ref": "CAR clause number",
      "explanation": "Compensation waived because cause is weather."
    }
  ],
  "warnings": ["cause was 'unknown', result assumes airline-controlled"]
}
```

## Notes
- The Lambda merges the stored `flight` and the `disruption` into one flat dict before calling `evaluate`.
- Field names may change after the DGCA CAR is read. Update this file and tell each other when they do.