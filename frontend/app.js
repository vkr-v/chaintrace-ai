/* ChainTrace AI - investigator dashboard (zero-build, no dependencies).
 *
 * Talks to the same API as any other client:
 *   GET  /health
 *   GET  /api/v1/demo/cases
 *   POST /api/v1/investigations/analyze
 *   POST /api/v1/reports/{case_id}
 *
 * The frontend never knows which provider produced the data; it only reads the
 * normalized SAHYOG-compatible response.
 */
"use strict";

const API = window.location.origin;
let LAST = null;

/* ------------------------------------------------------------------ utils -- */
const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value === null || value === undefined ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function shortAddr(value, head = 8, tail = 6) {
  const s = String(value || "");
  if (s.length <= head + tail + 3) return s;
  return `${s.slice(0, head)}…${s.slice(-tail)}`;
}

function usd(amount) {
  const n = Number(amount || 0);
  if (n >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return "$" + (n / 1e3).toFixed(1) + "K";
  return "$" + n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function ts(value) {
  if (!value) return "-";
  return String(value).replace("T", " ").replace("Z", "");
}

function scoreColor(score) {
  const n = Number(score || 0);
  if (n >= 70) return "#3ddc97";
  if (n >= 45) return "#ffb454";
  if (n >= 25) return "#4ea8ff";
  return "#8496ab";
}

function riskColor(score) {
  const n = Number(score || 0);
  if (n >= 75) return "#ff2d55";
  if (n >= 55) return "#ff5c5c";
  if (n >= 30) return "#ffb454";
  return "#3ddc97";
}

async function api(path, options) {
  const response = await fetch(API + path, options);
  let payload = null;
  try { payload = await response.json(); } catch (_) { payload = null; }
  if (!response.ok) {
    const message =
      (payload && payload.error && payload.error.message) ||
      `HTTP ${response.status} ${response.statusText}`;
    const code = payload && payload.error && payload.error.code;
    throw new Error(code ? `[${code}] ${message}` : message);
  }
  return payload;
}

function showError(message) {
  $("error-slot").innerHTML = message
    ? `<div class="error-box"><strong>Request failed.</strong> ${esc(message)}</div>`
    : "";
}

/* ------------------------------------------------------------------ health - */
async function loadHealth() {
  const pills = $("status-pills");
  try {
    const health = await api("/health");
    const provider = health.active_provider || {};
    const registry = health.vasp_registry || {};
    const live = health.live_mode || {};
    const intel = health.intelligence_provider || {};
    const synthetic = provider.is_synthetic;
    pills.innerHTML = `
      <span class="pill ${health.status === "ok" ? "ok" : "err"}">API <strong>${esc(health.status)}</strong></span>
      <span class="pill ${live.enabled ? "live" : "synthetic"}">
        Mode <strong>${live.enabled ? "LIVE" : "DEMO"}</strong>
      </span>
      <span class="pill ${synthetic ? "synthetic" : "live"}">
        Provider <strong>${esc(provider.name)}</strong> · ${synthetic ? "DEMO / SYNTHETIC" : "LIVE"}
      </span>
      <span class="pill ${intel.configured ? "live" : ""}">
        Intelligence <strong>${esc(intel.name || "none")}</strong>${intel.configured ? " · realtime" : ""}
      </span>
      <span class="pill">Chain <strong>Ethereum</strong></span>
      <span class="pill ${registry.is_live ? "live" : "synthetic"}">
        VASP registry <strong>${esc(registry.vasp_count)}</strong> ·
        ${esc(registry.indexed_addresses)} addresses (not comprehensive)
      </span>
      <span class="pill">Analyses stored <strong>${esc(health.stored_investigations)}</strong></span>
      <span class="pill">v${esc(health.version)}</span>`;
  } catch (error) {
    pills.innerHTML = `<span class="pill err">API unreachable</span>`;
    showError("Cannot reach the ChainTrace AI backend: " + error.message);
  }
}

/* -------------------------------------------------------------- demo cases - */
async function loadDemoCases() {
  const row = $("demo-row");
  try {
    const data = await api("/api/v1/demo/cases");
    const chips = (data.cases || []).map((c) =>
      `<button type="button" class="chip" data-case="${esc(c.case_id)}" data-wallet="${esc(c.wallet)}"
        data-chain="${esc(c.chain)}" title="${esc(c.summary)}">${esc(c.case_id)} · ${esc(c.title)}</button>`
    ).join("");
    row.innerHTML = `<span class="small muted nowrap">Demo cases:</span>${chips}`;
    row.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        row.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        $("case_id").value = chip.dataset.case;
        $("wallet").value = chip.dataset.wallet;
        $("chain").value = chip.dataset.chain || "ethereum";
        const found = (data.cases || []).find((c) => c.case_id === chip.dataset.case);
        $("demo-note").textContent = found
          ? `${found.summary}  →  Expected: ${found.expected_outcome}`
          : "";
      });
    });
    $("demo-note").textContent = data.warning || "";
  } catch (error) {
    row.innerHTML = `<span class="small muted">Demo cases unavailable: ${esc(error.message)}</span>`;
  }
}

/* ---------------------------------------------------------------- analyze -- */
async function runAnalysis(event) {
  if (event) event.preventDefault();
  const button = $("run-btn");
  const original = button.textContent;
  button.disabled = true;
  button.innerHTML = '<span class="spinner"></span>Tracing…';
  showError("");

  const body = {
    case_id: $("case_id").value.trim(),
    wallet: $("wallet").value.trim(),
    chain: $("chain").value,
    max_hops: Number($("max_hops").value),
  };

  try {
    const result = await api("/api/v1/investigations/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    LAST = result;
    render(result);
    loadHealth();
  } catch (error) {
    showError(error.message);
    $("results").classList.add("hidden");
    $("empty-state").classList.remove("hidden");
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

/* ----------------------------------------------------------------- render -- */
function render(r) {
  $("empty-state").classList.add("hidden");
  $("results").classList.remove("hidden");
  $("raw-output").classList.add("hidden");

  renderWarnings(r);
  renderCase(r);
  renderFindings(r);
  renderGraph(r);
  renderRanking(r);
  renderEvidence(r);
  renderRisk(r);
  renderTimeline(r);
  renderProvenance(r);
  $("narrative").textContent = r.narrative || "";
  $("attribution-reason").textContent = r.attribution_reason || "";
  $("analysis-meta").textContent =
    `${r.analysis_id} · completed ${ts(r.completed_at)} · ${r.duration_ms} ms`;
  window.scrollTo({ top: 260, behavior: "smooth" });
}

function renderWarnings(r) {
  const warnings = r.warnings || [];
  const provider = r.provider || {};
  const live = r.live_mode || {};
  const registry = r.registry || {};
  let html = "";
  if (provider.is_synthetic) {
    html += `<div class="warn-box"><strong>DEMO / SYNTHETIC DATA.</strong>
      Provider <em>${esc(provider.name)}</em> produced synthetic records for demonstration.
      No address, transaction or amount below corresponds to real blockchain activity.</div>`;
  } else if (!live.enabled) {
    // Real transactions but a synthetic registry: the graph is real, the labels
    // are not. Saying so is the whole point.
    html += `<div class="warn-box"><strong>LIVE TRANSACTIONS, DEMO LABELS.</strong>
      Transactions are real (<em>${esc(provider.name)}</em>) but the address registry is
      <em>${esc(live.address_registry || registry.data_origin)}</em>, so any VASP name shown is
      a demo label. Build the real registry with
      <code>python3 scripts/build_registry.py</code>.</div>`;
  }
  if (warnings.length) {
    html += `<div class="warn-box"><strong>Analysis warnings</strong><ul>${
      warnings.map((w) => `<li>${esc(w)}</li>`).join("")
    }</ul></div>`;
  }
  $("warn-slot").innerHTML = html;
}

function renderCase(r) {
  const summary = r.wallet_summary || {};
  const provider = r.provider || {};
  const live = r.live_mode || {};
  $("case-kpis").innerHTML = `
    <div class="kpi blue"><div class="k">Case ID</div><div class="v">${esc(r.case_id)}</div>
      <div class="s">Requested ${esc(ts(r.requested_at))}</div></div>
    <div class="kpi mono"><div class="k">Suspect Wallet</div><div class="v">${esc(r.wallet)}</div>
      <div class="s">${esc(r.chain)}</div></div>
    <div class="kpi"><div class="k">Transactions Analysed</div><div class="v">${esc(summary.tx_count || 0)}</div>
      <div class="s">${esc(ts(summary.first_seen))} → ${esc(ts(summary.last_seen))}</div></div>
    <div class="kpi"><div class="k">Value In / Out</div>
      <div class="v" style="font-size:19px">${esc(usd(summary.total_in_usd))} <small>/</small> ${esc(usd(summary.total_out_usd))}</div>
      <div class="s">received / forwarded</div></div>
    <div class="kpi ${provider.is_synthetic ? "warn" : "accent"}"><div class="k">Data Source</div>
      <div class="v" style="font-size:18px">${esc(provider.name)}</div>
      <div class="s">${esc(provider.data_origin)}</div></div>
    <div class="kpi ${live.enabled ? "accent" : "warn"}"><div class="k">Attribution Mode</div>
      <div class="v" style="font-size:18px">${live.enabled ? "LIVE" : "DEMO"}</div>
      <div class="s">labels: ${esc(live.address_registry || "unknown")}${
        live.intelligence_provider ? " + " + esc(live.intelligence_provider) : ""
      }</div></div>`;
}

function renderFindings(r) {
  const score = Number(r.attribution_score || 0);
  const risk = Number(r.risk_score || 0);
  const found = r.attribution_found;
  $("finding-kpis").innerHTML = `
    <div class="kpi ${found ? "accent" : ""}"><div class="k">Strongest VASP Association</div>
      <div class="v" style="font-size:22px">${esc(r.nearest_vasp || "NONE FOUND")}</div>
      <div class="s">${found ? esc(r.association_type || "") : "no strong association"}</div></div>

    <div class="kpi"><div class="k">Attribution Score</div>
      <div class="v" style="color:${scoreColor(score)}">${score.toFixed(1)} <small>/ 100</small></div>
      <div class="s"><span class="badge ${esc(r.attribution_strength)}">${esc(r.attribution_strength)}</span></div>
      <div class="gauge"><span style="width:${Math.max(2, score)}%;background:${scoreColor(score)}"></span></div></div>

    <div class="kpi"><div class="k">Risk Score</div>
      <div class="v" style="color:${riskColor(risk)}">${risk.toFixed(1)} <small>/ 100</small></div>
      <div class="s"><span class="badge ${esc(r.risk_level)}">${esc(r.risk_level)}</span></div>
      <div class="gauge"><span style="width:${Math.max(2, risk)}%;background:${riskColor(risk)}"></span></div></div>

    <div class="kpi blue"><div class="k">Path Distance</div>
      <div class="v">${r.path_distance === null || r.path_distance === undefined ? "-" : esc(r.path_distance)}
        <small>hop${Number(r.path_distance) === 1 ? "" : "s"}</small></div>
      <div class="s">${esc(r.association_type || "no path")}</div></div>

    <div class="kpi"><div class="k">Result Type</div>
      <div class="v" style="font-size:16px">${esc(r.result_type)}</div>
      <div class="s">ownership claimed: ${r.ownership_claim ? "yes" : "no"}</div></div>`;
}

/* ------------------------------------------------------------- flow graph -- */
function nodeColor(node) {
  if (node.is_subject) return "#ff5c5c";
  const type = String(node.type || "");
  if (type === "vasp" || type === "vasp_deposit_address") return "#3ddc97";
  if (type === "mixer" || type === "sanctioned" || type === "high_risk_service") return "#ffb454";
  return "#8496ab";
}

function renderGraph(r) {
  const svg = $("graph-svg");
  const graph = r.graph || { nodes: [], edges: [] };
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  $("graph-meta").textContent = `${nodes.length} nodes · ${edges.length} edges${graph.truncated ? " (trimmed for display)" : ""}`;

  const best =
    ((r.attribution_detail || {}).nearest_vasp || {}).best_path || null;
  $("path-text").innerHTML = best && best.path_labels
    ? "Shortest traced fund-flow path: <strong>" +
      best.path_labels.map((label) => esc(label.startsWith("0x") ? shortAddr(label) : label)).join(" → ") +
      `</strong> · ${best.tx_count} interaction(s) · ${esc(usd(best.total_amount_usd))}`
    : "No traced fund-flow path to a labelled VASP destination.";

  if (!nodes.length) {
    svg.innerHTML = `<text x="450" y="180" text-anchor="middle">No graph data available.</text>`;
    return;
  }

  // Layout: columns by hop distance from the subject wallet.
  const W = 900, H = Math.max(360, 90 * Math.max(...columnSizes(nodes)));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);

  const byHop = new Map();
  nodes.forEach((node) => {
    const hop = node.hop === null || node.hop === undefined ? 9 : node.hop;
    if (!byHop.has(hop)) byHop.set(hop, []);
    byHop.get(hop).push(node);
  });
  const hops = [...byHop.keys()].sort((a, b) => a - b);
  const colWidth = hops.length > 1 ? (W - 200) / (hops.length - 1) : 0;

  const pos = new Map();
  hops.forEach((hop, index) => {
    const column = byHop.get(hop);
    column.sort((a, b) => (b.volume_usd || 0) - (a.volume_usd || 0));
    const x = 100 + index * colWidth;
    const step = H / (column.length + 1);
    column.forEach((node, row) => pos.set(node.id, { x, y: step * (row + 1), node }));
  });

  const parts = [];
  parts.push(`<defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="#2c4257"></path>
    </marker></defs>`);

  const maxEdgeVolume = Math.max(1, ...edges.map((e) => e.total_amount_usd || 0));
  const pathNodes = new Set(best && best.path ? best.path : []);

  edges.forEach((edge) => {
    const a = pos.get(edge.source), b = pos.get(edge.target);
    if (!a || !b) return;
    const onPath =
      best && best.path &&
      best.path.some((n, i) => i < best.path.length - 1 && best.path[i] === edge.source && best.path[i + 1] === edge.target);
    const width = 1 + 3.5 * Math.sqrt((edge.total_amount_usd || 0) / maxEdgeVolume);
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2 - 22;
    parts.push(
      `<path d="M${a.x},${a.y} Q${mx},${my} ${b.x},${b.y}" fill="none"
        stroke="${onPath ? "#3ddc97" : "#24374a"}" stroke-width="${onPath ? width + 1 : width}"
        opacity="${onPath ? 0.95 : 0.5}" marker-end="url(#arrow)"></path>`,
      `<text x="${mx}" y="${my - 3}" text-anchor="middle" fill="${onPath ? "#3ddc97" : "#5c6f85"}">
        ${esc(edge.tx_count)}× ${esc(usd(edge.total_amount_usd))}</text>`
    );
  });

  pos.forEach(({ x, y, node }) => {
    const color = nodeColor(node);
    const radius = node.is_subject ? 15 : 11;
    const highlighted = pathNodes.has(node.id);
    const label = node.label && !String(node.label).startsWith("0x") ? node.label : shortAddr(node.id, 10, 6);
    parts.push(
      `<circle cx="${x}" cy="${y}" r="${radius}" fill="${color}"
        stroke="${highlighted ? "#e6edf3" : "#0b1017"}" stroke-width="${highlighted ? 2.5 : 2}"></circle>`,
      `<text class="name" x="${x}" y="${y - radius - 8}" text-anchor="middle">${esc(label)}</text>`,
      `<text x="${x}" y="${y + radius + 14}" text-anchor="middle">${esc(shortAddr(node.id, 6, 4))}</text>`,
      `<text x="${x}" y="${y + radius + 26}" text-anchor="middle">hop ${node.hop === null || node.hop === undefined ? "?" : esc(node.hop)} · ${esc(usd(node.volume_usd))}</text>`
    );
  });

  svg.innerHTML = parts.join("");
}

function columnSizes(nodes) {
  const counts = {};
  nodes.forEach((n) => {
    const hop = n.hop === null || n.hop === undefined ? 9 : n.hop;
    counts[hop] = (counts[hop] || 0) + 1;
  });
  const values = Object.values(counts);
  return values.length ? values : [4];
}

/* ---------------------------------------------------------------- ranking -- */
function renderRanking(r) {
  const rows = (r.vasp_ranking || []).map((item) => `
    <tr class="${item.rank === 1 ? "rank1" : ""}">
      <td>${esc(item.rank)}</td>
      <td><strong>${esc(item.vasp)}</strong>
        <div class="scorebar"><span style="width:${Math.max(2, Number(item.score))}%;background:${scoreColor(item.score)}"></span></div>
      </td>
      <td class="num"><strong>${Number(item.score).toFixed(1)}</strong></td>
      <td><span class="badge ${esc(item.strength)}">${esc(item.strength)}</span></td>
      <td class="small">${esc(item.association)}</td>
      <td class="num">${esc(item.path_distance)}</td>
      <td class="num">${esc(item.relevant_tx_count)}</td>
      <td class="num">${esc(usd(item.relevant_volume_usd))}</td>
    </tr>`).join("");
  $("ranking-table").querySelector("tbody").innerHTML =
    rows || `<tr><td colspan="8" class="center muted" style="padding:26px">
      No VASP candidates were identified within the hop limit.<br/>
      <span class="small">ChainTrace AI reports no attribution rather than inventing one.</span></td></tr>`;
}

/* --------------------------------------------------------------- evidence -- */
function renderEvidence(r) {
  const items = r.evidence || [];
  $("evidence-count").textContent = `${items.length} item(s)`;
  $("evidence-list").innerHTML = items.length
    ? items.map((item) => `
        <div class="ev ${esc(item.strength)}">
          <div class="head">
            <span class="badge ${esc(item.strength)}">${esc(item.strength)}</span>
            <span class="kind">${esc(item.kind)}</span>
            ${item.related_vasp ? `<span class="small muted">· ${esc(item.related_vasp)}</span>` : ""}
          </div>
          <div class="desc">${esc(item.description)}</div>
          ${(item.tx_hashes || []).length
            ? `<div class="hashes">${item.tx_hashes.slice(0, 4).map((h) => esc(shortAddr(h, 14, 10))).join(" · ")}</div>`
            : ""}
        </div>`).join("")
    : `<div class="notice">No evidence items were generated.</div>`;
}

/* ------------------------------------------------------------------- risk -- */
function renderRisk(r) {
  const detail = r.risk_detail || {};
  const signals = detail.signals || [];
  $("risk-coverage").textContent =
    detail.signal_coverage !== undefined ? `signal coverage ${Math.round(detail.signal_coverage * 100)}%` : "";
  $("risk-table").querySelector("tbody").innerHTML = signals.length
    ? signals.map((s) => `
        <tr>
          <td>${esc(s.name)}<div class="small muted">${esc(s.description)}</div></td>
          <td class="small ${s.available ? "" : "muted"}">${esc(s.status)}</td>
          <td class="num">${s.value === null || s.value === undefined ? "-" : Number(s.value).toFixed(1)}</td>
          <td class="num small">${esc(s.weight)}</td>
        </tr>`).join("")
    : `<tr><td colspan="4" class="center muted">No risk signals evaluated.</td></tr>`;
  $("risk-note").textContent = detail.note || "";
}

/* --------------------------------------------------------------- timeline -- */
function renderTimeline(r) {
  const items = r.timeline || [];
  $("timeline-count").textContent = `${items.length} event(s) shown`;
  $("timeline-list").innerHTML = items.length
    ? items.map((item) => {
        const direction = item.direction === "in" ? "in" : item.direction === "out" ? "out" : "mid";
        const label = direction === "in" ? "IN" : direction === "out" ? "OUT" : "HOP";
        return `<div class="timeline-item">
          <div class="t">${esc(ts(item.timestamp))}</div>
          <div><span class="dir ${direction}">${label}</span>
            <span class="mono small">${esc(shortAddr(item.from_address))} → ${esc(shortAddr(item.to_address))}</span>
            <div class="small muted mono">${esc(shortAddr(item.tx_hash, 14, 10))}</div></div>
          <div class="nowrap"><strong>${esc(usd(item.amount_usd))}</strong>
            <span class="small muted">${esc(item.token)}</span></div>
        </div>`;
      }).join("")
    : `<div class="notice">No transactions to display.</div>`;
}

/* ------------------------------------------------------------ provenance --- */
function renderProvenance(r) {
  const items = (r.source_provenance || []).slice(0, 60);
  $("provenance-table").querySelector("tbody").innerHTML = items.length
    ? items.map((p) => `
        <tr>
          <td class="small">${esc(p.provider)}</td>
          <td class="small">${esc(p.source)}</td>
          <td class="mono">${esc(p.address ? shortAddr(p.address, 8, 5) : "-")}
            ${p.tx_hash ? `<div class="small muted">${esc(shortAddr(p.tx_hash, 8, 5))}</div>` : ""}</td>
          <td class="small">${esc(p.reason)}<div class="small muted">observed ${esc(ts(p.observed_at))} · retrieved ${esc(ts(p.retrieved_at))}</div></td>
          <td class="small">${esc(p.data_origin)}</td>
        </tr>`).join("")
    : `<tr><td colspan="5" class="center muted">No provenance records.</td></tr>`;
}

/* ---------------------------------------------------------------- reports -- */
async function generateReport(format) {
  if (!LAST) return;
  showError("");
  try {
    const result = await api(`/api/v1/reports/${encodeURIComponent(LAST.case_id)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ format: format, persist: true }),
    });
    if (format === "html") {
      const win = window.open("", "_blank");
      if (win) { win.document.write(result.content); win.document.close(); }
      else showError("Popup blocked. Allow popups to view the HTML report.");
      return;
    }
    if (format === "text") {
      const pre = $("raw-output");
      pre.textContent = result.content;
      pre.classList.remove("hidden");
      pre.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const blob = new Blob([JSON.stringify(result.report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${LAST.case_id}_${LAST.analysis_id}_chaintrace_report.json`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  } catch (error) {
    showError(error.message);
  }
}

async function downloadPdf() {
  if (!LAST) return;
  showError("");
  // Stream the PDF straight from the raw endpoint rather than round-tripping
  // base64 through JSON.
  const url = `${API}/api/v1/reports/${encodeURIComponent(LAST.case_id)}/pdf`;
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status} ${response.statusText}`);
    const blob = await response.blob();
    const href = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = href;
    link.download = `${LAST.case_id}_${LAST.analysis_id}_chaintrace_report.pdf`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(href);
  } catch (error) {
    showError("PDF download failed: " + error.message);
  }
}

/* -------------------------------------------------------------------- init - */
document.addEventListener("DOMContentLoaded", () => {
  $("analyze-form").addEventListener("submit", runAnalysis);
  $("btn-report-pdf").addEventListener("click", () => downloadPdf());
  $("btn-report-html").addEventListener("click", () => generateReport("html"));
  $("btn-report-json").addEventListener("click", () => generateReport("json"));
  $("btn-report-text").addEventListener("click", () => generateReport("text"));
  $("btn-raw-json").addEventListener("click", () => {
    const pre = $("raw-output");
    if (!LAST) return;
    pre.textContent = JSON.stringify(LAST, null, 2);
    pre.classList.toggle("hidden");
  });
  loadHealth();
  loadDemoCases();
});
