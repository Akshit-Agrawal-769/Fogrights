"""Grievance packet generator (server-side, pure Python: no AWS, no file access, no network).

build_packet(flight, result, manifest, case_id="") -> Markdown string.

`result` is the output of engine.rules.evaluate_case and `manifest` is the output of
router.manifest.build_manifest (or {} when no case/evidence exists). Building the packet on the
server means the verdict and the evidence-chain validity come from the engine and the real chain,
not from values the browser typed in.

The escalation steps cite only CAR Part IV para 3.9 (the text is in docs/). This is a plain-language
summary of what the CAR says, not legal advice.
"""

from __future__ import annotations

from typing import Any

NOT_LEGAL_ADVICE = (
    "This packet explains the DGCA CAR text (Part IV, Rev. 4 dated 25.01.2023). "
    "It is decision support, not legal advice."
)


def _cell(value: Any) -> str:
    """Make a value safe for a Markdown table cell."""
    return str(value if value is not None else "").replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _line(label: str, value: Any) -> str:
    if value is None or str(value).strip() == "":
        return ""
    return f"- **{label}:** {str(value).strip()}\n"


def _money(amount: Any) -> str:
    try:
        return f" (INR {int(amount):,})"
    except (TypeError, ValueError):
        return ""


def build_packet(flight: dict, result: dict, manifest: dict | None, case_id: str = "") -> str:
    if not isinstance(flight, dict) or not isinstance(result, dict):
        raise ValueError("flight and result must be dicts")
    manifest = manifest or {}
    computed = result.get("computed") or {}
    out: list[str] = []

    out.append("# Passenger Grievance Packet\n\n")
    ref = case_id or manifest.get("case_id")
    if ref:
        out.append(f"Case reference: {ref}\n\n")

    # 1. What happened
    out.append("## 1. Flight and disruption\n\n")
    disruption = str(flight.get("disruption_type") or "").replace("_", " ")
    out.append(_line("Airline and flight", f"{flight.get('airline', '')} {flight.get('flight_number', '')}"))
    origin, dest = flight.get("origin"), flight.get("destination")
    out.append(_line("Route", f"{origin} to {dest}" if origin and dest else None))
    out.append(_line("Type of disruption", disruption))
    out.append(_line("Scheduled departure", flight.get("scheduled_departure")))
    out.append(_line("Revised departure", flight.get("revised_departure")))
    out.append(_line("Cancellation notified at", flight.get("cancellation_noticed_at")))
    out.append(_line("Delay (minutes)", computed.get("delay_minutes")))
    out.append(_line("Notice before departure (hours)", computed.get("notice_hours")))
    cause = flight.get("stated_cause")
    category = str(flight.get("cause_category") or "").replace("_", " ")
    out.append(_line("Cause stated by the airline", f"{cause} ({category})" if cause and category else cause or category))
    out.append("\n")

    # 2. Verdict
    out.append("## 2. Result of the rules check\n\n")
    out.append(f"**{result.get('verdict', 'UNKNOWN')}** - {result.get('summary', '')}\n\n")

    # 3. Entitlements and clauses
    out.append("## 3. What the DGCA CAR says applies\n\n")
    entitlements = result.get("entitlements") or []
    if entitlements:
        for e in entitlements:
            line = f"- **{e.get('label', e.get('type', ''))}**{'' if '(INR' in str(e.get('label')) else _money(e.get('amount_inr'))}"
            if e.get("details"):
                line += f": {e['details']}"
            if e.get("caution"):
                line += f" _{e['caution']}_"
            out.append(line + "\n")
    else:
        out.append("No entitlement was identified under the CAR for the facts provided.\n")
    out.append("\n")
    clauses = result.get("clauses") or []
    if clauses:
        out.append("| Clause | Fact used | What it means |\n|---|---|---|\n")
        for c in clauses:
            out.append(f"| {_cell(c.get('clause'))} | {_cell(c.get('fact_used'))} | {_cell(c.get('conclusion'))} |\n")
        out.append("\n")

    # 4. Limits and open points, stated honestly
    open_inputs = result.get("missing_inputs") or []
    open_evidence = result.get("missing_evidence") or []
    warnings = result.get("warnings") or []
    out.append("## 4. Limits and open points\n\n")
    if open_inputs or open_evidence or warnings:
        for m in open_inputs:
            out.append(f"- [ ] Information needed: {m.get('label')} - {m.get('reason')}\n")
        for m in open_evidence:
            out.append(f"- [ ] {m.get('item')} - {m.get('reason')}\n")
        for w in warnings:
            out.append(f"- Note: {w}\n")
    else:
        out.append("No open points were identified for the facts provided.\n")
    out.append("\n")

    # 5. Evidence
    out.append("## 5. Evidence record\n\n")
    entries = manifest.get("entries") or []
    if entries:
        if manifest.get("chain_valid", False):
            out.append("The evidence hash chain verified as intact when this packet was generated.\n\n")
        else:
            out.append("**Warning: the evidence hash chain did NOT verify. Treat this record with caution.**\n\n")
        out.append("| # | Recorded at (UTC) | SHA-256 of file | Size (bytes) |\n|---|---|---|---|\n")
        for en in entries:
            out.append(
                f"| {_cell(en.get('seq'))} | {_cell(en.get('recorded_at'))} | {_cell(en.get('file_sha256'))} "
                f"| {_cell(en.get('size_bytes'))} |\n"
            )
        out.append(f"\nChain head hash: `{manifest.get('head_hash', '')}`\n\n")
        out.append("Keep this head hash. If it matches the value shown in the verifier later, the record has not changed.\n\n")
    else:
        out.append("No evidence files have been recorded for this case.\n\n")

    # 6. Draft complaint
    airline = flight.get("airline") or "the airline"
    out.append("## 6. Draft complaint (edit before sending)\n\n")
    out.append(f"To: The Nodal Officer and the Appellate Authority, {airline}\n\n")
    out.append("Copy: Air Sewa App or Portal\n\n")
    out.append(f"Subject: Request under DGCA CAR Section 3, Series M, Part IV - {flight.get('airline', '')} "
               f"{flight.get('flight_number', '')}\n\n")
    out.append("Dear Sir or Madam,\n\n")
    route = f" ({origin} to {dest})" if origin and dest else ""
    when = f" scheduled for {flight.get('scheduled_departure')}" if flight.get("scheduled_departure") else ""
    out.append(f"I held a confirmed booking on {flight.get('airline', '')} {flight.get('flight_number', '')}{route}{when}. "
               f"The flight was affected by a {disruption or 'disruption'}")
    out.append(f" (reason given: {cause}).\n\n" if cause else ".\n\n")
    labels = [str(e.get("label", e.get("type", ""))) for e in entitlements]
    if labels:
        out.append("I respectfully request the facilities, refund or rebooking, and compensation that the CAR provides in "
                   "these circumstances, in particular: " + "; ".join(labels) + ".\n\n")
    else:
        out.append("I respectfully request a written explanation of the entitlements that apply to me under the CAR.\n\n")
    if entries:
        out.append("My supporting records are preserved with SHA-256 hashes in an evidence chain "
                   f"(head hash {manifest.get('head_hash', '')}).\n\n")
    out.append("Please acknowledge this complaint with a unique reference number (CAR 3.10.5).\n\n")
    out.append("Passenger name: [your name]\n\nBooking reference: [your booking reference]\n\nContact: [your phone or email]\n\n")

    # 7. Redress path (CAR 3.9)
    out.append("## 7. How to escalate (CAR 3.9)\n\n")
    out.append("1. Complain directly to the airline's Nodal Officer and ask for the complaint reference number (CAR 3.9.1, 3.10.4, 3.10.5).\n")
    out.append("2. If the airline does not provide the compensation or facilities, file the grievance on the Air Sewa App or Portal (CAR 3.9.2).\n")
    out.append("3. If still unresolved, you may approach a statutory body or court under applicable law (CAR 3.9.3).\n\n")

    out.append("---\n")
    out.append(NOT_LEGAL_ADVICE + "\n")
    return "".join(out)
