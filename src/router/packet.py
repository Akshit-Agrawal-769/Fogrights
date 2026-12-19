"""Grievance packet generator. Pure Python: no AWS, no file access, no network.

build_packet(facts, result, manifest) -> Markdown string.
Based on DGCA CAR Section 3, Series M, Part IV, Rev. 4 (25.01.2023).
"""


def _line(label, value):
    if value is None or value == "":
        return ""
    return "- **" + label + ":** " + str(value) + "\n"


def build_packet(facts: dict, result: dict, manifest: dict, case_id: str = "") -> str:
    if not isinstance(facts, dict) or not isinstance(result, dict):
        raise ValueError("facts and result must be dicts")
    manifest = manifest or {}

    out = []
    out.append("# Passenger Grievance Packet\n\n")
    if case_id or manifest.get("case_id"):
        out.append("Case reference: " + str(case_id or manifest.get("case_id")) + "\n\n")

    # 1. What happened
    out.append("## 1. Flight and disruption\n\n")
    out.append(_line("Type of disruption", str(facts.get("disruption_type", "")).replace("_", " ")))
    origin, dest = facts.get("origin"), facts.get("destination")
    out.append(_line("Route", (str(origin) + " to " + str(dest)) if origin and dest else None))
    out.append(_line("Scheduled departure", facts.get("scheduled_departure")))
    out.append(_line("Delay (minutes)", facts.get("delay_minutes")))
    out.append(_line("Cause reported", str(facts.get("cause", "")).replace("_", " ")))
    out.append("\n")

    # 2. Entitlements
    out.append("## 2. What the DGCA CAR entitles the passenger to\n\n")
    entitlements = result.get("entitlements", [])
    if entitlements:
        for e in entitlements:
            amount = ""
            if e.get("amount_inr") is not None:
                amount = " (INR " + str(e["amount_inr"]) + ")"
            out.append("- **" + str(e["type"]).replace("_", " ").title() + amount + "** ["
                       + str(e["clause_ref"]) + "]: " + str(e["explanation"]) + "\n")
    else:
        out.append("No entitlement was identified under the CAR for the facts provided.\n")
    out.append("\n")

    # 3. Exemptions and warnings, stated honestly
    exemptions = result.get("exemptions_applied", [])
    warnings = result.get("warnings", [])
    if exemptions or warnings:
        out.append("## 3. Limits and open points\n\n")
        for x in exemptions:
            out.append("- Exemption [" + str(x["clause_ref"]) + "]: " + str(x["explanation"]) + "\n")
        for w in warnings:
            out.append("- Note: " + str(w) + "\n")
        out.append("\n")

    # 4. Evidence
    out.append("## 4. Evidence record\n\n")
    entries = manifest.get("entries", [])
    if entries:
        if manifest.get("chain_valid", False):
            out.append("The evidence hash chain verified as intact when this packet was generated.\n\n")
        else:
            out.append("**Warning: the evidence hash chain did NOT verify. Treat this record with caution.**\n\n")
        out.append("| # | Recorded at | SHA-256 of file | Size (bytes) |\n")
        out.append("|---|-------------|-----------------|--------------|\n")
        for en in entries:
            out.append("| " + str(en.get("seq")) + " | " + str(en.get("recorded_at")) + " | "
                       + str(en.get("file_sha256")) + " | " + str(en.get("size_bytes")) + " |\n")
        out.append("\nChain head hash: `" + str(manifest.get("head_hash", "")) + "`\n\n")
    else:
        out.append("No evidence files have been recorded for this case.\n\n")

    # 5. Redress path (CAR 3.9)
    out.append("## 5. How to escalate (CAR 3.9)\n\n")
    out.append("1. Complain directly to the airline and ask for the complaint reference number (CAR 3.9.1, 3.10.5).\n")
    out.append("2. If the airline does not provide the compensation or facilities, file the grievance on the Air Sewa App or Portal (CAR 3.9.2).\n")
    out.append("3. If still unresolved, approach a statutory body or court under applicable law (CAR 3.9.3).\n\n")

    out.append("---\n")
    out.append("This packet explains the DGCA CAR text (Rev. 4, 25.01.2023). It is not legal advice.\n")
    return "".join(out)