const SCENARIOS = {
  fog_delay: {
    airline: "IndiGo",
    flight_number: "6E-2041",
    carrier_type: "indian",
    origin: "DEL",
    destination: "BOM",
    disruption_type: "delay",
    scheduled_departure: "2026-12-18T07:00",
    revised_departure: "2026-12-18T14:15",
    cancellation_noticed_at: "",
    block_time_minutes: 130,
    cause_category: "extraordinary",
    stated_cause: "Dense fog at Delhi IGI (CAT IIIB low visibility)",
    basic_fare_inr: 4200,
    fuel_surcharge_inr: 800,
    payment_mode: "credit_card",
    checked_in_on_time: true,
    contact_details_provided: true,
    alternate_refused: false,
  },
  op_cancel: {
    airline: "Air India",
    flight_number: "AI-805",
    carrier_type: "indian",
    origin: "DEL",
    destination: "BLR",
    disruption_type: "cancellation",
    scheduled_departure: "2026-12-19T09:00",
    revised_departure: "",
    cancellation_noticed_at: "2026-12-19T05:00",
    block_time_minutes: 165,
    cause_category: "operational",
    stated_cause: "Crew rostering / operational cancellation",
    basic_fare_inr: 5400,
    fuel_surcharge_inr: 950,
    payment_mode: "credit_card",
    checked_in_on_time: true,
    contact_details_provided: true,
    alternate_refused: false,
  },
  azure_outage: {
    airline: "Akasa Air",
    flight_number: "QP-1120",
    carrier_type: "indian",
    origin: "BOM",
    destination: "DEL",
    disruption_type: "delay",
    scheduled_departure: "2026-12-18T22:30",
    revised_departure: "2026-12-19T05:00",
    cancellation_noticed_at: "",
    block_time_minutes: 135,
    cause_category: "ambiguous_third_party",
    stated_cause: "Third-party cloud / Azure check-in system outage",
    basic_fare_inr: 4800,
    fuel_surcharge_inr: 700,
    payment_mode: "agent",
    checked_in_on_time: true,
    contact_details_provided: true,
    alternate_refused: false,
  },
  foreign_carrier: {
    airline: "Lufthansa",
    flight_number: "LH-761",
    carrier_type: "foreign",
    origin: "DEL",
    destination: "FRA",
    disruption_type: "delay",
    scheduled_departure: "2026-12-18T03:30",
    revised_departure: "2026-12-18T10:30",
    cancellation_noticed_at: "",
    block_time_minutes: 510,
    cause_category: "operational",
    stated_cause: "Technical inspection",
    basic_fare_inr: 32000,
    fuel_surcharge_inr: 4500,
    payment_mode: "credit_card",
    checked_in_on_time: true,
    contact_details_provided: true,
    alternate_refused: false,
  },
};

const EMPTY_MANIFEST = { entries: [], head_hash: "0".repeat(64), chain_valid: true };

const state = {
  caseId: null,
  token: null,
  manifest: { ...EMPTY_MANIFEST },
  uploadedTypes: new Set(),
  lastEval: null,
};

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function apiBase() {
  return $("apiBase").value.trim().replace(/\/+$/, "");
}

function setUploadStatus(msg, isError = false) {
  const el = $("uploadStatus");
  el.textContent = msg;
  el.classList.toggle("status-error", isError);
}

function showCaseNotice(type, html) {
  const box = $("capabilityBox");
  box.className = `notice-box ${type === "error" ? "notice-error" : ""}`;
  box.innerHTML = html;
  box.classList.remove("hidden");
}

function readFormFlight() {
  return {
    airline: $("airline").value.trim(),
    flight_number: $("flightNumber").value.trim(),
    carrier_type: $("carrierType").value,
    origin: $("origin").value.trim().toUpperCase(),
    destination: $("destination").value.trim().toUpperCase(),
    disruption_type: $("disruptionType").value,
    scheduled_departure: $("scheduledDeparture").value,
    revised_departure: $("revisedDeparture").value || null,
    cancellation_noticed_at: $("cancellationNoticedAt").value || null,
    block_time_minutes: Number($("blockTimeMinutes").value) || 120,
    cause_category: $("causeCategory").value,
    stated_cause: $("statedCause").value.trim(),
    basic_fare_inr: Number($("basicFare").value) || 0,
    fuel_surcharge_inr: Number($("fuelSurcharge").value) || 0,
    payment_mode: $("paymentMode").value,
    booked_via_agent: $("paymentMode").value === "agent",
    checked_in_on_time: $("checkedInOnTime").checked,
    contact_details_provided: $("contactDetailsProvided").checked,
    alternate_refused: $("alternateRefused").checked,
  };
}

function fillFormFlight(f) {
  $("airline").value = f.airline || "";
  $("flightNumber").value = f.flight_number || "";
  $("carrierType").value = f.carrier_type || "indian";
  $("origin").value = f.origin || "";
  $("destination").value = f.destination || "";
  $("disruptionType").value = f.disruption_type || "delay";
  $("scheduledDeparture").value = (f.scheduled_departure || "").slice(0, 16);
  $("revisedDeparture").value = (f.revised_departure || "").slice(0, 16);
  $("cancellationNoticedAt").value = (f.cancellation_noticed_at || "").slice(0, 16);
  $("blockTimeMinutes").value = f.block_time_minutes ?? 120;
  $("causeCategory").value = f.cause_category || "operational";
  $("statedCause").value = f.stated_cause || "";
  $("basicFare").value = f.basic_fare_inr ?? 0;
  $("fuelSurcharge").value = f.fuel_surcharge_inr ?? 0;
  $("paymentMode").value = f.payment_mode || "credit_card";
  $("checkedInOnTime").checked = f.checked_in_on_time !== false;
  $("contactDetailsProvided").checked = f.contact_details_provided !== false;
  $("alternateRefused").checked = Boolean(f.alternate_refused);
}

// Deterministic DGCA rules engine (JS mirror of src/engine/rules.py)
function evaluateCaseLocal(flight, evidenceTypes) {
  const partIV = "DGCA CAR Section 3, Series M, Part IV (Rev. 4, 2023-01-25)";
  const partII = "DGCA CAR Section 3, Series M, Part II (Rev. 3, 2026-03-26)";
  const clauses = [];
  const entitlements = [];
  const missing = [];

  if (flight.carrier_type === "foreign") {
    return {
      verdict: "OUT_OF_SCOPE",
      summary: "Not modeled in v1. Foreign carriers are outside the scope of this DGCA domestic/Indian-carrier v1 engine.",
      rules_effective: { part_iv: partIV, part_ii: partII },
      clauses: [{ clause: "Scope (v1)", regulation: "FogRights Scope", fact_used: `carrier_type=foreign (${flight.airline})`, conclusion: "Not modeled in v1." }],
      entitlements: [],
      missing_evidence: [],
    };
  }

  if (!["delay", "cancellation"].includes(flight.disruption_type)) {
    return {
      verdict: "OUT_OF_SCOPE",
      summary: `Disruption type '${flight.disruption_type}' is outside v1 scope. Please review manually.`,
      rules_effective: { part_iv: partIV, part_ii: partII },
      clauses: [{ clause: "Scope (v1)", regulation: "FogRights Scope", fact_used: `disruption_type=${flight.disruption_type}`, conclusion: "Only delays and cancellations are modeled in v1." }],
      entitlements: [],
      missing_evidence: [],
    };
  }

  if (!evidenceTypes.has("boarding_pass") && !evidenceTypes.has("ticket")) {
    missing.push({ item: "Boarding pass or confirmed e-ticket", reason: "Needed to prove confirmed booking and timely check-in (Para 3.4)." });
  }
  if (!evidenceTypes.has("delay_notice") && !evidenceTypes.has("cancellation_notice")) {
    missing.push({ item: "Airline SMS / email notice or departure-board photo", reason: "Establishes stated cause and notice timestamp." });
  }

  const refundMap = {
    cash: "Immediate refund at the airline office where the ticket was purchased.",
    credit_card: "Refund to cardholder account within 7 days of cancellation.",
    agent: "Airline must ensure refund completion within 14 working days via travel agent/OTA.",
  };
  const refundNote = flight.booked_via_agent ? refundMap.agent : (refundMap[flight.payment_mode] || refundMap.credit_card);

  const sched = flight.scheduled_departure ? new Date(flight.scheduled_departure) : null;
  const block = Number(flight.block_time_minutes) || 120;

  if (flight.disruption_type === "delay") {
    const rev = flight.revised_departure ? new Date(flight.revised_departure) : null;
    const delayMin = sched && rev ? Math.max(0, Math.floor((rev - sched) / 60000)) : 0;
    const hr = sched ? sched.getHours() : 12;
    const min = sched ? sched.getMinutes() : 0;
    const nightWindow = hr >= 20 || hr < 3 || (hr === 3 && min === 0);
    const mealReq = block <= 150 ? 120 : block <= 300 ? 180 : 240;

    clauses.push({
      clause: "Para 3.4",
      regulation: partIV,
      fact_used: `disruption=delay, delay_minutes=${delayMin}`,
      conclusion: "Delays carry no cash compensation under DGCA CAR Part IV; only facilities and refund/rebooking rights apply.",
    });

    if (flight.cause_category === "extraordinary") {
      clauses.push({
        clause: "Para 1.4 & 1.5",
        regulation: partIV,
        fact_used: `stated_cause=${flight.stated_cause} (extraordinary)`,
        conclusion: "Extraordinary circumstances (e.g., dense fog) may exempt delay facilities/compensation, but do not erase refund/rebooking rights.",
      });
      if (delayMin > 360) {
        clauses.push({ clause: "Para 3.4.2", regulation: partIV, fact_used: `delay_minutes=${delayMin} (>360m)`, conclusion: "Delay > 6h triggers alternate flight within 6h or full refund." });
        entitlements.push({ label: "Full refund or alternate flight", details: `Delay > 6h. ${refundNote}` });
      }
      return {
        verdict: "EXEMPTION_POSSIBLE",
        summary: "The airline may claim an extraordinary-circumstances exemption (e.g., dense fog) for delay facilities, but refund and rebooking rights remain intact for qualifying delays.",
        rules_effective: { part_iv: partIV, part_ii: partII },
        clauses,
        entitlements,
        missing_evidence: missing,
      };
    }

    if (flight.cause_category === "ambiguous_third_party") {
      clauses.push({
        clause: "Para 1.4 & 1.5",
        regulation: partIV,
        fact_used: `stated_cause=${flight.stated_cause} (ambiguous third-party outage)`,
        conclusion: "Third-party IT/cloud outages are neither automatically exempt nor automatically non-exempt; requires manual review.",
      });
      if (delayMin >= mealReq) entitlements.push({ label: "Meals & refreshments (if non-exempt)", details: `Delay ${delayMin}m >= ${mealReq}m threshold (Para 3.4.1).` });
      if (delayMin > 360) entitlements.push({ label: "Full refund or alternate flight", details: `Delay > 6h (Para 3.4.2). ${refundNote}` });
      return {
        verdict: "DISPUTED_CHECK_MANUALLY",
        summary: "Cause is an ambiguous third-party outage. Exemption is disputed and requires manual review of airline reasonable measures.",
        rules_effective: { part_iv: partIV, part_ii: partII },
        clauses,
        entitlements,
        missing_evidence: missing,
      };
    }

    if (delayMin >= mealReq) {
      clauses.push({ clause: "Para 3.4.1", regulation: partIV, fact_used: `delay_minutes=${delayMin} >= ${mealReq}m`, conclusion: "Passenger may be entitled to free meals and refreshments." });
      entitlements.push({ label: "Meals & refreshments", details: `Delay ${delayMin}m meets ${mealReq}m threshold for ${block}m block time.` });
    }
    if (delayMin > 360) {
      clauses.push({ clause: "Para 3.4.2", regulation: partIV, fact_used: `delay_minutes=${delayMin} (>360m)`, conclusion: "Passenger may be entitled to an alternate flight within 6h or full refund." });
      entitlements.push({ label: "Alternate flight or full refund", details: `Delay > 6h. ${refundNote}` });
    }
    if ((nightWindow && delayMin > 360) || delayMin > 1440) {
      clauses.push({ clause: "Para 3.4.3", regulation: partIV, fact_used: `night_window=${nightWindow}, delay_minutes=${delayMin}`, conclusion: "Passenger may be entitled to free hotel accommodation and transfers." });
      entitlements.push({ label: "Hotel accommodation & transfers", details: nightWindow ? "Scheduled 20:00–03:00 with delay > 6h." : "Delay > 24h." });
    }

    const verdict = entitlements.length === 0 || missing.length > 0 || !flight.checked_in_on_time ? "CONDITIONALLY_ELIGIBLE" : "ELIGIBLE";
    return {
      verdict,
      summary: verdict === "ELIGIBLE" ? "Passenger may be entitled to the listed DGCA delay facilities and/or refund/rebooking options." : "Passenger may be entitled to DGCA delay protections, subject to thresholds and missing evidence.",
      rules_effective: { part_iv: partIV, part_ii: partII },
      clauses,
      entitlements,
      missing_evidence: missing,
    };
  }

  // Cancellation
  const noticed = flight.cancellation_noticed_at ? new Date(flight.cancellation_noticed_at) : null;
  const noticeHours = sched && noticed ? Math.max(0, (sched - noticed) / 3600000) : 0;
  const maxCap = block <= 60 ? 5000 : block <= 120 ? 7500 : 10000;
  const fareComp = (Number(flight.basic_fare_inr) || 0) + (Number(flight.fuel_surcharge_inr) || 0);
  const compCap = fareComp > 0 ? Math.min(maxCap, fareComp) : maxCap;

  clauses.push({
    clause: "Para 3.3.2 & Part II Rev. 3",
    regulation: `${partIV} / ${partII}`,
    fact_used: `disruption=cancellation, notice_hours=${noticeHours.toFixed(1)}`,
    conclusion: "Passenger may choose a full refund (including UDF/ADF/PSF) or an alternate flight; no forced credit shell.",
  });
  entitlements.push({ label: "Full refund or alternate flight", details: refundNote });

  if (flight.cause_category === "extraordinary") {
    clauses.push({ clause: "Para 3.3.4 & 1.4/1.5", regulation: partIV, fact_used: `stated_cause=${flight.stated_cause}`, conclusion: "Extraordinary circumstances may exempt cash compensation, while refund/alternate flight remains." });
    return { verdict: "EXEMPTION_POSSIBLE", summary: "Airline may claim extraordinary circumstances to exempt cash compensation, but full refund or alternate flight rights still apply.", rules_effective: { part_iv: partIV, part_ii: partII }, clauses, entitlements, missing_evidence: missing };
  }
  if (flight.cause_category === "ambiguous_third_party") {
    clauses.push({ clause: "Para 3.3.4 & 1.4/1.5", regulation: partIV, fact_used: `stated_cause=${flight.stated_cause}`, conclusion: "Third-party outage exemption is ambiguous and requires manual review." });
    return { verdict: "DISPUTED_CHECK_MANUALLY", summary: "Cancellation cause is an ambiguous third-party outage; compensation requires manual review.", rules_effective: { part_iv: partIV, part_ii: partII }, clauses, entitlements, missing_evidence: missing };
  }

  if (noticeHours < 24 && flight.contact_details_provided && !flight.alternate_refused) {
    clauses.push({ clause: "Para 3.3.2", regulation: partIV, fact_used: `notice_hours=${noticeHours.toFixed(1)} (<24h), block=${block}m`, conclusion: `Passenger may be entitled to cash compensation up to INR ${compCap.toLocaleString("en-IN")}.` });
    entitlements.push({ label: `Cash compensation (up to INR ${compCap.toLocaleString("en-IN")})`, details: `Notice < 24h; capped at INR ${maxCap.toLocaleString("en-IN")} or basic fare + fuel surcharge.` });
  } else if (!flight.contact_details_provided) {
    clauses.push({ clause: "Para 3.3.3", regulation: partIV, fact_used: "contact_details_provided=false", conclusion: "Cash compensation is excluded when accurate contact details were not provided at booking." });
  }

  const verdict = missing.length > 0 ? "CONDITIONALLY_ELIGIBLE" : "ELIGIBLE";
  return {
    verdict,
    summary: verdict === "ELIGIBLE" ? "Passenger may be entitled to cancellation refund/alternate flight and applicable DGCA compensation." : "Passenger may be entitled to cancellation refund/compensation, subject to uploading missing evidence.",
    rules_effective: { part_iv: partIV, part_ii: partII },
    clauses,
    entitlements,
    missing_evidence: missing,
  };
}

function renderTimeline(flight, manifest) {
  const items = [];
  if (flight.scheduled_departure) {
    items.push({ ts: flight.scheduled_departure, title: `Scheduled Departure (${flight.airline} ${flight.flight_number})`, source: "Passenger Form", verified: false });
  }
  if (flight.cancellation_noticed_at) {
    items.push({ ts: flight.cancellation_noticed_at, title: `Cancellation Notice (${flight.stated_cause || "Unspecified"})`, source: "Passenger Form", verified: false });
  }
  if (flight.revised_departure) {
    items.push({ ts: flight.revised_departure, title: `Revised Departure (${flight.stated_cause || "Unspecified"})`, source: "Passenger Form", verified: false });
  }
  for (const e of manifest.entries || []) {
    items.push({
      ts: e.recorded_at,
      title: `Evidence Preserved in S3 (#${e.seq}): ${e.s3_key.split("/").pop()}`,
      source: `S3 Server Time · sha256:${e.file_sha256.slice(0, 12)}...`,
      verified: true,
    });
  }
  items.sort((a, b) => new Date(a.ts) - new Date(b.ts));

  const container = $("timelineContainer");
  if (!items.length) {
    container.textContent = "No timeline events yet.";
    return;
  }
  container.innerHTML = items
    .map(
      (it) => `
      <div class="timeline-item">
        <div><strong>${it.title}</strong> <span class="pill ${it.verified ? "pill-verified" : "pill-unverified"}">${it.verified ? "VERIFIED" : "CLIENT"}</span></div>
        <div class="mono muted-copy">${it.ts}</div>
      </div>`
    )
    .join("");
}

function updateKpis(flight, ev) {
  $("kpiRoute").textContent = `${flight.origin || "—"} → ${flight.destination || "—"}`;
  $("kpiAirline").textContent = `${flight.airline || "—"} · ${flight.flight_number || "—"}`;

  const sched = flight.scheduled_departure ? new Date(flight.scheduled_departure) : null;
  if (flight.disruption_type === "delay") {
    const rev = flight.revised_departure ? new Date(flight.revised_departure) : null;
    const mins = sched && rev ? Math.max(0, Math.floor((rev - sched) / 60000)) : 0;
    const hrs = Math.floor(mins / 60);
    const rem = mins % 60;
    $("kpiDisruption").textContent = `${hrs}h ${rem}m Delay`;
  } else if (flight.disruption_type === "cancellation") {
    const noticed = flight.cancellation_noticed_at ? new Date(flight.cancellation_noticed_at) : null;
    const hrs = sched && noticed ? Math.max(0, (sched - noticed) / 3600000) : 0;
    $("kpiDisruption").textContent = `Cancelled (${hrs.toFixed(1)}h notice)`;
  } else {
    $("kpiDisruption").textContent = flight.disruption_type;
  }

  $("kpiCause").textContent = flight.cause_category || "—";
  $("kpiVerdict").textContent = ev.verdict;
  const count = state.manifest.count ?? (state.manifest.entries || []).length;
  const head = state.manifest.head_hash || "0".repeat(64);
  $("kpiChain").textContent = `${count} ${count === 1 ? "Entry" : "Entries"}`;
  $("kpiHead").textContent = head === "0".repeat(64) ? "GENESIS (0000...)" : `HEAD ${head.slice(0, 12)}...`;
}

function renderEvaluation() {
  const flight = readFormFlight();
  const ev = evaluateCaseLocal(flight, state.uploadedTypes);
  state.lastEval = ev;

  const badge = $("verdictBadge");
  badge.className = `verdict-badge verdict-${ev.verdict}`;
  badge.textContent = ev.verdict;
  badge.classList.remove("hidden");

  $("verdictSummary").textContent = ev.summary;
  $("rulesMeta").textContent = `${ev.rules_effective.part_iv} | ${ev.rules_effective.part_ii}`;

  $("entitlementsList").innerHTML = ev.entitlements.length
    ? ev.entitlements.map((e) => `<li><strong>${e.label}:</strong> ${e.details}</li>`).join("")
    : "<li>No active monetary or facility entitlements triggered under current inputs.</li>";

  $("missingList").innerHTML = ev.missing_evidence.length
    ? ev.missing_evidence.map((m) => `<li><strong>${m.item}:</strong> ${m.reason}</li>`).join("")
    : "<li>All core evidence items accounted for.</li>";

  const tbody = $("clausesTable").querySelector("tbody");
  tbody.innerHTML = ev.clauses
    .map(
      (c) => `<tr>
        <td class="mono">${c.clause}</td>
        <td>
          <div>${c.conclusion}</div>
          <div class="mono clause-fact">${c.fact_used}</div>
        </td>
      </tr>`
    )
    .join("");
  $("clausesTableWrap").classList.toggle("hidden", ev.clauses.length === 0);

  updateKpis(flight, ev);
  renderTimeline(flight, state.manifest);
}

function renderManifestTable(data) {
  $("chainSummary").textContent = `Entries: ${data.count} | Chain Valid: ${data.chain_valid} | Head Hash: ${data.head_hash}`;
  const wrap = $("manifestTableWrap");
  const tbody = $("manifestTable").querySelector("tbody");
  if (data.entries && data.entries.length > 0) {
    wrap.classList.remove("hidden");
    tbody.innerHTML = data.entries
      .map(
        (e) => `<tr>
          <td class="mono">${e.seq}</td>
          <td class="mono">${e.s3_key}<br/><span class="muted-copy">ver: ${e.version_id || "—"}</span></td>
          <td class="mono">${e.file_sha256}</td>
          <td class="mono">${e.entry_hash}</td>
          <td class="mono">${e.recorded_at}</td>
        </tr>`
      )
      .join("");
  } else {
    wrap.classList.add("hidden");
    tbody.innerHTML = "";
  }
}

async function refreshManifest() {
  if (!state.caseId || !state.token) return false;
  try {
    const res = await fetch(`${apiBase()}/cases/${state.caseId}/manifest`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
    if (!res.ok) return false;
    const data = await res.json();
    state.manifest = data;
    renderManifestTable(data);
    renderTimeline(readFormFlight(), state.manifest);
    return true;
  } catch {
    return false;
  }
}

// Step tabs
function activateTab(tabId) {
  document.querySelectorAll(".step-tab").forEach((t) => t.setAttribute("aria-selected", "false"));
  document.querySelectorAll("[role='tabpanel']").forEach((p) => (p.hidden = true));
  const target = $(tabId);
  target.setAttribute("aria-selected", "true");
  $(target.getAttribute("aria-controls")).hidden = false;
}

document.querySelectorAll(".step-tab").forEach((tab) => {
  tab.addEventListener("click", () => activateTab(tab.id));
});

document.querySelectorAll("[data-next-tab]").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.nextTab));
});

// Scenario buttons
document.querySelectorAll("[data-scenario]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-scenario]").forEach((b) => b.setAttribute("aria-pressed", "false"));
    btn.setAttribute("aria-pressed", "true");
    fillFormFlight(SCENARIOS[btn.dataset.scenario]);
    renderEvaluation();
  });
});

// Live evaluation on form changes
$("caseForm").addEventListener("input", renderEvaluation);
$("caseForm").addEventListener("change", renderEvaluation);

// Create case in AWS
$("caseForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submitBtn = e.currentTarget.querySelector("button[type='submit']");
  const flight = readFormFlight();

  submitBtn.disabled = true;
  submitBtn.textContent = "Saving...";
  try {
    const res = await fetch(`${apiBase()}/cases`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ flight }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showCaseNotice("error", `<strong>Failed to create case:</strong> <span class="mono">${data.error || res.status}</span>`);
      return;
    }
    state.caseId = data.case_id;
    state.token = data.token;
    state.manifest = { ...EMPTY_MANIFEST };
    state.uploadedTypes.clear();
    renderManifestTable(state.manifest);

    const capUrl = `${window.location.origin}${window.location.pathname}?case=${encodeURIComponent(data.case_id)}&token=${encodeURIComponent(data.token)}`;
    window.history.replaceState({}, "", `?case=${encodeURIComponent(data.case_id)}&token=${encodeURIComponent(data.token)}`);
    $("caseBadge").innerHTML = `<span class="dot-live" aria-hidden="true"></span><span>Case: ${data.case_id}</span>`;
    showCaseNotice(
      "ok",
      `<strong>Capability URL:</strong><div class="mono mt-1">${capUrl}</div>`
    );
    renderEvaluation();
  } catch (err) {
    showCaseNotice("error", `<strong>Network error saving case:</strong> <span class="mono">${err.message}</span>`);
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Save Case to AWS";
  }
});

$("evalOnlyBtn").addEventListener("click", renderEvaluation);

$("refreshManifestBtn").addEventListener("click", async () => {
  const btn = $("refreshManifestBtn");
  if (!state.caseId || !state.token) {
    setUploadStatus("Save a case in Step 1 first to inspect the manifest.", true);
    return;
  }
  btn.disabled = true;
  setUploadStatus("Refreshing manifest from AWS...");
  const ok = await refreshManifest();
  renderEvaluation();
  setUploadStatus(ok ? "Manifest synced." : "Could not refresh manifest right now.", !ok);
  btn.disabled = false;
});

// Presigned S3 upload with hash-chain polling
$("uploadBtn").addEventListener("click", async () => {
  if (!state.caseId || !state.token) {
    setUploadStatus("Save a case to AWS in Step 1 before uploading evidence.", true);
    return;
  }
  const file = $("evidenceFile").files[0];
  if (!file) {
    setUploadStatus("Choose a file (PNG, JPG, WEBP, PDF, or TXT) to upload.", true);
    return;
  }

  const uploadBtn = $("uploadBtn");
  const evType = $("evidenceType").value;
  const prevCount = state.manifest.count ?? (state.manifest.entries || []).length;

  uploadBtn.disabled = true;
  setUploadStatus("Requesting presigned S3 POST...");

  try {
    const preRes = await fetch(`${apiBase()}/cases/${state.caseId}/presign`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${state.token}`,
      },
      body: JSON.stringify({
        filename: file.name,
        content_type: file.type || "application/octet-stream",
      }),
    });
    const pre = await preRes.json().catch(() => ({}));
    if (!preRes.ok) {
      setUploadStatus(`Presign error: ${pre.error || preRes.status}`, true);
      return;
    }

    const fd = new FormData();
    Object.entries(pre.fields).forEach(([k, v]) => fd.append(k, v));
    fd.append("file", file);

    setUploadStatus("Uploading directly to S3 Object-Locked bucket...");
    const s3Res = await fetch(pre.url, { method: "POST", body: fd });
    if (!s3Res.ok) {
      setUploadStatus(`S3 upload failed (${s3Res.status}).`, true);
      return;
    }

    state.uploadedTypes.add(evType);
    renderEvaluation();

    let chained = false;
    for (let attempt = 1; attempt <= 5; attempt++) {
      setUploadStatus(`Uploaded ${file.name}. Syncing Lambda hash chain (${attempt}/5)...`);
      await sleep(900);
      await refreshManifest();
      const nextCount = state.manifest.count ?? (state.manifest.entries || []).length;
      if (nextCount > prevCount) {
        chained = true;
        break;
      }
    }

    renderEvaluation();
    setUploadStatus(
      chained
        ? `Preserved & hash-chained: ${pre.key}`
        : `Uploaded to ${pre.key}. Click Refresh in a moment if the new hash entry is still indexing.`
    );
  } catch (err) {
    setUploadStatus(`Upload error: ${err.message}`, true);
  } finally {
    uploadBtn.disabled = false;
  }
});

// Grievance Packet Generator
$("generatePacketBtn").addEventListener("click", () => {
  if (!state.lastEval) renderEvaluation();
  const f = readFormFlight();
  const ev = state.lastEval;
  const entries = state.manifest.entries || [];

  const lines = [
    "================================================================",
    "FOGRIGHTS GRIEVANCE & EVIDENCE PACKET (NOT LEGAL ADVICE)",
    "================================================================",
    `Case ID: ${state.caseId || "LOCAL-DRAFT"}`,
    `Flight: ${f.airline} ${f.flight_number} (${f.origin} -> ${f.destination})`,
    `Disruption: ${f.disruption_type.toUpperCase()} | Stated Cause: ${f.stated_cause}`,
    `Scheduled: ${f.scheduled_departure} | Revised: ${f.revised_departure || "N/A"} | Notice: ${f.cancellation_noticed_at || "N/A"}`,
    "",
    `VERDICT: ${ev.verdict}`,
    `Summary: ${ev.summary}`,
    "",
    "--- CITED DGCA CLAUSES ---",
    ...ev.clauses.map((c) => `* [${c.clause}] (${c.regulation})\n  Fact: ${c.fact_used}\n  Conclusion: ${c.conclusion}`),
    "",
    "--- POTENTIAL ENTITLEMENTS ---",
    ...(ev.entitlements.length ? ev.entitlements.map((e) => `* ${e.label}: ${e.details}`) : ["* None triggered under current inputs."]),
    "",
    "--- MISSING EVIDENCE CHECKLIST ---",
    ...(ev.missing_evidence.length ? ev.missing_evidence.map((m) => `[ ] ${m.item} — ${m.reason}`) : ["[x] Core evidence items present."]),
    "",
    "--- TAMPER-EVIDENT S3 / DYNAMODB HASH CHAIN ---",
    `Chain Valid: ${state.manifest.chain_valid} | Head Hash: ${state.manifest.head_hash}`,
    ...(entries.length
      ? entries.map((e) => `#${e.seq} | ${e.s3_key} (ver: ${e.version_id})\n   SHA-256: ${e.file_sha256}\n   Recorded (UTC): ${e.recorded_at}`)
      : ["(No files uploaded to S3 vault yet)"]),
    "",
    "--- DRAFT COMPLAINT (NODAL OFFICER / APPELLATE AUTHORITY / AIRSEWA) ---",
    `To: The Nodal Officer & Appellate Authority, ${f.airline}`,
    "Copy: MoCA AirSewa Portal (airsewa.gov.in)",
    `Subject: Request for DGCA CAR Section 3, Series M Entitlements — ${f.airline} ${f.flight_number}`,
    "",
    `Dear Sir/Madam,`,
    `I held a confirmed booking on ${f.airline} ${f.flight_number} (${f.origin} to ${f.destination}) scheduled for ${f.scheduled_departure}.`,
    `The flight suffered a ${f.disruption_type} (stated cause: ${f.stated_cause}).`,
    `Under ${ev.rules_effective.part_iv} and ${ev.rules_effective.part_ii}, I respectfully request the applicable facilities, refund/rebooking, and/or compensation outlined above.`,
    `Tamper-evident SHA-256 hashes of my supporting records are preserved in the FogRights evidence chain (Head Hash: ${state.manifest.head_hash}).`,
    "",
    "Escalation Note: Unresolved grievances may be escalated to AirSewa or the District Consumer Disputes Redressal Commission (pecuniary jurisdiction up to INR 50 lakh under the Consumer Protection Rules, 2021).",
  ];

  $("packetOutput").value = lines.join("\n");
});

$("copyPacketBtn").addEventListener("click", async () => {
  const btn = $("copyPacketBtn");
  if (!$("packetOutput").value) return;
  try {
    await navigator.clipboard.writeText($("packetOutput").value);
    const prev = btn.textContent;
    btn.textContent = "Copied!";
    setTimeout(() => {
      btn.textContent = prev;
    }, 1500);
  } catch {
    $("packetOutput").select();
  }
});

$("downloadPacketBtn").addEventListener("click", () => {
  const text = $("packetOutput").value;
  if (!text) return;
  const blob = new Blob([text], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `fogrights-packet-${state.caseId || "draft"}.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

// Load capability URL params if present, otherwise preload Demo 1
(async function init() {
  const params = new URLSearchParams(window.location.search);
  const c = params.get("case");
  const t = params.get("token");
  if (c && t) {
    state.caseId = c;
    state.token = t;
    $("caseBadge").innerHTML = `<span class="dot-live" aria-hidden="true"></span><span>Case: ${c}</span>`;
    try {
      const res = await fetch(`${apiBase()}/cases/${c}`, { headers: { Authorization: `Bearer ${t}` } });
      if (res.ok) {
        const data = await res.json();
        fillFormFlight(data.flight || SCENARIOS.fog_delay);
        await refreshManifest();
        renderEvaluation();
        return;
      }
    } catch {
      // Fall back to local scenario if remote fetch fails on startup
    }
  }
  fillFormFlight(SCENARIOS.fog_delay);
  renderEvaluation();
})();