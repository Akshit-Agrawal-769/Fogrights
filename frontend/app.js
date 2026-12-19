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
    alternate_offered: null,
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
    alternate_offered: null,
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
    alternate_offered: null,
    alternate_refused: false,
  },
  vague_notice: {
    airline: "SpiceJet",
    flight_number: "SG-8169",
    carrier_type: "indian",
    origin: "DEL",
    destination: "BOM",
    disruption_type: "delay",
    scheduled_departure: "2026-12-19T18:30",
    revised_departure: "2026-12-19T22:15",
    cancellation_noticed_at: "",
    block_time_minutes: 130,
    cause_category: "unspecified",
    stated_cause: "Operational reasons",
    basic_fare_inr: 4000,
    fuel_surcharge_inr: 700,
    payment_mode: "credit_card",
    checked_in_on_time: true,
    contact_details_provided: true,
    alternate_offered: null,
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
    alternate_offered: null,
    alternate_refused: false,
  },
};

const API_STORAGE_KEY = "fogrights_api_base";
const UPLOADED_TYPES_PREFIX = "fogrights_evtypes_";
const GENESIS_HASH = "0".repeat(64);
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const ALLOWED_MIME_BY_EXT = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  pdf: "application/pdf",
  txt: "text/plain",
};
const ALLOWED_MIMES = new Set(Object.values(ALLOWED_MIME_BY_EXT));
const EMPTY_MANIFEST = { count: 0, entries: [], head_hash: GENESIS_HASH, chain_valid: true };

const state = {
  caseId: null,
  token: null,
  manifest: { ...EMPTY_MANIFEST },
  uploadedTypes: new Set(),
  lastEval: null,
};

const $ = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const numOrNull = (id) => {
  const raw = $(id).value.trim();
  if (raw === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
};
const triFromSelect = (id) => ({ yes: true, no: false }[$(id).value] ?? null);
const triToSelect = (val) => (val === true ? "yes" : val === false ? "no" : "");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const shortHash = (h, left = 10, right = 8) => {
  const s = String(h || "");
  return s.length > left + right + 3 ? `${s.slice(0, left)}…${s.slice(-right)}` : s;
};
const formatBytes = (n) => {
  const bytes = Number(n);
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

function apiBase() {
  return $("apiBase").value.trim().replace(/\/+$/, "");
}

// Parse naive datetime strings as IST (+05:30) to match src/engine/rules.py
function parseIstDate(ts) {
  if (!ts) return null;
  const s = String(ts).trim();
  const hasZone = /[zZ]|[+-]\d{2}:?\d{2}$/.test(s);
  const normalized = hasZone ? s : `${s.length === 16 ? s + ":00" : s}+05:30`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

const IST_FORMATTER = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function formatIst(ts) {
  const d = parseIstDate(ts);
  return d ? `${IST_FORMATTER.format(d)} IST` : String(ts || "—");
}

function resolveMimeType(file) {
  const reported = (file.type || "").trim().toLowerCase();
  if (ALLOWED_MIMES.has(reported)) return reported;
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  return ALLOWED_MIME_BY_EXT[ext] || "";
}

function loadStoredTypes(caseId) {
  if (!caseId) return new Set();
  try {
    const raw = localStorage.getItem(`${UPLOADED_TYPES_PREFIX}${caseId}`);
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr : []);
  } catch {
    return new Set();
  }
}

function persistTypes() {
  if (!state.caseId) return;
  try {
    localStorage.setItem(`${UPLOADED_TYPES_PREFIX}${state.caseId}`, JSON.stringify([...state.uploadedTypes]));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

async function copyText(text, btn, doneLabel = "Copied") {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    if (btn) {
      const prev = btn.textContent;
      btn.textContent = doneLabel;
      setTimeout(() => {
        btn.textContent = prev;
      }, 1400);
    }
  } catch {
    // Clipboard API unavailable
  }
}

function setCaseBadge(caseId) {
  const badge = $("caseBadge");
  if (caseId) {
    badge.classList.add("is-saved");
    badge.innerHTML = `<span class="dot-live" aria-hidden="true"></span><span>Case: ${esc(caseId)}</span>`;
  } else {
    badge.classList.remove("is-saved");
    badge.innerHTML = `<span class="dot-live" aria-hidden="true"></span><span>Local Draft</span>`;
  }
  $("newDraftBtn").classList.toggle("hidden", !caseId);
}

function setUploadStatus(msg, isError = false) {
  const el = $("uploadStatus");
  el.textContent = msg;
  el.classList.toggle("status-error", isError);
}

function showCaseNotice(type, html) {
  const box = $("capabilityBox");
  box.className = `notice-box ${type === "error" ? "notice-error" : type === "warn" ? "notice-warn" : ""}`;
  box.innerHTML = html;
  box.classList.remove("hidden");
}

function updatePacketMeta(flight = readFormFlight(), ev = state.lastEval) {
  $("metaRecipient").textContent = `Nodal Officer · ${flight.airline || "Airline"}`;
  $("metaCaseId").textContent = state.caseId || "LOCAL-DRAFT";
  $("metaVerdict").textContent = ev ? ev.verdict : "—";
  const head = state.manifest.head_hash || GENESIS_HASH;
  $("metaHead").textContent = head === GENESIS_HASH ? "GENESIS" : shortHash(head, 8, 6);
}

function readFormFlight() {
  return {
    airline: $("airline").value.trim(),
    flight_number: $("flightNumber").value.trim(),
    carrier_type: $("carrierType").value,
    origin: $("origin").value.trim().toUpperCase(),
    destination: $("destination").value.trim().toUpperCase(),
    disruption_type: $("disruptionType").value,
    scheduled_departure: $("scheduledDeparture").value || null,
    revised_departure: $("revisedDeparture").value || null,
    cancellation_noticed_at: $("cancellationNoticedAt").value || null,
    block_time_minutes: numOrNull("blockTimeMinutes"),
    cause_category: $("causeCategory").value || null,
    stated_cause: $("statedCause").value.trim(),
    basic_fare_inr: numOrNull("basicFare"),
    fuel_surcharge_inr: numOrNull("fuelSurcharge"),
    payment_mode: $("paymentMode").value || null,
    booked_via_agent: $("paymentMode").value === "agent",
    checked_in_on_time: triFromSelect("checkedInOnTime"),
    contact_details_provided: triFromSelect("contactDetailsProvided"),
    alternate_refused: $("alternateRefused").checked,
    alternate_offered: triFromSelect("alternateOffered"),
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
  $("blockTimeMinutes").value = f.block_time_minutes ?? "";
  $("causeCategory").value = f.cause_category || "";
  $("statedCause").value = f.stated_cause || "";
  $("basicFare").value = f.basic_fare_inr ?? "";
  $("fuelSurcharge").value = f.fuel_surcharge_inr ?? "";
  $("paymentMode").value = f.payment_mode || "";
  $("checkedInOnTime").value = triToSelect(f.checked_in_on_time);
  $("contactDetailsProvided").value = triToSelect(f.contact_details_provided);
  $("alternateRefused").checked = Boolean(f.alternate_refused);
  $("alternateOffered").value = triToSelect(f.alternate_offered);
}

function resetToDraft({ keepForm = false } = {}) {
  state.caseId = null;
  state.token = null;
  state.manifest = { ...EMPTY_MANIFEST };
  state.uploadedTypes.clear();
  window.history.replaceState({}, "", window.location.pathname);
  setCaseBadge(null);
  $("capabilityBox").classList.add("hidden");
  renderManifestChain(state.manifest);
  setUploadStatus("");
  if (!keepForm) fillFormFlight(SCENARIOS.fog_delay);
  updatePacketMeta();
}

function renderTimeline(flight, manifest) {
  const items = [];
  if (flight.scheduled_departure) {
    items.push({
      ts: flight.scheduled_departure,
      title: `Scheduled Departure (${flight.airline || "—"} ${flight.flight_number || "—"})`,
      detail: `${flight.origin || "—"} → ${flight.destination || "—"}`,
      verified: false,
    });
  }
  if (flight.cancellation_noticed_at) {
    items.push({
      ts: flight.cancellation_noticed_at,
      title: "Cancellation Notice",
      detail: flight.stated_cause || "Unspecified cause",
      verified: false,
    });
  }
  if (flight.revised_departure) {
    items.push({
      ts: flight.revised_departure,
      title: "Revised Departure",
      detail: flight.stated_cause || "Unspecified cause",
      verified: false,
    });
  }
  for (const e of manifest.entries || []) {
    const filename = String(e.s3_key || "").split("/").pop();
    items.push({
      ts: e.recorded_at,
      title: `Evidence #${e.seq}: ${filename}`,
      detail: `sha256 ${shortHash(e.file_sha256, 8, 6)}`,
      verified: true,
    });
  }

  items.sort((a, b) => {
    const da = parseIstDate(a.ts);
    const db = parseIstDate(b.ts);
    return (da ? da.getTime() : 0) - (db ? db.getTime() : 0);
  });

  const container = $("timelineContainer");
  if (!items.length) {
    container.innerHTML = `<div class="muted-copy">No timeline events yet.</div>`;
    return;
  }
  container.innerHTML = items
    .map(
      (it) => `
      <div class="timeline-item ${it.verified ? "is-verified" : ""}">
        <div class="timeline-head">
          <strong>${esc(it.title)}</strong>
          <span class="source-tag">${it.verified ? "VERIFIED" : "CLIENT"}</span>
        </div>
        <div class="muted-copy">${esc(it.detail)}</div>
        <div class="mono muted-copy">${esc(formatIst(it.ts))}</div>
      </div>`
    )
    .join("");
}

function updateKpis(flight, ev) {
  $("kpiRoute").textContent = `${flight.origin || "—"} → ${flight.destination || "—"}`;
  $("kpiAirline").textContent = `${flight.airline || "—"} · ${flight.flight_number || "—"}`;

  const sched = parseIstDate(flight.scheduled_departure);
  if (flight.disruption_type === "delay") {
    const rev = parseIstDate(flight.revised_departure);
    if (sched && rev) {
      const mins = Math.max(0, Math.floor((rev - sched) / 60000));
      $("kpiDisruption").textContent = `${Math.floor(mins / 60)}h ${mins % 60}m Delay`;
    } else {
      $("kpiDisruption").textContent = "Delay (time pending)";
    }
  } else if (flight.disruption_type === "cancellation") {
    const noticed = parseIstDate(flight.cancellation_noticed_at);
    $("kpiDisruption").textContent =
      sched && noticed ? `Cancelled (${Math.max(0, (sched - noticed) / 3600000).toFixed(1)}h)` : "Cancelled";
  } else {
    $("kpiDisruption").textContent = String(flight.disruption_type || "—").replace(/_/g, " ");
  }

  $("kpiCause").textContent = flight.cause_category || "unspecified";
  $("kpiVerdict").textContent = ev ? ev.verdict : "UNAVAILABLE";
  $("kpiVerdictSub").textContent = ev ? "DGCA rules engine" : "Check API endpoint";
  $("kpiStub").setAttribute("data-verdict", ev ? ev.verdict : "INSUFFICIENT_INFO");
  $("verdictCard").setAttribute("data-verdict", ev ? ev.verdict : "INSUFFICIENT_INFO");

  const count = state.manifest.count ?? (state.manifest.entries || []).length;
  const head = state.manifest.head_hash || GENESIS_HASH;
  $("kpiChain").textContent = `${count} ${count === 1 ? "Entry" : "Entries"}`;
  $("kpiHead").textContent = head === GENESIS_HASH ? "GENESIS" : `HEAD ${shortHash(head, 6, 4)}`;
  updatePacketMeta(flight, ev);
}

let evalSeq = 0;
let evalTimer = null;

function scheduleEvaluation() {
  clearTimeout(evalTimer);
  evalTimer = setTimeout(() => renderEvaluation(), 420);
}

async function fetchEvaluation(flight) {
  const res = await fetch(`${apiBase()}/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ flight, evidence_types: [...state.uploadedTypes] }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function renderEvaluation() {
  const mySeq = ++evalSeq;
  const flight = readFormFlight();
  let ev;
  try {
    ev = await fetchEvaluation(flight);
  } catch (err) {
    if (mySeq !== evalSeq) return null;
    state.lastEval = null;
    $("verdictBadge").classList.add("hidden");
    $("rulesMeta").classList.add("hidden");
    $("verdictSummary").textContent = `Could not reach the rules engine (${err.message}). No verdict is shown without it; check AWS Endpoint Config in the footer.`;
    $("entitlementsList").innerHTML = "<li>Unavailable while rules engine is unreachable.</li>";
    $("missingList").innerHTML = "<li>Unavailable while rules engine is unreachable.</li>";
    $("clausesTableWrap").classList.add("hidden");
    updateKpis(flight, null);
    renderTimeline(flight, state.manifest);
    return null;
  }
  if (mySeq !== evalSeq) return null;
  state.lastEval = ev;

  const badge = $("verdictBadge");
  badge.className = `verdict-badge verdict-${ev.verdict}`;
  badge.textContent = ev.verdict;
  badge.classList.remove("hidden");

  $("verdictSummary").textContent = ev.summary;
  const metaEl = $("rulesMeta");
  if (ev.rules_effective) {
    metaEl.textContent = `${ev.rules_effective.part_iv} · ${ev.rules_effective.part_ii}`;
    metaEl.classList.remove("hidden");
  } else {
    metaEl.classList.add("hidden");
  }

  const noEntitlementText =
    ev.verdict === "INSUFFICIENT_INFO"
      ? "Cannot be evaluated until the missing inputs below are supplied."
      : "No active monetary or facility entitlements triggered under current inputs.";
  $("entitlementsList").innerHTML = (ev.entitlements || []).length
    ? ev.entitlements
        .map(
          (e) => `<li>
            <strong>${esc(e.label)}:</strong> ${esc(e.details)}
            ${e.caution ? `<span class="entitlement-caution">Note: ${esc(e.caution)}</span>` : ""}
          </li>`
        )
        .join("")
    : `<li>${esc(noEntitlementText)}</li>`;

  const missingAll = [
    ...(ev.missing_inputs || []).map((m) => ({ item: `Input needed: ${m.label}`, reason: m.reason })),
    ...(ev.missing_evidence || []),
  ];
  $("missingList").innerHTML = missingAll.length
    ? missingAll.map((m) => `<li><strong>${esc(m.item)}:</strong> ${esc(m.reason)}</li>`).join("")
    : "<li>All core evidence items accounted for.</li>";

  const clauses = ev.clauses || [];
  $("clausesTable").querySelector("tbody").innerHTML = clauses
    .map(
      (c) => `<tr>
        <td class="mono">${esc(c.clause)}</td>
        <td>
          <div>${esc(c.conclusion)}</div>
          <div class="mono clause-fact">${esc(c.fact_used)}</div>
        </td>
      </tr>`
    )
    .join("");
  $("clausesTableWrap").classList.toggle("hidden", clauses.length === 0);

  updateKpis(flight, ev);
  renderTimeline(flight, state.manifest);
  return ev;
}

function renderManifestChain(data) {
  const entries = data.entries || [];
  const count = data.count ?? entries.length;
  const head = data.head_hash || GENESIS_HASH;
  const valid = data.chain_valid !== false;

  const pill = $("chainIntegrityPill");
  if (!entries.length) {
    pill.className = "integrity-pill integrity-empty";
    pill.textContent = "EMPTY";
  } else if (valid) {
    pill.className = "integrity-pill integrity-ok";
    pill.textContent = "CHAIN INTACT";
  } else {
    pill.className = "integrity-pill integrity-broken";
    pill.textContent = "CHAIN BROKEN";
  }

  $("chainCountText").textContent = `${count} ${count === 1 ? "entry" : "entries"} chained`;
  $("chainHeadShort").textContent = head === GENESIS_HASH ? "GENESIS (000000…000000)" : shortHash(head, 10, 8);
  $("chainHeadShort").title = head;
  const copyHeadBtn = $("copyHeadHashBtn");
  copyHeadBtn.hidden = head === GENESIS_HASH;
  copyHeadBtn.dataset.copy = head;

  const container = $("manifestChain");
  if (!entries.length) {
    container.innerHTML = `<div class="chain-empty">${
      state.caseId
        ? "No files uploaded for this case yet. Drop an evidence file above to create Entry #1."
        : "Save a case in Step 1, then upload evidence to anchor records into the SHA-256 hash chain."
    }</div>`;
    updatePacketMeta();
    return;
  }

  const genesisRow = `
    <div class="chain-genesis">
      <div class="chain-node">0</div>
      <div>GENESIS ANCHOR · <span class="mono">0000000000…00000000</span></div>
    </div>`;

  const entryRows = entries
    .map((e, idx) => {
      const linkOk = e.link_valid !== false;
      const filename = String(e.s3_key || "").split("/").pop();
      const prevSeq = idx === 0 ? "GENESIS" : `#${entries[idx - 1].seq}`;
      const verifyHref = `verify.html?sha256=${encodeURIComponent(e.file_sha256 || "")}`;
      return `
        <div class="chain-entry ${linkOk ? "" : "is-broken"}">
          <div class="chain-node">${esc(e.seq)}</div>
          <article class="chain-card">
            <div class="chain-card-top">
              <div class="chain-filename">${esc(filename)}</div>
              <div class="chain-actions">
                <a class="btn btn-xs" href="${verifyHref}">Verify ↗</a>
                <span class="integrity-pill ${linkOk ? "integrity-ok" : "integrity-broken"}">${linkOk ? "LOCKED" : "BROKEN"}</span>
              </div>
            </div>
            <div class="chain-meta">
              <span title="${esc(e.s3_key)}">key: ${esc(e.s3_key)}</span>
              <span>ver: ${esc(e.version_id || "—")}</span>
              <span>size: ${esc(formatBytes(e.size_bytes))}</span>
              <span title="UTC: ${esc(e.recorded_at)}">${esc(formatIst(e.recorded_at))}</span>
            </div>
            <div class="chain-hashes">
              <div class="hash-row">
                <span class="hash-key">Prev (${esc(prevSeq)})</span>
                <code class="hash-val" title="${esc(e.prev_hash)}">${esc(shortHash(e.prev_hash, 10, 8))}</code>
              </div>
              <div class="hash-row">
                <span class="hash-key">File SHA</span>
                <code class="hash-val" title="${esc(e.file_sha256)}">${esc(shortHash(e.file_sha256, 12, 8))}</code>
                <button type="button" class="btn btn-xs" data-copy="${esc(e.file_sha256)}">Copy</button>
              </div>
              <div class="hash-row">
                <span class="hash-key">Entry Hash</span>
                <code class="hash-val" title="${esc(e.entry_hash)}">${esc(shortHash(e.entry_hash, 12, 8))}</code>
                <button type="button" class="btn btn-xs" data-copy="${esc(e.entry_hash)}">Copy</button>
              </div>
            </div>
          </article>
        </div>`;
    })
    .join("");

  container.innerHTML = `<div class="chain-list">${genesisRow}${entryRows}</div>`;
  updatePacketMeta();
}

async function refreshManifest() {
  if (!state.caseId || !state.token) return false;
  try {
    const res = await fetch(`${apiBase()}/cases/${encodeURIComponent(state.caseId)}/manifest`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
    if (!res.ok) return false;
    const data = await res.json();
    state.manifest = data;
    renderManifestChain(data);
    renderTimeline(readFormFlight(), state.manifest);
    return true;
  } catch {
    return false;
  }
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-copy]");
  if (!btn || !btn.dataset.copy) return;
  copyText(btn.dataset.copy, btn);
});

const tabList = [...document.querySelectorAll(".step-tab")];

function activateTab(tabId, focus = false) {
  tabList.forEach((t) => {
    const active = t.id === tabId;
    t.setAttribute("aria-selected", String(active));
    t.setAttribute("tabindex", active ? "0" : "-1");
    $(t.getAttribute("aria-controls")).hidden = !active;
  });
  if (focus) $(tabId).focus();
}

tabList.forEach((tab, idx) => {
  tab.addEventListener("click", () => activateTab(tab.id));
  tab.addEventListener("keydown", (e) => {
    let nextIdx = null;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabList.length;
    if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabList.length) % tabList.length;
    if (e.key === "Home") nextIdx = 0;
    if (e.key === "End") nextIdx = tabList.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      activateTab(tabList[nextIdx].id, true);
    }
  });
});

document.querySelectorAll("[data-next-tab]").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.nextTab, true));
});

document.querySelectorAll("[data-scenario]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-scenario]").forEach((b) => b.setAttribute("aria-pressed", "false"));
    btn.setAttribute("aria-pressed", "true");
    if (state.caseId) {
      resetToDraft({ keepForm: true });
      showCaseNotice("ok", `Switched to local scenario draft. Click <strong>Save Case to AWS</strong> to create a separate case.`);
    }
    fillFormFlight(SCENARIOS[btn.dataset.scenario]);
    renderEvaluation();
  });
});

$("newDraftBtn").addEventListener("click", () => {
  resetToDraft();
  renderEvaluation();
});

$("caseForm").addEventListener("input", scheduleEvaluation);
$("caseForm").addEventListener("change", scheduleEvaluation);

$("apiBase").addEventListener("change", () => {
  try {
    localStorage.setItem(API_STORAGE_KEY, apiBase());
  } catch {
    // ignore
  }
});

$("caseForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submitBtn = e.currentTarget.querySelector("button[type='submit']");
  const flight = readFormFlight();

  submitBtn.disabled = true;
  submitBtn.textContent = "Saving…";
  try {
    const res = await fetch(`${apiBase()}/cases`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ flight }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showCaseNotice("error", `<strong>Failed to create case:</strong> <span class="mono">${esc(data.error || res.status)}</span>`);
      return;
    }
    state.caseId = data.case_id;
    state.token = data.token;
    state.manifest = { ...EMPTY_MANIFEST };
    state.uploadedTypes.clear();
    persistTypes();
    renderManifestChain(state.manifest);

    const qs = `?case=${encodeURIComponent(data.case_id)}&token=${encodeURIComponent(data.token)}`;
    const capUrl = `${window.location.origin}${window.location.pathname}${qs}`;
    window.history.replaceState({}, "", qs);
    setCaseBadge(data.case_id);
    showCaseNotice(
      "ok",
      `<div class="notice-header">
        <strong>Capability URL saved</strong>
        <button type="button" class="btn btn-xs" data-copy="${esc(capUrl)}">Copy URL</button>
      </div>
      <div class="mono mt-1">${esc(capUrl)}</div>
      <div class="muted-copy mt-1">Treat this link like a key — anyone with it can view this case and upload evidence.</div>`
    );
    renderEvaluation();
  } catch (err) {
    showCaseNotice("error", `<strong>Network error saving case:</strong> <span class="mono">${esc(err.message)}</span>`);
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
  setUploadStatus("Refreshing manifest from AWS…");
  const ok = await refreshManifest();
  renderEvaluation();
  setUploadStatus(ok ? "Manifest synced with DynamoDB." : "Could not refresh manifest right now.", !ok);
  btn.disabled = false;
});

const dropzone = $("evidenceDropzone");
["dragenter", "dragover"].forEach((evt) => {
  dropzone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropzone.classList.add("is-dragover");
  });
});
["dragleave", "dragend", "drop"].forEach((evt) => {
  dropzone.addEventListener(evt, () => dropzone.classList.remove("is-dragover"));
});
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  const dropped = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
  if (!dropped) return;
  const dt = new DataTransfer();
  dt.items.add(dropped);
  $("evidenceFile").files = dt.files;
  setUploadStatus(`Selected: ${dropped.name} (${formatBytes(dropped.size)})`);
});

$("evidenceFile").addEventListener("change", () => {
  const f = $("evidenceFile").files[0];
  if (f) setUploadStatus(`Selected: ${f.name} (${formatBytes(f.size)})`);
});

$("uploadBtn").addEventListener("click", async () => {
  if (!state.caseId || !state.token) {
    setUploadStatus("Save a case to AWS in Step 1 before uploading evidence.", true);
    return;
  }
  const file = $("evidenceFile").files[0];
  if (!file) {
    setUploadStatus("Choose or drop a file (PNG, JPG, WEBP, PDF, or TXT) to upload.", true);
    return;
  }
  if (file.size === 0) {
    setUploadStatus("File is empty (0 bytes) and cannot be uploaded.", true);
    return;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    setUploadStatus(`File is too large (${formatBytes(file.size)}). Max allowed is 5 MB.`, true);
    return;
  }
  const contentType = resolveMimeType(file);
  if (!contentType) {
    setUploadStatus("Unsupported file type. Allowed: PNG, JPG, WEBP, PDF, or TXT.", true);
    return;
  }

  const uploadBtn = $("uploadBtn");
  const evType = $("evidenceType").value;
  const prevCount = state.manifest.count ?? (state.manifest.entries || []).length;

  uploadBtn.disabled = true;
  setUploadStatus("Requesting presigned S3 POST…");

  try {
    const preRes = await fetch(`${apiBase()}/cases/${encodeURIComponent(state.caseId)}/presign`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${state.token}`,
      },
      body: JSON.stringify({
        filename: file.name,
        content_type: contentType,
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

    setUploadStatus("Uploading directly to S3 Object-Locked bucket…");
    const s3Res = await fetch(pre.url, { method: "POST", body: fd });
    if (!s3Res.ok) {
      setUploadStatus(`S3 upload failed (${s3Res.status}).`, true);
      return;
    }

    state.uploadedTypes.add(evType);
    persistTypes();
    renderEvaluation();

    let chained = false;
    for (let attempt = 1; attempt <= 6; attempt++) {
      setUploadStatus(`Uploaded ${file.name}. Syncing Lambda hash chain (${attempt}/6)…`);
      await sleep(900);
      await refreshManifest();
      const nextCount = state.manifest.count ?? (state.manifest.entries || []).length;
      if (nextCount > prevCount) {
        chained = true;
        break;
      }
    }

    $("evidenceFile").value = "";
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

$("generatePacketBtn").addEventListener("click", async () => {
  const ev = state.lastEval || (await renderEvaluation());
  if (!ev) {
    $("packetOutput").value = "The rules engine could not be reached, so no packet was generated. Check AWS Endpoint Config and try again.";
    return;
  }
  const f = readFormFlight();
  const entries = state.manifest.entries || [];
  const missingLines = [
    ...(ev.missing_inputs || []).map((m) => `[ ] INPUT NEEDED: ${m.label} — ${m.reason}`),
    ...(ev.missing_evidence || []).map((m) => `[ ] ${m.item} — ${m.reason}`),
  ];

  const lines = [
    "================================================================",
    "FOGRIGHTS GRIEVANCE & EVIDENCE PACKET (NOT LEGAL ADVICE)",
    "================================================================",
    `Case ID: ${state.caseId || "LOCAL-DRAFT"}`,
    `Flight: ${f.airline} ${f.flight_number} (${f.origin} -> ${f.destination})`,
    `Disruption: ${f.disruption_type.toUpperCase()} | Stated Cause: ${f.stated_cause || "Unspecified"}`,
    `Scheduled (IST): ${f.scheduled_departure || "N/A"} | Revised (IST): ${f.revised_departure || "N/A"} | Cancel Notice (IST): ${f.cancellation_noticed_at || "N/A"}`,
    "",
    `VERDICT: ${ev.verdict}`,
    `Summary: ${ev.summary}`,
    "",
    "--- CITED DGCA CLAUSES ---",
    ...(ev.clauses || []).map(
      (c) => `* [${c.clause}] (${c.regulation})\n  Fact: ${c.fact_used}\n  Conclusion: ${c.conclusion}`
    ),
    "",
    "--- POTENTIAL ENTITLEMENTS ---",
    ...((ev.entitlements || []).length
      ? ev.entitlements.map((e) => `* ${e.label}: ${e.details}${e.caution ? `\n  Note: ${e.caution}` : ""}`)
      : ["* None triggered under current inputs."]),
    "",
    "--- MISSING EVIDENCE & INPUTS CHECKLIST ---",
    ...(missingLines.length ? missingLines : ["[x] Core evidence items present."]),
    "",
    "--- TAMPER-EVIDENT S3 / DYNAMODB HASH CHAIN ---",
    `Chain Valid: ${state.manifest.chain_valid !== false} | Head Hash: ${state.manifest.head_hash || GENESIS_HASH}`,
    ...(entries.length
      ? entries.map(
          (e) =>
            `#${e.seq} | ${e.s3_key} (ver: ${e.version_id || "—"})\n   File SHA-256: ${e.file_sha256}\n   Entry Hash:   ${e.entry_hash}\n   Recorded IST: ${formatIst(e.recorded_at)} (UTC: ${e.recorded_at})`
        )
      : ["(No files uploaded to S3 vault yet)"]),
    "",
    "--- DRAFT COMPLAINT (NODAL OFFICER / APPELLATE AUTHORITY / AIRSEWA) ---",
    `To: The Nodal Officer & Appellate Authority, ${f.airline || "[Airline]"}`,
    "Copy: MoCA AirSewa Portal (airsewa.gov.in)",
    `Subject: Request for DGCA CAR Section 3, Series M Entitlements — ${f.airline} ${f.flight_number}`,
    "",
    "Dear Sir/Madam,",
    `I held a confirmed booking on ${f.airline} ${f.flight_number} (${f.origin} to ${f.destination}) scheduled for ${f.scheduled_departure || "N/A"} IST.`,
    `The flight suffered a ${f.disruption_type} (stated cause: ${f.stated_cause || "unspecified"}).`,
    `Under ${ev.rules_effective.part_iv} and ${ev.rules_effective.part_ii}, I respectfully request the applicable facilities, refund/rebooking, and/or compensation outlined above.`,
    `Tamper-evident SHA-256 hashes of my supporting records are preserved in the FogRights evidence chain (Head Hash: ${state.manifest.head_hash || GENESIS_HASH}).`,
    "",
    "Escalation Note: Unresolved grievances may be escalated to AirSewa or the District Consumer Disputes Redressal Commission (pecuniary jurisdiction up to INR 50 lakh under the Consumer Protection Rules, 2021).",
  ];

  updatePacketMeta(f, ev);
  $("packetOutput").value = lines.join("\n");
});

$("copyPacketBtn").addEventListener("click", () => {
  const val = $("packetOutput").value;
  if (!val) return;
  copyText(val, $("copyPacketBtn"), "Copied");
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

(async function init() {
  try {
    const savedApi = localStorage.getItem(API_STORAGE_KEY);
    if (savedApi) $("apiBase").value = savedApi;
  } catch {
    // ignore
  }

  const params = new URLSearchParams(window.location.search);
  const c = params.get("case");
  const t = params.get("token");
  if (c && t) {
    state.caseId = c;
    state.token = t;
    state.uploadedTypes = loadStoredTypes(c);
    setCaseBadge(c);
    try {
      const res = await fetch(`${apiBase()}/cases/${encodeURIComponent(c)}`, {
        headers: { Authorization: `Bearer ${t}` },
      });
      if (res.ok) {
        const data = await res.json();
        fillFormFlight(data.flight || SCENARIOS.fog_delay);
        await refreshManifest();
        renderEvaluation();
        return;
      }
      showCaseNotice("warn", `Could not load saved case <span class="mono">${esc(c)}</span> (HTTP ${res.status}). Check the link or endpoint.`);
    } catch (err) {
      showCaseNotice("warn", `Could not reach AWS to load case <span class="mono">${esc(c)}</span> (${esc(err.message)}).`);
    }
  }
  fillFormFlight(SCENARIOS.fog_delay);
  renderManifestChain(state.manifest);
  renderEvaluation();
})();