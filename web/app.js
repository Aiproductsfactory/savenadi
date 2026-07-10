/* SaveNadi dashboard front-end */
const state = { token: null, user: null, map: null, markers: {}, chart: null,
               sites: [], currentSite: null, ws: null };

const $ = (id) => document.getElementById(id);
const api = async (path, opts = {}) => {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json",
               ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
               ...(opts.headers || {}) },
  });
  if (res.status === 401) { logout(); throw new Error("unauthorized"); }
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.headers.get("content-type")?.includes("application/json") ? res.json() : res;
};

/* -------------------------- NAVIGATION -------------------------- */
function showLogin() {
  $("landing").classList.add("hidden");
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
}
function showLanding() {
  $("login").classList.add("hidden");
  $("app").classList.add("hidden");
  $("landing").classList.remove("hidden");
}

/* ----------------------------- AUTH ----------------------------- */
$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-error").textContent = "";
  const body = new URLSearchParams({ username: $("username").value, password: $("password").value });
  let res;
  try {
    res = await fetch("/api/auth/login", { method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" }, body });
  } catch {
    $("login-error").innerHTML = "Cannot reach the SaveNadi server. Start it with " +
      "<b>python run.py</b> and open <b>http://127.0.0.1:8000/</b> (not Live Server).";
    return;
  }
  // If the backend isn't serving this page (e.g. opened via Live Server :5500),
  // the response won't be JSON — give a precise, actionable message.
  const ct = res.headers.get("content-type") || "";
  if (!ct.includes("application/json")) {
    $("login-error").innerHTML = "No API backend on this address. Run <b>python run.py</b> " +
      "and open <b>http://127.0.0.1:8000/</b> — the login won't work on Live Server (:5500).";
    return;
  }
  const data = await res.json();
  if (!res.ok) { $("login-error").textContent = data.detail || "Login failed"; return; }
  state.token = data.access_token;
  state.user = data;
  localStorage.setItem("snToken", data.access_token);
  localStorage.setItem("snUser", JSON.stringify(data));
  enterApp();
});

function enterApp() {
  $("landing").classList.add("hidden");
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("user-info").textContent = `${state.user.full_name} · ${state.user.role.toUpperCase()}`;
  initMap();
  refreshAll();
  connectWS();
  setInterval(refreshAll, 15000);
}

function logout() {
  localStorage.removeItem("snToken"); localStorage.removeItem("snUser");
  state.token = null; if (state.ws) state.ws.close();
  showLanding();
}
$("logout").addEventListener("click", logout);

/* ----------------------------- TABS ----------------------------- */
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
  document.querySelectorAll(".tab-pane").forEach((x) => x.classList.remove("active"));
  t.classList.add("active");
  $(`tab-${t.dataset.tab}`).classList.add("active");
  if (t.dataset.tab === "alerts") loadAlerts();
  if (t.dataset.tab === "evidence") loadEvidence();
  if (t.dataset.tab === "fleet") loadFleet();
  if (t.dataset.tab === "reports") loadMpr();
}));

/* ----------------------------- MAP ----------------------------- */
const SEV_COLOR = { ok:"#2fbf71", warning:"#e6b800", violation:"#ef7d2e",
                    severe:"#e23b3b", unknown:"#777" };

function initMap() {
  if (state.map) return;
  state.map = L.map("map").setView([19.2, 73.4], 8);
  L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    attribution: "© OpenStreetMap, © CARTO", maxZoom: 19 }).addTo(state.map);
}

function renderMap(sites) {
  sites.forEach((s) => {
    const color = SEV_COLOR[s.severity] || "#777";
    if (state.markers[s.id]) {
      state.markers[s.id].setStyle({ fillColor: color });
    } else {
      const m = L.circleMarker([s.lat, s.lon], {
        radius: s.priority === "CRITICAL" ? 9 : 7, color: "#0b3d2e",
        weight: 1.5, fillColor: color, fillOpacity: 0.9 }).addTo(state.map);
      m.on("click", () => openSiteDetail(s.id, s.name));
      state.markers[s.id] = m;
    }
    state.markers[s.id].bindPopup(
      `<b>${s.name}</b><br/>${s.water_body} · ${s.priority}<br/>` +
      `Status: <b style="color:${color}">${(s.severity||"?").toUpperCase()}</b>` +
      (s.open_alerts ? `<br/>🚨 ${s.open_alerts} open alert(s)` : ""));
  });
}

/* --------------------------- DASHBOARD --------------------------- */
async function refreshAll() {
  try {
    const ov = await api("/api/overview");
    renderKpis(ov);
    const sites = await api("/api/sites");
    state.sites = sites;
    renderMap(sites);
    const alerts = await api("/api/alerts?status=open&limit=1");
    const openCount = (await api("/api/overview")).open_alerts;
    $("alert-badge").textContent = openCount > 0 ? openCount : "";
  } catch (e) { /* ignore transient */ }
}

function renderKpis(ov) {
  const cards = [
    { v: ov.sites, l: "Monitored Sites" },
    { v: ov.readings_24h, l: "Readings / 24h" },
    { v: ov.anomalies_24h, l: "Anomalies / 24h", c: ov.anomalies_24h ? "warn":"" },
    { v: ov.severe_24h, l: "Severe / 24h", c: ov.severe_24h ? "alarm":"" },
    { v: ov.open_alerts, l: "Open Alerts", c: ov.open_alerts ? "alarm":"" },
    { v: ov.evidence_packages, l: "Evidence Sealed" },
  ];
  $("kpis").innerHTML = cards.map((c) =>
    `<div class="kpi ${c.c||""}"><div class="v">${c.v}</div><div class="l">${c.l}</div></div>`).join("");
}

/* ------------------------- SITE DETAIL ------------------------- */
const PARAMS = ["cod","bod","ph","do","turbidity","ammonia","chromium","arsenic","mercury","lead","conductivity"];
async function openSiteDetail(id, name) {
  state.currentSite = id;
  $("site-detail-card").style.display = "block";
  $("sd-title").textContent = `Site Detail — ${name}`;
  $("sd-param").innerHTML = PARAMS.map((p)=>`<option value="${p}">${p.toUpperCase()}</option>`).join("");
  $("sd-param").onchange = () => drawSiteChart(id);
  const detail = await api(`/api/sites/${id}`);
  $("sd-anoms").innerHTML = detail.recent_anomalies.length
    ? "<b>Recent anomalies:</b>" + detail.recent_anomalies.map((a)=>
        `<div><span class="pill ${a.severity}">${a.severity}</span> ${a.ts.slice(11,19)} — ${a.summary}</div>`).join("")
    : "<span class='muted'>No anomalies recorded for this site.</span>";
  drawSiteChart(id);
  $("site-detail-card").scrollIntoView({ behavior: "smooth" });
}
function closeSiteDetail(){ $("site-detail-card").style.display="none"; state.currentSite=null; }

async function drawSiteChart(id) {
  const param = $("sd-param").value;
  const ts = await api(`/api/sites/${id}/timeseries?param=${param}&hours=6`);
  const labels = ts.points.map((p)=>p.ts.slice(11,19));
  const data = ts.points.map((p)=>p.value);
  if (state.chart) state.chart.destroy();
  state.chart = new Chart($("sd-chart"), {
    type: "line",
    data: { labels, datasets: [{ label: param.toUpperCase(), data, borderColor: "#1fbf75",
      backgroundColor: "rgba(31,191,117,.12)", fill: true, tension: .25, pointRadius: 0 }] },
    options: { responsive: true, plugins: { legend: { labels: { color: "#8aa79d" } } },
      scales: { x: { ticks: { color: "#8aa79d", maxTicksLimit: 8 }, grid:{color:"#27392f"} },
                y: { ticks: { color: "#8aa79d" }, grid:{color:"#27392f"} } } },
  });
}

/* ----------------------------- FEED ----------------------------- */
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  state.ws = new WebSocket(`${proto}://${location.host}/ws/live`);
  state.ws.onopen = () => $("ws-dot").classList.add("live");
  state.ws.onclose = () => { $("ws-dot").classList.remove("live"); setTimeout(connectWS, 3000); };
  state.ws.onmessage = (ev) => handleEvent(JSON.parse(ev.data));
}

function handleEvent(e) {
  const feed = $("feed");
  const t = (e.ts || "").slice(11, 19);
  let html;
  if (e.type === "alert") {
    const ocemsTag = (e.ocems && (e.ocems.verdict==="divergent"||e.ocems.verdict==="data_gap"))
      ? `<br/>🛰 OCEMS ${e.ocems.verdict==="divergent"?"under-reporting":"data-gap"}` : "";
    html = `<div class="feed-item alert ${e.severity}"><div class="ft">${t} · ALERT</div>` +
      `<b>${e.site_name}</b> — <span class="pill ${e.severity}">${e.severity}</span><br/>${e.summary||""}` +
      (e.attribution ? `<br/>🎯 ${e.attribution.industry_name} (${Math.round(e.attribution.confidence*100)}%)`:"") +
      ocemsTag +
      (e.evidence_ref ? `<br/>📄 <span class="link" onclick="viewEvidence('${e.evidence_ref}')">${e.evidence_ref}</span>`:"") +
      `</div>`;
    refreshAll();
  } else {
    if (e.severity === "ok" && Math.random() > 0.25) return; // sample clean readings
    html = `<div class="feed-item ${e.severity}"><div class="ft">${t}</div>` +
      `${e.site_name} — <span class="pill ${e.severity}">${e.severity}</span> · COD ${e.values?.cod ?? "-"} · pH ${e.values?.ph ?? "-"}</div>`;
    // update marker live
    const s = state.sites.find((x)=>x.code===e.site_code);
    if (s && state.markers[s.id]) state.markers[s.id].setStyle({ fillColor: SEV_COLOR[e.severity] });
  }
  feed.insertAdjacentHTML("afterbegin", html);
  while (feed.children.length > 60) feed.lastChild.remove();
}

/* ----------------------------- ALERTS ----------------------------- */
$("alert-filter").addEventListener("change", loadAlerts);
async function loadAlerts() {
  const f = $("alert-filter").value;
  const alerts = await api(`/api/alerts?limit=100${f?`&status=${f}`:""}`);
  const canAck = ["mpcb","cpcb","municipal","admin"].includes(state.user.role);
  $("alerts-list").innerHTML = alerts.length ? alerts.map((a)=>{
    const actions = (a.actions||[]).map((x)=>
      `&bull; [${(x.ts||"").slice(11,19)}] <b>${x.action}</b> → ${x.target} (ETA ${x.eta_seconds}s, ${x.status})`).join("<br/>");
    const rf = a.risk_forecast || {};
    return `<div class="alert-item ${a.status==='open'?'open-body':''}">
      <div class="alert-top">
        <span class="pill ${a.severity}">${a.severity}</span>
        <span class="alert-title">${a.site}</span>
        <span class="muted">${a.ts.slice(0,19).replace('T',' ')} · routed to ${a.routed_to.join(", ")}</span>
        <span class="pill ${a.status}">${a.status}</span>
        <div class="alert-actions">
          <button class="btn" onclick="this.closest('.alert-item').classList.toggle('open-body')">Details</button>
          ${canAck && a.status==='open' ? `<button class="btn warn" onclick="ackAlert(${a.id},'ack')">Acknowledge</button>`:""}
          ${canAck && a.status!=='resolved' ? `<button class="btn primary" onclick="ackAlert(${a.id},'resolved')">Resolve</button>`:""}
        </div>
      </div>
      <div class="alert-body">
        ${a.suspect ? `<div class="attrib">🎯 <b>Polluter attribution:</b> ${a.suspect} — confidence ${Math.round((a.suspect_confidence||0)*100)}%</div>`:""}
        ${ocemsBlock(a.ocems_verdict, a.ocems_detail)}
        <div><b>Predictive risk:</b> ${rf.risk_level||"n/a"} (score ${rf.risk_score??"-"}) · rising: ${(rf.rising_parameters||[]).join(", ")||"none"}</div>
        <div style="margin-top:8px"><b>Automated response log:</b><div class="action-log">${actions||"—"}</div></div>
        ${a.evidence_ref ? `<div style="margin-top:8px">📄 Evidence: <span class="link" onclick="viewEvidence('${a.evidence_ref}')">${a.evidence_ref}</span></div>`:""}
        ${a.acked_by ? `<div class="muted" style="margin-top:6px">Handled by ${a.acked_by}</div>`:""}
      </div></div>`;
  }).join("") : "<p class='muted'>No alerts.</p>";
}

async function ackAlert(id, status) {
  await api(`/api/alerts/${id}/ack`, { method:"POST", body: JSON.stringify({ status }) });
  loadAlerts(); refreshAll();
}

/* ----------------------------- EVIDENCE ----------------------------- */
async function loadEvidence() {
  const rows = await api("/api/evidence?limit=100");
  const tb = $("evidence-table").querySelector("tbody");
  tb.innerHTML = rows.length ? rows.map((e)=>`<tr>
    <td><span class="link" onclick="viewEvidence('${e.ref}')">${e.ref}</span></td>
    <td>${e.ts.slice(0,19).replace('T',' ')}</td>
    <td>${e.site||"-"}</td>
    <td><span class="pill ${e.severity}">${e.severity||"-"}</span></td>
    <td>${e.suspect||"<span class='muted'>unattributed</span>"}</td>
    <td class="hash">${e.content_hash.slice(0,18)}…</td>
    <td>${e.has_pdf?`<a class="link" href="/api/evidence/${e.ref}/pdf?_t=${state.token}" onclick="downloadPdf(event,'${e.ref}')">PDF</a>`:""}</td>
  </tr>`).join("") : "<tr><td colspan='7' class='muted'>No evidence packages yet.</td></tr>";
}

async function downloadPdf(ev, ref) {
  ev.preventDefault();
  const res = await fetch(`/api/evidence/${ref}/pdf`, { headers: { Authorization:`Bearer ${state.token}` }});
  if (!res.ok) return alert("PDF not available");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a"); a.href = url; a.download = `${ref}.pdf`; a.click();
  URL.revokeObjectURL(url);
}

async function viewEvidence(ref) {
  const e = await api(`/api/evidence/${ref}`);
  $("modal-title").textContent = `Evidence ${ref}`;
  const p = e.payload;
  $("modal-content").innerHTML = `
    <p><b>${p.site.name}</b> · ${p.site.water_body} · ${p.violation.severity.toUpperCase()}<br/>
    <span class="muted">${p.standard}</span></p>
    ${p.attribution?`<div class="attrib">🎯 ${p.attribution.industry} (${p.attribution.sector}, ${p.attribution.midc_zone}) — confidence ${Math.round((p.attribution.confidence||0)*100)}%${
        (p.attribution.consent_exceedances&&p.attribution.consent_exceedances.length)?`<br/><span class="muted">Exceeds consent: ${p.attribution.consent_exceedances.map(c=>`${c.label} ${c.value} > ${c.consent_limit}`).join(", ")}</span>`:""}</div>`:""}
    ${ocemsBlock((p.ocems_verification||{}).verdict, p.ocems_verification)}
    <p><b>Integrity:</b><br/><span class="hash">SHA-256: ${e.content_hash}</span><br/><span class="hash">Prev: ${e.prev_hash}</span></p>
    <p><a class="link" href="#" onclick="downloadPdf(event,'${ref}')">⬇ Download court-ready PDF</a>
       &nbsp;·&nbsp; <a class="link" href="#" onclick="issueCertificate(event,'${ref}')">⚖ Issue §65B certificate</a></p>
    <details><summary class="link">View full evidence JSON</summary><pre class="json">${JSON.stringify(p,null,2)}</pre></details>`;
  $("modal").classList.remove("hidden");
}
function closeModal(){ $("modal").classList.add("hidden"); }

async function issueCertificate(ev, ref) {
  ev.preventDefault();
  const res = await fetch(`/api/evidence/${ref}/certificate`, {
    method: "POST", headers: { "Content-Type": "application/json",
      Authorization: `Bearer ${state.token}` }, body: "{}" });
  if (!res.ok) return alert("Issuing a §65B certificate requires MPCB/CPCB/admin role.");
  const blob = await res.blob(); const url = URL.createObjectURL(blob);
  const a = document.createElement("a"); a.href = url; a.download = `${ref}-65B.pdf`; a.click();
  URL.revokeObjectURL(url);
}

/* ------------------------ OCEMS cross-check ----------------------- */
const OCEMS_LABEL = {
  divergent: "⚠ DIVERGENCE — industry OCEMS reports clean (suspected under-reporting)",
  data_gap: "⛔ OCEMS DATA-GAP — unit silent during event (possible disconnection)",
  corroborated: "✓ Corroborated by industry OCEMS",
};
function ocemsBlock(verdict, detail) {
  if (!verdict || verdict === "not_applicable") return "";
  const bad = verdict === "divergent" || verdict === "data_gap";
  const bg = bad ? "#2a1414" : "#10231a", bc = bad ? "#5a2030" : "#1d4a35";
  return `<div class="attrib" style="background:${bg};border-color:${bc}">
    🛰 <b>OCEMS cross-verification:</b> ${OCEMS_LABEL[verdict] || verdict}<br/>
    <span class="muted">${(detail && detail.reason) || ""}</span></div>`;
}

/* ----------------------------- FLEET ----------------------------- */
async function loadFleet() {
  const f = await api("/api/fleet");
  const upl = Object.entries(f.by_uplink || {}).map(([k, v]) => `${k}:${v}`).join(" · ");
  $("fleet-kpis").innerHTML = [
    { v: f.total, l: "Total Devices" },
    { v: f.online, l: "Online", c: "" },
    { v: f.offline, l: "Offline", c: f.offline ? "alarm" : "" },
    { v: upl || "—", l: "Uplinks" },
  ].map((c) => `<div class="kpi ${c.c||""}"><div class="v" style="font-size:${typeof c.v==='string'&&c.v.length>6?'15px':'26px'}">${c.v}</div><div class="l">${c.l}</div></div>`).join("");
  const tb = $("fleet-table").querySelector("tbody");
  const sigBar = (rssi) => {
    if (rssi == null) return "—";
    const q = Math.max(0, Math.min(100, Math.round((rssi + 130) / 0.75)));
    return `${rssi} dBm (${q}%)`;
  };
  const batt = (b) => b == null ? "—" : `${b}%`;
  tb.innerHTML = f.devices.map((d) => `<tr>
    <td><span class="pill ${d.status==='online'?'resolved':(d.status==='offline'?'open':'ack')}">${d.status}</span></td>
    <td class="hash">${d.device_id}</td><td>${d.site||"-"}</td>
    <td>${d.hardware}</td><td>${d.uplink}</td><td>${sigBar(d.rssi)}</td>
    <td>${batt(d.battery)}</td><td>${d.msg_count}</td>
    <td class="muted">${d.last_seen ? d.last_seen.slice(0,19).replace('T',' ') : "never"}</td>
  </tr>`).join("") || "<tr><td colspan='9' class='muted'>No devices provisioned.</td></tr>";
}

/* ----------------------------- REPORTS (MPR) ----------------------------- */
function mprMonthValue() {
  const v = $("mpr-month").value;
  if (v) return v;
  const n = new Date(); return `${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,"0")}`;
}
async function loadMpr() {
  if (!$("mpr-month").value) {
    const n = new Date(); $("mpr-month").value = `${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,"0")}`;
  }
  const d = await api(`/api/reports/mpr?month=${mprMonthValue()}`);
  const t = d.totals;
  const wb = d.water_bodies.map((b)=>`<tr><td>${b.water_body}</td><td>${b.zone}</td>
    <td>${b.priority}</td><td>${b.sites}</td><td>${b.readings.toLocaleString()}</td>
    <td>${b.violations}</td><td>${b.severe}</td><td><span class="pill ${b.worst}">${b.worst}</span></td></tr>`).join("");
  const pol = d.top_polluters.map((p)=>`<tr><td>${p.industry}</td><td>${p.sector}</td>
    <td>${p.midc_zone}</td><td class="hash">${p.consent_no||"—"}</td><td>${p.alerts}</td></tr>`).join("")
    || "<tr><td colspan='5' class='muted'>No attributed violations this period.</td></tr>";
  $("mpr-content").innerHTML = `
    <h3 style="margin:6px 0">${d.title} — ${d.period}</h3>
    <p class="muted">${d.authority} · Submitted to ${d.submitted_to}</p>
    <div class="kpi-row" style="grid-template-columns:repeat(4,1fr)">
      ${[["Readings",t.readings.toLocaleString()],["Anomalies",t.anomalies],["Violations",t.violations],
         ["Severe",t.severe],["Nighttime events",t.nighttime_events],["Alerts",t.alerts],
         ["Evidence sealed",t.evidence_sealed],["Devices online",`${d.fleet.online}/${d.fleet.total}`]]
        .map(([l,v])=>`<div class="kpi"><div class="v" style="font-size:22px">${v}</div><div class="l">${l}</div></div>`).join("")}
    </div>
    <h4>Per-water-body compliance</h4>
    <table class="data-table"><thead><tr><th>Water Body</th><th>Zone</th><th>Priority</th><th>Sites</th><th>Readings</th><th>Viol.</th><th>Severe</th><th>Worst</th></tr></thead><tbody>${wb}</tbody></table>
    <h4 style="margin-top:18px">Attributed polluters (AI fingerprinting)</h4>
    <table class="data-table"><thead><tr><th>Industry</th><th>Sector</th><th>MIDC Zone</th><th>Consent No.</th><th>Alerts</th></tr></thead><tbody>${pol}</tbody></table>`;
}
async function downloadMpr() {
  const res = await fetch(`/api/reports/mpr/pdf?month=${mprMonthValue()}`,
    { headers: { Authorization:`Bearer ${state.token}` }});
  if (!res.ok) return alert("Report PDF requires MPCB/CPCB/admin role.");
  const blob = await res.blob(); const url = URL.createObjectURL(blob);
  const a = document.createElement("a"); a.href = url; a.download = `MPR_${mprMonthValue()}.pdf`; a.click();
  URL.revokeObjectURL(url);
}

/* ----------------------------- AUDIT ----------------------------- */
$("verify-btn").addEventListener("click", async () => {
  $("verify-result").textContent = "Verifying…";
  try {
    const r = await api("/api/audit/verify");
    $("verify-result").innerHTML = r.valid
      ? `<span class="verify-ok">✔ Chain intact — ${r.checked} records verified, no tampering detected.</span>`
      : `<span class="verify-bad">✘ Chain broken at record #${r.broken_at_id} (of ${r.checked}).</span>`;
  } catch (e) { $("verify-result").innerHTML = `<span class="verify-bad">${e.message}</span>`; }
});

/* --------------------------- BOOTSTRAP --------------------------- */
(function boot() {
  const tok = localStorage.getItem("snToken");
  const usr = localStorage.getItem("snUser");
  if (tok && usr) { state.token = tok; state.user = JSON.parse(usr); enterApp(); }
})();
