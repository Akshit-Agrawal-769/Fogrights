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
  "disruption_type": "delay",         # "delay" | "cancellation" | "denied_boarding" | "downgrade"
  "cause": "weather",                 # "weather" | "atc" | "security" | "airline_control" | "other_extraordinary" | "unknown"
  "is_domestic": True,                # bool
  "block_time_minutes": 120,          # int. Scheduled block time (CAR 2.9)
  "scheduled_departure": "2026-12-17T06:30:00+05:30",  # ISO string, needed for the 2000-0300 rule (3.4.3)
  "origin": "DEL",
  "destination": "BOM",

  # delays (3.4)
  "delay_minutes": 190,               # int, 0 if not a delay
  "checked_in_on_time": True,         # bool

  # cancellations (3.3)
  "notice_hours_before": None,        # number | None. How early the passenger was told
  "missed_connection": False,         # bool
  "contact_info_provided": True,      # bool (email or phone given at booking, 3.3.3)

  # denied boarding (3.2)
  "voluntary": False,                 # bool, True if passenger volunteered
  "alternate_offered": False,         # bool
  "alternate_delay_minutes": None,    # int | None. Alternate departs this long after original
  "final_arrival_delay_minutes": None,# int | None. For connecting flights (3.2.3)

  # money, whole rupees only
  "basic_fare_inr": 5000,             # int
  "fuel_charge_inr": 500,             # int
  "ticket_price_inr": 5500,           # int, includes taxes (downgrading, 3.5)

  # downgrading (3.5)
  "distance_km": None,                 # int | None, for international downgrades
  "involuntary_downgrade": False     # bool, True if the passenger was moved to a lower class against their will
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