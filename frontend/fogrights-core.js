(() => {
  "use strict";

  const DEFAULT_API_BASE =
    "https://m2nqyvkx4kir2eiqrvkqrwtnki0nnhub.lambda-url.ap-southeast-2.on.aws";
  const API_BASE_STORAGE_KEY = "fogrights_api_base";
  const DOC_META_PREFIX = "fogrights_doc_meta_";
  const MAX_BYTES = 5 * 1024 * 1024;
  const GENESIS_HASH = "0".repeat(64);
  const ALLOWED_MIME_TYPES = [
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/pdf",
    "text/plain",
  ];

  const EXT_MIME_MAP = {
    jpg: "image/jpeg",
    jpeg: "image/jpeg",
    png: "image/png",
    webp: "image/webp",
    pdf: "application/pdf",
    txt: "text/plain",
  };

  function normalizeBaseUrl(raw) {
    const cleaned = String(raw || "").trim().replace(/\/+$/, "");
    if (!cleaned) return "";
    try {
      const u = new URL(cleaned);
      const isLocal =
        u.hostname === "localhost" || u.hostname === "127.0.0.1";
      if (u.protocol === "https:" || (u.protocol === "http:" && isLocal)) {
        return u.origin + u.pathname.replace(/\/+$/, "");
      }
    } catch {
      return "";
    }
    return "";
  }

  function getApiBase() {
    try {
      const stored = normalizeBaseUrl(localStorage.getItem(API_BASE_STORAGE_KEY));
      if (stored) return stored;
    } catch {
      // ignore storage errors
    }
    return DEFAULT_API_BASE;
  }

  function setApiBase(url) {
    const normalized = normalizeBaseUrl(url);
    try {
      if (!normalized || normalized === DEFAULT_API_BASE) {
        localStorage.removeItem(API_BASE_STORAGE_KEY);
        return DEFAULT_API_BASE;
      }
      localStorage.setItem(API_BASE_STORAGE_KEY, normalized);
      return normalized;
    } catch {
      return normalized || DEFAULT_API_BASE;
    }
  }

  function esc(str) {
    return String(str ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function formatBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatDuration(mins) {
    const total = Number(mins);
    if (!Number.isFinite(total) || total < 0) return "";
    const h = Math.floor(total / 60);
    const m = Math.round(total % 60);
    if (h === 0) return `${m}m`;
    if (m === 0) return `${h}h`;
    return `${h}h ${m}m`;
  }

  function formatINR(num) {
    return "₹" + (Number(num) || 0).toLocaleString("en-IN");
  }

  function formatIst(value) {
    if (!value) return "";
    const d = new Date(toIsoIst(value) || value);
    if (Number.isNaN(d.getTime())) return String(value);
    return (
      d.toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }) + " IST"
    );
  }

  function toIsoIst(value) {
    const s = String(value || "").trim();
    if (!s) return null;
    if (/[zZ]$|[+-]\d{2}:\d{2}$/.test(s)) return s;
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s)) return `${s}:00+05:30`;
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(s)) return `${s}+05:30`;
    return s;
  }

  function resolveMimeType(file) {
    const raw = String(file?.type || "").trim().toLowerCase();
    if (ALLOWED_MIME_TYPES.includes(raw)) return raw;
    const name = String(file?.name || "");
    const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
    return EXT_MIME_MAP[ext] || "";
  }

  async function sha256Buffer(arrayBuffer) {
    if (!(window.crypto && window.crypto.subtle)) {
      throw new Error(
        "SHA-256 requires a secure browser context (HTTPS or localhost)."
      );
    }
    const digest = await window.crypto.subtle.digest("SHA-256", arrayBuffer);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }

  async function sha256Text(str) {
    const encoded = new TextEncoder().encode(String(str ?? ""));
    return sha256Buffer(encoded.buffer);
  }

  async function sha256File(file) {
    return sha256Buffer(await file.arrayBuffer());
  }

  function isValidSha256(hex) {
    return /^[0-9a-f]{64}$/i.test(String(hex || "").trim());
  }

  // Matches src/on_upload/app.py and src/router/manifest.py verbatim:
  // `${prev_hash}|${seq}|${s3_key}|${version_id}|${file_sha256}|${recorded_at}`
  async function computeBackendEntryHash(entry) {
    const payload = [
      entry.prev_hash || "",
      entry.seq,
      entry.s3_key || entry.key || "",
      entry.version_id || "",
      entry.file_sha256 || "",
      entry.recorded_at || "",
    ].join("|");
    return sha256Text(payload);
  }

  async function verifyManifestChain(manifest) {
    const entries = Array.isArray(manifest?.entries) ? manifest.entries : [];
    let expectedPrev = GENESIS_HASH;
    const results = [];
    let allValid = true;

    for (const entry of entries) {
      const recomputed = await computeBackendEntryHash(entry);
      const prevOk = entry.prev_hash === expectedPrev;
      const hashOk = recomputed === entry.entry_hash;
      const ok = prevOk && hashOk;
      if (!ok) allValid = false;
      results.push({
        seq: entry.seq,
        s3_key: entry.s3_key || "",
        prev_ok: prevOk,
        hash_ok: hashOk,
        ok,
        recomputed,
      });
      expectedPrev = entry.entry_hash || "";
    }

    const headMatches =
      !manifest?.head_hash ||
      (entries.length === 0
        ? manifest.head_hash === GENESIS_HASH
        : manifest.head_hash === expectedPrev);

    return {
      valid: allValid && headMatches,
      count: entries.length,
      head_hash: expectedPrev,
      head_matches: headMatches,
      entries: results,
    };
  }

  // URL fragment capability tokens (#case=...&token=...) keep tokens out of
  // HTTP request lines and Referer headers. Legacy ?case=...&token=... links
  // are migrated in-place to the fragment on load.
  function parseCaseFromLocation() {
    const hashRaw = (window.location.hash || "").replace(/^#/, "");
    const hashParams = new URLSearchParams(hashRaw);
    const hCase = (hashParams.get("case") || "").trim();
    const hToken = (hashParams.get("token") || "").trim();
    if (hCase && hToken) return { caseId: hCase, token: hToken, migrated: false };

    const searchParams = new URLSearchParams(window.location.search || "");
    const qCase = (searchParams.get("case") || "").trim();
    const qToken = (searchParams.get("token") || "").trim();
    if (qCase && qToken) {
      searchParams.delete("case");
      searchParams.delete("token");
      const qs = searchParams.toString();
      const nextUrl =
        `${window.location.pathname}${qs ? `?${qs}` : ""}` +
        `#case=${encodeURIComponent(qCase)}&token=${encodeURIComponent(qToken)}`;
      window.history.replaceState(null, "", nextUrl);
      return { caseId: qCase, token: qToken, migrated: true };
    }

    return { caseId: "", token: "", migrated: false };
  }

  function writeCaseToLocation(caseId, token) {
    if (!caseId || !token) return;
    const nextUrl =
      `${window.location.pathname}${window.location.search}` +
      `#case=${encodeURIComponent(caseId)}&token=${encodeURIComponent(token)}`;
    window.history.replaceState(null, "", nextUrl);
  }

  function buildShareUrl(caseId, token) {
    if (!caseId || !token) return "";
    return (
      `${window.location.origin}${window.location.pathname}` +
      `#case=${encodeURIComponent(caseId)}&token=${encodeURIComponent(token)}`
    );
  }

  function clearCaseFromLocation() {
    const clean = `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(null, "", clean);
  }

  function loadDocMeta(caseId) {
    if (!caseId) return {};
    try {
      const raw = localStorage.getItem(DOC_META_PREFIX + caseId);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function saveDocMeta(caseId, s3Key, meta) {
    if (!caseId || !s3Key) return;
    const map = loadDocMeta(caseId);
    map[s3Key] = meta;
    try {
      localStorage.setItem(DOC_META_PREFIX + caseId, JSON.stringify(map));
    } catch {
      // ignore storage errors
    }
  }

  async function apiJson(path, options = {}) {
    const base = normalizeBaseUrl(options.baseUrl) || getApiBase();
    const headers = { ...(options.headers || {}) };
    if (options.token) {
      headers.Authorization = `Bearer ${options.token}`;
    }
    let body = options.body;
    if (body !== undefined && typeof body !== "string") {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }

    const res = await fetch(`${base}${path}`, {
      method: options.method || "GET",
      headers,
      body,
      signal: options.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (HTTP ${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function healthCheck(opts = {}) {
    return apiJson("/health", { baseUrl: opts.baseUrl, signal: opts.signal });
  }

  function evaluate(payload, opts = {}) {
    const path =
      opts.caseId && opts.token
        ? `/cases/${encodeURIComponent(opts.caseId)}/evaluate`
        : "/evaluate";
    return apiJson(path, {
      method: "POST",
      body: payload,
      token: opts.token,
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  function createCase(flight, opts = {}) {
    return apiJson("/cases", {
      method: "POST",
      body: { flight: flight || {} },
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  function getCase(caseId, token, opts = {}) {
    return apiJson(`/cases/${encodeURIComponent(caseId)}`, {
      token,
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  function presignUpload(caseId, token, { filename, content_type }, opts = {}) {
    return apiJson(`/cases/${encodeURIComponent(caseId)}/presign`, {
      method: "POST",
      token,
      body: { filename, content_type },
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  async function uploadFileToS3(presignData, file) {
    const fd = new FormData();
    Object.entries(presignData.fields || {}).forEach(([k, v]) => fd.append(k, v));
    fd.append("file", file);

    const res = await fetch(presignData.url, {
      method: "POST",
      body: fd,
    });
    if (!res.ok) {
      throw new Error(`Evidence upload failed (HTTP ${res.status})`);
    }
    return presignData.key;
  }

  function getManifest(caseId, token, opts = {}) {
    return apiJson(`/cases/${encodeURIComponent(caseId)}/manifest`, {
      token,
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  async function waitForManifestEntry(caseId, token, opts = {}) {
    const timeoutMs = opts.timeoutMs || 22000;
    const intervalMs = opts.intervalMs || 1500;
    const started = Date.now();
    const expectedKey = opts.expectedKey || "";
    const expectedSha256 = (opts.expectedSha256 || "").toLowerCase();
    const minCount = Number(opts.minCount || 0);

    while (Date.now() - started < timeoutMs) {
      const manifest = await getManifest(caseId, token, { baseUrl: opts.baseUrl });
      const entries = Array.isArray(manifest?.entries) ? manifest.entries : [];
      const found =
        (expectedKey && entries.some((e) => e.s3_key === expectedKey)) ||
        (expectedSha256 &&
          entries.some((e) => (e.file_sha256 || "").toLowerCase() === expectedSha256)) ||
        (minCount > 0 && entries.length >= minCount);
      if (found) return { manifest, confirmed: true };
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }

    const lastManifest = await getManifest(caseId, token, { baseUrl: opts.baseUrl });
    return { manifest: lastManifest, confirmed: false };
  }

  function buildPacket(payload, opts = {}) {
    const path =
      opts.caseId && opts.token
        ? `/cases/${encodeURIComponent(opts.caseId)}/packet`
        : "/packet";
    return apiJson(path, {
      method: "POST",
      body: payload,
      token: opts.token,
      baseUrl: opts.baseUrl,
      signal: opts.signal,
    });
  }

  async function verifyHash(fileSha256, opts = {}) {
    const cleaned = String(fileSha256 || "").trim().toLowerCase();
    const base = normalizeBaseUrl(opts.baseUrl) || getApiBase();
    const res = await fetch(`${base}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_sha256: cleaned }),
      signal: opts.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 400 && data && data.valid_format === false) {
      return data;
    }
    if (!res.ok) {
      throw new Error(data.error || `Verification failed (HTTP ${res.status})`);
    }
    return data;
  }

  function mapReasonToCauseCategory(reason) {
    switch (reason) {
      case "weather":
        return "extraordinary";
      case "operational":
        return "operational";
      case "it_outage":
        return "ambiguous_third_party";
      case "vague":
      case "other":
        return "unspecified";
      default:
        return null;
    }
  }

  function triBool(val) {
    if (val === "yes" || val === true) return true;
    if (val === "no" || val === false) return false;
    return null;
  }

  function optionalNumber(val) {
    const s = String(val ?? "").trim();
    if (!s) return null;
    const n = Number(s);
    return Number.isFinite(n) && n >= 0 ? n : null;
  }

  function optionalPositiveInt(val) {
    const n = optionalNumber(val);
    return n !== null && n > 0 ? Math.round(n) : null;
  }

  // Maps UI form fields to src/engine/rules.py without inventing defaults.
  function mapFormToFlight(f) {
    const flight = {};
    if (f.airline) flight.airline = f.airline;
    if (f.flightNum) flight.flight_number = f.flightNum;
    if (f.carrier) flight.carrier_type = f.carrier;
    if (f.origin) flight.origin = f.origin;
    if (f.dest) flight.destination = f.dest;
    if (f.disruption) flight.disruption_type = f.disruption;

    const domestic = triBool(f.isDomestic);
    if (domestic !== null) flight.is_domestic = domestic;

    const blockMinutes = optionalPositiveInt(f.duration);
    if (blockMinutes !== null) flight.block_time_minutes = blockMinutes;

    const schedIso = toIsoIst(f.sched);
    if (schedIso) flight.scheduled_departure = schedIso;

    if (f.disruption === "delay") {
      const revIso = toIsoIst(f.revised);
      if (revIso) flight.revised_departure = revIso;
    }
    if (f.disruption === "cancellation") {
      const noticeIso = toIsoIst(f.notice);
      if (noticeIso) flight.cancellation_noticed_at = noticeIso;
    }

    const causeCategory = mapReasonToCauseCategory(f.reason);
    if (causeCategory) flight.cause_category = causeCategory;
    if (f.wording) flight.stated_cause = f.wording;

    const basicFare = optionalNumber(f.baseFare);
    if (basicFare !== null) flight.basic_fare_inr = basicFare;
    const fuel = optionalNumber(f.fuel);
    if (fuel !== null) flight.fuel_surcharge_inr = fuel;

    if (f.payment) flight.payment_mode = f.payment;
    if (f.payment === "agent") flight.booked_via_agent = true;

    const checkedIn = triBool(f.checkin);
    if (checkedIn !== null) flight.checked_in_on_time = checkedIn;

    const contactProvided = triBool(f.contact);
    if (contactProvided !== null) flight.contact_details_provided = contactProvided;

    const altOffered = triBool(f.alt);
    if (altOffered !== null) flight.alternate_offered = altOffered;

    if (f.declinedAlt) flight.alternate_refused = true;

    if (f.disruption === "denied_boarding") {
      const voluntary = triBool(f.voluntary);
      if (voluntary !== null) flight.voluntary = voluntary;
      const altTaken = triBool(f.altTaken);
      if (altTaken !== null) flight.alternate_taken = altTaken;
      const altDelay = optionalNumber(f.altDelayMins);
      if (altDelay !== null) flight.alternate_departure_delay_minutes = Math.round(altDelay);
    }

    if (f.disruption === "downgrade") {
      const inv = triBool(f.involuntaryDowngrade);
      if (inv !== null) flight.involuntary_downgrade = inv;
      const ticketPrice = optionalNumber(f.ticketPrice);
      if (ticketPrice !== null) flight.ticket_price_inr = ticketPrice;
      const distKm = optionalPositiveInt(f.distanceKm);
      if (distKm !== null) flight.distance_km = distKm;
    }

    return flight;
  }

  function mapEvidenceTypesForEngine(entries, docMetaMap, disruption) {
    const out = new Set();
    for (const entry of entries || []) {
      const meta = docMetaMap?.[entry.s3_key] || {};
      const type = String(meta.type || "").toLowerCase();
      if (type === "boarding_pass" || type === "ticket") {
        out.add(type);
      } else if (type === "notice") {
        out.add(disruption === "cancellation" ? "cancellation_notice" : "delay_notice");
      } else if (type === "delay_notice" || type === "cancellation_notice") {
        out.add(type);
      } else if (type) {
        out.add(type);
      }
    }
    return [...out];
  }

  function verdictMeta(verdict) {
    const map = {
      ELIGIBLE: {
        label: "Eligible under DGCA rules",
        cls: "bg-[#ECFDF5] border-[#A7F3D0] text-[#047857]",
      },
      CONDITIONALLY_ELIGIBLE: {
        label: "Conditionally eligible",
        cls: "bg-[#FFFBEB] border-[#FDE68A] text-[#B45309]",
      },
      EXEMPTION_POSSIBLE: {
        label: "Exemption possible",
        cls: "bg-[#FFFBEB] border-[#FDE68A] text-[#B45309]",
      },
      DISPUTED_CHECK_MANUALLY: {
        label: "Needs manual review",
        cls: "bg-[#FFF1F2] border-[#FECDD3] text-[#BE123C]",
      },
      NO_ENTITLEMENT_YET: {
        label: "No entitlement triggered yet",
        cls: "bg-[#F1F5F9] border-[#E2E8F0] text-[#475569]",
      },
      INSUFFICIENT_INFO: {
        label: "More details needed",
        cls: "bg-[#EFF6FC] border-[#BFDBFE] text-[#0B63A5]",
      },
      OUT_OF_SCOPE: {
        label: "Outside current scope",
        cls: "bg-[#F1F5F9] border-[#E2E8F0] text-[#475569]",
      },
    };
    return (
      map[verdict] || {
        label: verdict || "Checking...",
        cls: "bg-[#F1F5F9] border-[#E2E8F0] text-[#475569]",
      }
    );
  }

  function filenameFromKey(s3Key) {
    const base = String(s3Key || "").split("/").pop() || "evidence-file";
    return base.replace(/^[0-9a-f]{8}_/i, "");
  }

  window.FogRightsCore = {
    DEFAULT_API_BASE,
    MAX_BYTES,
    GENESIS_HASH,
    ALLOWED_MIME_TYPES,
    getApiBase,
    setApiBase,
    esc,
    formatBytes,
    formatDuration,
    formatINR,
    formatIst,
    toIsoIst,
    resolveMimeType,
    sha256Buffer,
    sha256Text,
    sha256File,
    isValidSha256,
    computeBackendEntryHash,
    verifyManifestChain,
    parseCaseFromLocation,
    writeCaseToLocation,
    buildShareUrl,
    clearCaseFromLocation,
    loadDocMeta,
    saveDocMeta,
    healthCheck,
    evaluate,
    createCase,
    getCase,
    presignUpload,
    uploadFileToS3,
    getManifest,
    waitForManifestEntry,
    buildPacket,
    verifyHash,
    mapFormToFlight,
    mapEvidenceTypesForEngine,
    verdictMeta,
    filenameFromKey,
  };
})();