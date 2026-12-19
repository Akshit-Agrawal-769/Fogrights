# FogRights Rules Table (DGCA CAR Section 3, Series M, Part IV, Rev. 4, 25.01.2023)

## A. Delays (para 3.4)

| # | Condition | Result | Clause |
|---|-----------|--------|--------|
| D1 | Checked in on time AND expected delay >= 2h, block time <= 2.5h | Meals and refreshments | 3.4.1(a), 3.8.1(a) |
| D2 | Checked in on time AND expected delay >= 3h, block time > 2.5h and <= 5h | Meals and refreshments | 3.4.1(b), 3.8.1(a) |
| D3 | Checked in on time AND expected delay >= 4h, block time > 5h | Meals and refreshments | 3.4.1(c), 3.8.1(a) |
| D4 | Domestic flight, delay > 6h (from scheduled or earlier-revised departure) | Option of alternate flight within 6h OR full refund | 3.4.2 |
| D5 | Total delay > 24h, OR delay > 6h for flights scheduled 2000-0300 | Hotel accommodation incl. transfers | 3.4.3, 3.8.1(b) |
| D6 | Delay caused by extraordinary circumstances (weather, ATC, security, etc.) | Airline not obliged to give D1-D3 and D5 facilities (para 3.8) | 3.4.4, 1.4, 1.5 |
| D7 | Any delay: who must prove the passenger was informed | Airline | 3.4.5 |

Note: 3.4.4 exempts only "Para 3.8" (meals, hotel). It does NOT mention the D4 refund option. Do not assume D4 is waived.
No cash compensation exists for delays anywhere in this CAR.

## B. Cancellations (para 3.3)

| # | Condition | Result | Clause |
|---|-----------|--------|--------|
| C1 | Informed >= 2 weeks before departure | Alternate flight or refund, as passenger accepts | 3.3.1 |
| C2 | Informed less than 2 weeks and up to 24h before departure | Alternate flight or refund, as passenger accepts | 3.3.1 |
| C3 | NOT informed per 3.3.1 (or missed a connection on the same ticket) | Alternate flight, OR compensation PLUS full refund | 3.3.2 |
| C3a | ...block time <= 1h | Compensation = lesser of INR 5,000 or (basic fare + fuel charge) | 3.3.2(a) |
| C3b | ...block time > 1h and <= 2h | Lesser of INR 7,500 or (basic fare + fuel charge) | 3.3.2(b) |
| C3c | ...block time > 2h | Lesser of INR 10,000 or (basic fare + fuel charge) | 3.3.2(c) |
| C4 | C3 and passenger already reported for original flight, waiting for alternate | Meals and refreshments | 3.3.2, 3.8.1(a) |
| C5 | No contact info (email or phone) given at booking | No financial compensation. Refund or reasonable alternate, plus meals while waiting | 3.3.3 |
| C6 | Cancellation due to extraordinary circumstances | No compensation | 3.3.4, 1.4, 1.5 |
| C7 | Refund mechanics | Per CAR Section 3, Series M, Part II | 3.3.5 |

AMBIGUITY (decide with your friend, write the choice in code comments):
3.3.1 gives only "alternate flight or refund" for notice between 2 weeks and 24 hours.
3.3.2 pays compensation to those "not informed as per 3.3.1". It is unclear whether the
2-weeks-to-24-hours window counts as "informed". Suggested reading: pay compensation only
when notice was under 24h (or none), and add a warning in the output.

## C. Denied boarding (para 3.2)

| # | Condition | Result | Clause |
|---|-----------|--------|--------|
| B1 | Volunteer gave up seat | Whatever benefits the airline offers (no fixed amount) | 3.2.1 |
| B2 | Involuntary, alternate flight departs within 1h of original | No compensation | 3.2.2 |
| B3 | Involuntary, alternate departs within 24h of original | 200% of (basic fare + fuel charge), max INR 10,000 | 3.2.2(a) |
| B4 | Involuntary, alternate departs more than 24h after original | 400% of (basic fare + fuel charge), max INR 20,000 | 3.2.2(b) |
| B5 | Involuntary, passenger declines alternate | Full ticket refund PLUS 400%, max INR 20,000 | 3.2.2(c) |
| B6 | Connecting flights, denied on first leg, reaches final destination >= 3h late | First-leg airline pays per 3.2.2 | 3.2.3 |

Extraordinary-circumstances exemption is written for cancellations and delays only, not denied boarding.

## D. Downgrading (para 3.5)

| # | Condition | Result | Clause |
|---|-----------|--------|--------|
| G1 | Involuntary downgrade, domestic | Refund 75% of ticket cost incl. taxes | 3.5.1(a) |
| G2 | International, 1500 km or less | 30% of ticket cost incl. taxes | 3.5.1(b) |
| G3 | International, 1500-3500 km | 50% | 3.5.1(b) |
| G4 | International, more than 3500 km | 75% | 3.5.1(b) |

Boundary note: the text says "1500 km or less" for 30% and "more than 3500 km" for 75%, so exactly
1500 km = 30% and exactly 3500 km = 50%.

## E. Other clauses to use

| Clause | Use |
|--------|-----|
| 3.6.1 | Foreign carriers: home-country rules OR 3.2.2/3.3.2/3.5.1 amounts |
| 3.7.1 | Compensation paid in cash, bank transfer, or travel vouchers with passenger's signed agreement |
| 3.10.1 | Alternate airport offered: airline pays transfer, unless passenger told >= 6h ahead |
| 3.9.1-3.9.3 | Redress path for the grievance packet: airline first, then Air Sewa App/Portal, then statutory body/court |
| 3.10.4, 3.10.5 | Airline Nodal Officer and Appellate Authority, unique complaint reference number |

## F. Input fields this implies (update CONTRACT.md)

disruption_type (delay | cancellation | denied_boarding | downgrade), cause, block_time_minutes,
delay_minutes, checked_in_on_time, is_domestic, scheduled_departure (for the 2000-0300 rule),
notice_hours_before, missed_connection, contact_info_provided, basic_fare_inr, fuel_charge_inr,
ticket_price_inr, voluntary, alternate_offered, alternate_delay_minutes, distance_km, final_arrival_delay_minutes