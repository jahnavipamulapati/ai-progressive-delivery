"use strict";
const REFRESH_MS = 10000;
let selected = null;
let lastSignature = "";

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = response.statusText;
    try { const body = await response.json(); detail = body.detail || detail; } catch (_) { /* not json */ }
    const error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    error.status = response.status;
    throw error;
  }
  const type = response.headers.get("content-type") || "";
  return type.includes("json") ? response.json() : response.text();
}

function when(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso || "") : d.toLocaleString();
}
function pct(x) { return typeof x === "number" ? `${Math.round(x * 1000) / 10}%` : "n/a"; }
function secs(x) { return typeof x === "number" ? `${Math.round(x)} s` : "n/a"; }

function severityPill(sev) {
  return h("span", { class: `pill sev-${sev || "none"}` }, sev || "no diagnosis");
}
function approvalPill(status) {
  const cls = { pending: "warn", approved: "ok", rejected: "bad" }[status] || "info";
  return h("span", { class: `pill ${cls}` }, (status || "unknown").replace("_", " "));
}
function tile(label, value) {
  return h("div", { class: "tile" }, h("div", { class: "k" }, label), h("div", { class: "v" }, value));
}
function kv(rows) {
  const box = h("div", { class: "kv" });
  for (const [k, v] of rows) {
    if (v === null || v === undefined || v === "") continue;
    box.appendChild(h("div", { class: "k" }, k));
    box.appendChild(h("div", { class: "v" }, v));
  }
  return box;
}

async function refreshHealth() {
  const el = document.getElementById("health");
  try {
    await api("/health");
    el.textContent = "agent healthy"; el.className = "pill ok";
  } catch (_) {
    el.textContent = "agent unreachable"; el.className = "pill bad";
  }
}

function renderList(items) {
  const box = document.getElementById("list");
  clear(box);
  if (!items.length) { box.appendChild(h("p", { class: "muted" }, "No incidents yet.")); return; }
  for (const item of items) {
    const name = (item.firing || []).join(", ") || (item.status === "resolved" ? "resolved notice" : "incident");
    box.appendChild(h("button", {
      type: "button",
      class: `row${item.incident_id === selected ? " sel" : ""}`,
      onclick: () => select(item.incident_id),
    },
      h("div", { class: "t" }, h("span", {}, name), severityPill(item.severity)),
      h("div", { class: "m" }, h("span", {}, item.resolvedAt ? `${when(item.receivedAt)} · resolved` : when(item.receivedAt)), approvalPill(item.approval_status)),
    ));
  }
}

function renderAudit(entries) {
  const box = document.getElementById("audit");
  clear(box);
  if (!entries.length) { box.appendChild(h("p", { class: "muted" }, "No audit entries yet.")); return; }
  const table = h("table", {}, h("thead", {}, h("tr", {}, ...["Time", "Event", "Incident", "Details"].map((t) => h("th", {}, t)))));
  const body = h("tbody");
  for (const e of entries.slice().reverse()) {
    const { time, event, incident_id: id, ...rest } = e;
    const details = Object.entries(rest).map(([k, v]) => `${k}=${v}`).join("  ");
    body.appendChild(h("tr", {}, h("td", {}, when(time)), h("td", {}, event), h("td", { class: "mono" }, id ? id.slice(0, 8) : ""), h("td", {}, details)));
  }
  table.appendChild(body);
  box.appendChild(table);
}

function diffBlock(lines) {
  const pre = h("pre", { class: "diff" });
  for (const line of lines || []) {
    const cls = line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
    pre.appendChild(h("div", { class: cls }, line));
  }
  return pre;
}

function renderVerified(pm) {
  const v = pm.verified || {};
  const d = v.durations_seconds || {};
  const out = [h("h3", {}, "Verified facts (measured by collectors)")];
  out.push(h("div", { class: "tiles" },
    tile("Commit to abort", secs(d.commit_to_abort)),
    tile("Abort to alert", secs(d.abort_to_alert)),
    tile("Alert to agent", secs(d.alert_to_agent)),
  ));
  const change = v.change || {};
  if (change.commit) {
    out.push(kv([["Commit", `${change.commit}  "${change.message || ""}"`], ["Rollout revision", change.revision], ["Pod spec changes", (change.pod_spec_changes || []).join(", ")]]));
    out.push(diffBlock(change.git_diff));
  }
  const impact = v.impact || {};
  if (impact.canary_release) {
    out.push(h("h3", {}, "Impact"));
    out.push(kv([
      ["Canary error ratio", pct(impact.canary_error_ratio)],
      ["Stable error ratio", pct(impact.stable_error_ratio)],
      ["Canary traffic share", pct(impact.canary_traffic_share)],
      ["Failed measurements", impact.canary_failed_measurements],
    ]));
  }
  const state = v.state_at_collection || {};
  if (state.rollout_phase) {
    out.push(h("h3", {}, "State when evidence was collected"));
    out.push(kv([["Rollout", `${state.rollout_phase}${state.aborted ? " (aborted)" : ""}`], ["Stable pods ready", state.stable_replicas_ready], ["Argo CD health", state.argocd_health], ["Rollout message", state.rollout_message]]));
  }
  if ((v.timeline || []).length) {
    out.push(h("h3", {}, "Timeline (UTC)"));
    const list = h("ul", { class: "tl" });
    for (const row of v.timeline) list.appendChild(h("li", {}, h("span", { class: "mono" }, row.time), h("span", { class: "muted" }, row.source), h("span", {}, row.event)));
    out.push(list);
  }
  for (const note of pm.notes || []) out.push(h("p", { class: "note" }, note));
  return out;
}

function renderAI(pm, inc) {
  const ai = pm.ai || {};
  const out = [h("h3", {}, "AI diagnosis (model output, checked against evidence but not verified)")];
  if (!ai.summary && !ai.likely_cause) {
    out.push(h("p", { class: "muted" }, `No diagnosis (status: ${inc.ai_status || "unknown"}${inc.ai_http_status ? `, HTTP ${inc.ai_http_status}` : ""}).`));
    return out;
  }
  out.push(kv([["Summary", ai.summary], ["Likely cause", ai.likely_cause], ["Confidence", typeof ai.confidence === "number" ? ai.confidence.toFixed(2) : null], ["Names the verified change", ai.names_the_verified_change === undefined ? null : String(ai.names_the_verified_change)]]));
  if ((ai.evidence || []).length) {
    out.push(h("h3", {}, "Evidence cited by the model"));
    for (const e of ai.evidence) out.push(h("div", { class: "ev" }, h("span", { class: "pill info src" }, e.source), h("span", {}, e.observation), h("span", { class: "muted mono" }, e.evidence_ref)));
  }
  if ((ai.recommended_actions || []).length) {
    out.push(h("h3", {}, "Recommended actions"));
    out.push(h("ul", { class: "plain" }, ai.recommended_actions.map((a) => h("li", {}, a))));
  }
  if ((ai.missing_information || []).length) {
    out.push(h("h3", {}, "Missing information"));
    out.push(h("ul", { class: "plain" }, ai.missing_information.map((a) => h("li", {}, a))));
  }
  return out;
}

function renderApproval(inc) {
  const diagnosis = inc.diagnosis || {};
  const action = (diagnosis.proposed_remediation || {}).action;
  const box = h("div", { class: "approval" });
  box.appendChild(h("div", {}, "Proposed action: ", h("strong", {}, action || "none"), "  ", approvalPill(inc.approval_status)));
  const msg = h("div", { class: "msg", "aria-live": "polite" });
  if (inc.approval_status === "pending" && action) {
    let saved = "";
    try { saved = localStorage.getItem("actor") || ""; } catch (_) { /* storage blocked */ }
    const actor = h("input", { type: "text", maxlength: "100", placeholder: "Your name", "aria-label": "Your name", value: saved });
    const decide = async (decision) => {
      const name = actor.value.trim();
      if (!name) { msg.className = "msg err"; msg.textContent = "Enter your name first. It is written to the audit log."; actor.focus(); return; }
      if (!window.confirm(`${decision === "approve" ? "Approve" : "Reject"} "${action}" as ${name}? This is recorded in the audit log.`)) return;
      try { localStorage.setItem("actor", name); } catch (_) { /* storage blocked */ }
      try {
        await api(`/incidents/${encodeURIComponent(inc.incident_id)}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, actor: name }) });
        msg.className = "msg good"; msg.textContent = `Recorded: ${decision} by ${name}.`;
        await refreshAll(true);
      } catch (e) {
        msg.className = "msg err"; msg.textContent = e.status === 409 ? `Refused: ${e.message}` : `Failed: ${e.message}`;
      }
    };
    box.appendChild(h("div", { class: "actions" }, actor,
      h("button", { type: "button", class: "primary", onclick: () => decide("approve") }, "Approve"),
      h("button", { type: "button", onclick: () => decide("reject") }, "Reject")));
  } else if (inc.approval_status === "not_required") {
    box.appendChild(h("p", { class: "muted" }, "The model proposed no action, so nothing needs approval."));
  }
  box.appendChild(msg);
  return box;
}

function renderPostmortemToggle(id) {
  const pre = h("pre", { hidden: true });
  const button = h("button", { type: "button" }, "Show postmortem (markdown)");
  let loaded = false;
  button.addEventListener("click", async () => {
    if (!loaded) {
      try { pre.textContent = await api(`/incidents/${encodeURIComponent(id)}/postmortem?format=markdown`); loaded = true; } catch (e) { pre.textContent = `Could not load: ${e.message}`; }
    }
    pre.hidden = !pre.hidden;
    button.textContent = pre.hidden ? "Show postmortem (markdown)" : "Hide postmortem";
  });
  const link = h("a", { class: "textlink", href: `/incidents/${encodeURIComponent(id)}/postmortem?format=markdown`, target: "_blank", rel: "noopener" }, "open as text");
  return h("div", { class: "pm" }, button, link, pre);
}

async function renderDetail(id) {
  const box = document.getElementById("detail");
  try {
    const [inc, pm] = await Promise.all([api(`/incidents/${encodeURIComponent(id)}`), api(`/incidents/${encodeURIComponent(id)}/postmortem`)]);
    clear(box);
    const diagnosis = inc.diagnosis || {};
    box.appendChild(h("div", { class: "head" },
      h("div", {}, h("div", { class: "title" }, (inc.firing || []).join(", ") || (inc.status === "resolved" ? "resolved notice" : "incident")), h("div", { class: "muted mono" }, `${inc.incident_id}  ·  received ${when(inc.receivedAt)}${inc.resolvedAt ? `  ·  resolved ${when(inc.resolvedAt)}` : ""}`)),
      h("div", {}, severityPill(diagnosis.severity), " ", h("span", { class: inc.status === "resolved" ? "pill ok" : "pill" }, inc.status || ""))));
    renderVerified(pm).forEach((n) => box.appendChild(n));
    renderAI(pm, inc).forEach((n) => box.appendChild(n));
    box.appendChild(renderApproval(inc));
    box.appendChild(renderPostmortemToggle(inc.incident_id));
  } catch (e) {
    clear(box);
    box.appendChild(h("p", { class: "msg err" }, `Could not load incident: ${e.message}`));
  }
}

function signature(items) {
  return JSON.stringify(items.map((i) => [i.incident_id, i.status, i.approval_status, i.ai_status, i.severity, i.remediation_status]));
}

async function refreshAll(forceDetail) {
  await refreshHealth();
  try {
    const [items, audit] = await Promise.all([api("/incidents/summary"), api("/audit?limit=30")]);
    if (!selected || !items.some((i) => i.incident_id === selected)) {
      const waiting = items.find((i) => i.approval_status === "pending");
      selected = waiting ? waiting.incident_id : items.length ? items[0].incident_id : null;
    }
    renderList(items);
    renderAudit(audit);
    const sig = signature(items);
    if (selected && (forceDetail || sig !== lastSignature)) await renderDetail(selected);
    if (!selected) { clear(document.getElementById("detail")); document.getElementById("detail").appendChild(h("p", { class: "muted" }, "Select an incident.")); }
    lastSignature = sig;
    document.getElementById("updated").textContent = `updated ${new Date().toLocaleTimeString()}`;
  } catch (e) {
    document.getElementById("updated").textContent = `update failed: ${e.message}`;
  }
}

function select(id) {
  selected = id;
  history.replaceState(null, "", `#${id}`);
  lastSignature = "";
  refreshAll(true);
}

document.getElementById("refresh").addEventListener("click", () => refreshAll(true));
if (location.hash.length > 1) selected = decodeURIComponent(location.hash.slice(1));
refreshAll(true);
setInterval(() => refreshAll(false), REFRESH_MS);
