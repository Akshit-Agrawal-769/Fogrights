# Rules engine schema

`engine.rules.evaluate_case(case, as_of=None) -> dict` (`src/engine/rules.py`). Pure Python, no AWS imports.
Called by the router at `POST /evaluate` and `POST /cases/{id}/evaluate`; the packet builder
(`router.packet.build_packet`) consumes its output.

## Input

```json
{
  "flight": { ... },
  "events": [ { "timestamp": "...", "type": "delay_notice|cancellation_notice|cause_update|alternate_offer", "details": { ... } } ],
  "evidence_types": ["boarding_pass", "ticket", "delay_notice", "cancellation_notice", "receipt"]
}
```

Unknown values are never defaulted. Anything missing that the engine needs is returned in `missing_inputs`.
Times are read as IST; a trailing `Z` or an offset is converted to IST first. Money is whole rupees (rounded down).

| Field (`flight`) | Used for | Notes |
|---|---|---|
| `carrier_type` | scope | `indian` or `foreign` (foreign is out of scope in v1) |
| `disruption_type` | scope | `delay`, `cancellation`, `denied_boarding`, `downgrade` |
| `is_domestic` | 3.4.2, 3.5.1 | true / false / null (unknown becomes an open point) |
| `scheduled_departure`, `revised_departure` | delay length | ISO-8601 |
| `previous_revised_departure`, `previous_revised_communicated_at` | 3.4.2 baseline | an earlier revision counts as the baseline only if told more than 24h before the original departure |
| `cancellation_noticed_at` | 3.3.1 / 3.3.2 notice tier | |
| `block_time_minutes` | meal threshold, compensation cap | required for delay and cancellation |
| `cause_category` | 1.4 / 1.5 exemption | `extraordinary`, `operational`, `ambiguous_third_party`, `unspecified` (generic text such as "operational reasons" is treated as `unspecified`) |
| `basic_fare_inr`, `fuel_surcharge_inr` | cancellation cap, denied-boarding amount | |
| `checked_in_on_time`, `contact_details_provided` | 3.4.1, 3.3.2, 3.3.3 | true / false / null |
| `alternate_offered`, `alternate_refused`, `missed_connection_same_ticket` | 3.3.2 | |
| `voluntary`, `alternate_taken`, `alternate_departure_delay_minutes`, `final_arrival_delay_minutes` | denied boarding 3.2 | |
| `involuntary_downgrade`, `ticket_price_inr`, `distance_km` | downgrade 3.5 | `distance_km` only for international |
| `payment_mode` | refund note | `credit_card`, `cash`, `agent` have a specific timeline; others get a generic note |

## Output

```json
{
  "verdict": "ELIGIBLE | CONDITIONALLY_ELIGIBLE | EXEMPTION_POSSIBLE | DISPUTED_CHECK_MANUALLY | NO_ENTITLEMENT_YET | INSUFFICIENT_INFO | OUT_OF_SCOPE",
  "summary": "...",
  "rules_effective": { "part_iv": "...", "part_ii": "...", "part_ii_active": true, "timezone": "..." },
  "computed": { "delay_minutes": 435, "refund_delay_minutes": 435, "notice_hours": 4.0 },
  "clauses": [ { "clause": "Para 3.4.2", "regulation": "...", "fact_used": "...", "conclusion": "..." } ],
  "entitlements": [ { "type": "meals", "label": "...", "details": "...", "caution": "...", "amount_inr": null } ],
  "missing_evidence": [ { "item": "...", "reason": "..." } ],
  "missing_inputs": [ { "field": "block_time_minutes", "label": "...", "reason": "..." } ],
  "warnings": [ "..." ]
}
```

`INSUFFICIENT_INFO` means a fact the engine needs is missing; no entitlements are shown. `NO_ENTITLEMENT_YET`
means the facts given trigger nothing under the CAR. Wording is always "may be entitled", never a guarantee.
