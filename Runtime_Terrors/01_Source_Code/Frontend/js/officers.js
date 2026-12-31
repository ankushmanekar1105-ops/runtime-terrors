/* Role-specific consoles for Senior Officer, Supervisor, and Duty Officer,
 * plus staff invitation onboarding (using existing backend APIs — no backend changes).
 *
 * Backend endpoints used:
 *   POST /api/auth/invitations                  (Senior Officer -> SUPERVISOR, Supervisor -> DUTY_OFFICER)
 *   POST /api/staff/invitations/{id}/resend     (Rotate invite token + extend expiry 24h)
 *   POST /api/staff/invitations/{id}/revoke     (Revoke pending invitation)
 *   POST /api/auth/invitations/accept           (Activate account with token + password + MFA TOTP)
 *   POST /api/staff/{user_id}/disable           (Disable subordinate staff account)
 *   GET  /api/officer/tickets                   (Scoped queue)
 *   GET  /api/officer/connectivity-overview     (Silent citizens & escalations summary)
 *   POST /api/system/check-followups            (Reminder sweep)
 *   GET  /api/officer/escalations               (Reviewer hand-off loop queue)
 */
(() => {
  "use strict";

  const INVITE_STORE_PREFIX = "sukrut_staff_invites_v1:";

  function staffRoleOf(u) {
    const r = u?.role || "";
    return r === "OFFICER" ? "DUTY_OFFICER" : r;
  }

  function roleDisplayName(role) {
    return ({
      SENIOR_OFFICER: "Senior Officer",
      SUPERVISOR: "Supervisor",
      DUTY_OFFICER: "Duty Officer",
      POLICY_ADMIN: "Policy Admin",
      CITIZEN: "Citizen"
    })[role] || role || "Officer";
  }

  function roleScopeSummary(u) {
    const r = staffRoleOf(u);
    const dist = u?.district || "Nanded";
    const dept = u?.department_id ? getDepartmentPostLabel(u.department_id) : "All departments";
    const tal = u?.taluka || dist;
    if (r === "SENIOR_OFFICER") return `District-wide (${dist}) · All departments & talukas`;
    if (r === "SUPERVISOR") return `Global Supervisor (${dist}) · All departments & talukas`;
    return `${dept} · ${tal} taluka (${dist} district)`;
  }

  function makeUuidV4() {
    if (window.crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    const bytes = new Uint8Array(16);
    if (window.crypto && typeof crypto.getRandomValues === "function") {
      crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  function generateBase32Secret(length = 32) {
    const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    const bytes = new Uint8Array(length);
    if (window.crypto && typeof crypto.getRandomValues === "function") {
      crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < length; i++) bytes[i] = Math.floor(Math.random() * 256);
    }
    return [...bytes].map(b => alphabet[b % alphabet.length]).join("");
  }

  function deptOptionsNoAll(selected = "") {
    return `<option value="">Select department</option>` + DEPARTMENT_POSTS
      .filter(d => d.department_id !== "ALL")
      .map(d => `<option value="${esc(d.department_id)}" ${d.department_id === selected ? "selected" : ""}>${esc(d.department_id)} — ${esc(d.department_name)}</option>`)
      .join("");
  }

  function talukaOptions(selected = "") {
    return `<option value="">Select taluka</option>` + TALUKAS
      .map(t => `<option value="${esc(t)}" ${t === selected ? "selected" : ""}>${esc(t)}</option>`)
      .join("");
  }

  function inviteStoreKey(inviterEmail) {
    return INVITE_STORE_PREFIX + String(inviterEmail || "unknown").toLowerCase();
  }

  function readLocalInvites(inviterEmail) {
    try {
      const raw = localStorage.getItem(inviteStoreKey(inviterEmail));
      const arr = JSON.parse(raw || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch {
      return [];
    }
  }

  function saveLocalInvites(inviterEmail, items) {
    try {
      localStorage.setItem(inviteStoreKey(inviterEmail), JSON.stringify(items));
    } catch {
      // Ignore storage quota errors
    }
  }

  function copyText(text, okMsg = "Copied to clipboard.") {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toast(okMsg)).catch(() => {
        window.prompt("Copy this text:", text);
      });
    } else {
      window.prompt("Copy this text:", text);
    }
  }

  function isOverdue(t) {
    if (done(t) || !t.sla_deadline) return false;
    return Date.parse(t.sla_deadline) < Date.now();
  }

  function computeStats(tickets) {
    const total = tickets.length;
    const open = tickets.filter(t => t.status === "OPEN").length;
    const inProgress = tickets.filter(t => t.status === "IN_PROGRESS").length;
    const humanReview = tickets.filter(t => t.status === "HUMAN_REVIEW").length;
    const resolved = tickets.filter(done).length;
    const overdue = tickets.filter(isOverdue).length;
    const awaiting = tickets.filter(t => Boolean(t.awaiting_citizen_reply)).length;
    const attention = tickets.filter(t => Boolean(t.needs_human_attention) || t.status === "HUMAN_REVIEW").length;
    const critical = tickets.filter(t => !done(t) && ["CRITICAL", "HIGH"].includes(t.priority)).length;
    return { total, open, inProgress, humanReview, resolved, overdue, awaiting, attention, critical };
  }

  function renderIdentityHero(u, subtitle, actionsHtml = "") {
    const r = staffRoleOf(u);
    const deptText = u?.department_id ? getDepartmentPostLabel(u.department_id) : "All Departments";
    const talText = u?.taluka || u?.district || "Nanded";
    const distText = u?.district || "Nanded";
    return `<section class="off-hero">
      <div class="off-hero-main">
        <div class="row" style="gap:.5rem;margin-bottom:.35rem">
          <span class="off-badge off-badge-role">${esc(roleDisplayName(r))}</span>
          <span class="pa-chip">${esc(distText)}</span>
          ${r !== "SENIOR_OFFICER" ? `<span class="pa-chip">${esc(talText)}</span>` : `<span class="pa-chip">District-wide</span>`}
          ${r !== "SENIOR_OFFICER" && u?.department_id ? `<span class="pa-chip pa-chip-std">${esc(deptText)}</span>` : ""}
        </div>
        <h1>${esc(u?.name || roleDisplayName(r))}</h1>
        <p class="muted" style="margin:.15rem 0 0">${esc(subtitle)}</p>
        <p class="muted" style="margin:.25rem 0 0;font-size:.84rem"><b>Email:</b> ${esc(u?.identifier || "—")} · <b>Scope:</b> ${esc(roleScopeSummary(u))}</p>
      </div>
      ${actionsHtml ? `<div class="off-actions">${actionsHtml}</div>` : ""}
    </section>`;
  }

  function renderKpiStrip(tickets, extraCards = []) {
    const s = computeStats(tickets);
    const cards = [
      { value: s.total, label: "Total Complaints", cls: "" },
      { value: s.open, label: "Open", cls: "" },
      { value: s.inProgress, label: "In Progress", cls: "off-num-brand" },
      { value: s.overdue, label: "Overdue (SLA)", cls: s.overdue ? "CRITICAL" : "" },
      { value: s.critical, label: "Critical / High", cls: s.critical ? "HIGH" : "" },
      { value: s.attention, label: "Needs Attention", cls: s.attention ? "MEDIUM" : "" },
      { value: s.awaiting, label: "Awaiting Reply", cls: s.awaiting ? "MEDIUM" : "" },
      { value: s.resolved, label: "Resolved / Closed", cls: "LOW" },
      ...extraCards
    ];
    return `<div class="off-kpi-grid">${cards.map(c =>
      `<div class="conn-stat"><b class="${esc(c.cls)}">${esc(c.value)}</b><span>${esc(c.label)}</span></div>`
    ).join("")}</div>`;
  }

  function renderBreakdownTable(title, tickets, keyFn, emptyText) {
    const map = new Map();
    tickets.forEach(t => {
      const k = keyFn(t) || "Unspecified";
      if (!map.has(k)) map.set(k, { key: k, total: 0, open: 0, progress: 0, overdue: 0, attention: 0, resolved: 0 });
      const row = map.get(k);
      row.total++;
      if (t.status === "OPEN") row.open++;
      if (t.status === "IN_PROGRESS") row.progress++;
      if (isOverdue(t)) row.overdue++;
      if (t.needs_human_attention || t.status === "HUMAN_REVIEW") row.attention++;
      if (done(t)) row.resolved++;
    });
    const rows = [...map.values()].sort((a, b) => (b.overdue - a.overdue) || (b.total - a.total));
    if (!rows.length) {
      return `<section class="panel"><h2 style="font-size:1.15rem">${esc(title)}</h2><p class="pa-empty">${esc(emptyText)}</p></section>`;
    }
    return `<section class="panel">
      <h2 style="font-size:1.15rem;margin-bottom:.4rem">${esc(title)}</h2>
      <div class="pa-table-wrap" style="margin:.4rem 0 0">
        <table class="pa-table">
          <thead><tr><th>Unit</th><th>Total</th><th>Open</th><th>In Progress</th><th>Overdue</th><th>Attention</th><th>Resolved</th></tr></thead>
          <tbody>${rows.map(r => `<tr>
            <td><b>${esc(r.key)}</b></td>
            <td class="pa-num">${r.total}</td>
            <td class="pa-num">${r.open}</td>
            <td class="pa-num">${r.progress}</td>
            <td class="pa-num ${r.overdue ? "CRITICAL" : ""}">${r.overdue ? `<b>${r.overdue}</b>` : 0}</td>
            <td class="pa-num ${r.attention ? "MEDIUM" : ""}">${r.attention}</td>
            <td class="pa-num LOW">${r.resolved}</td>
          </tr>`).join("")}</tbody>
        </table>
      </div>
    </section>`;
  }

  function renderConnectivityBox(ovBox, onAfterSweep) {
    if (!ovBox) return;
    load(ovBox, async () => {
      const ov = await api.connectivityOverview();
      if (!ovBox.isConnected) return;
      const c = ov.counts || {};
      ovBox.innerHTML = `<div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.35rem">
          <h3 style="margin:0">Silent Citizens &amp; Urgent Escalations</h3>
          <div class="row">
            <select id="offSweepHours" style="width:auto;margin:0;min-height:36px;padding:.3rem .6rem">
              <option value="0">Current time</option>
              <option value="24">Simulate +24h</option>
              <option value="48">Simulate +48h</option>
              <option value="72">Simulate +72h</option>
              <option value="96">Simulate +96h</option>
              <option value="120">Simulate +120h</option>
              <option value="168">Simulate +168h (7d)</option>
            </select>
            <button type="button" class="ghost" id="offRunSweep" style="padding:.35rem .85rem;min-height:36px">Run reminder sweep</button>
          </div>
        </div>
        <div class="conn-grid">
          <div class="conn-stat"><b class="${c.needs_human_attention ? "HIGH" : ""}">${esc(c.needs_human_attention ?? 0)}</b><span>Needs human attention</span></div>
          <div class="conn-stat"><b class="${c.awaiting_citizen_response ? "MEDIUM" : ""}">${esc(c.awaiting_citizen_response ?? 0)}</b><span>Awaiting citizen reply</span></div>
          <div class="conn-stat"><b>${esc(c.no_citizen_response ?? 0)}</b><span>No citizen response</span></div>
          <div class="conn-stat"><b class="${c.overdue ? "CRITICAL" : ""}">${esc(c.overdue ?? 0)}</b><span>Overdue</span></div>
          <div class="conn-stat"><b>${esc(c.total_reminders_sent ?? 0)}</b><span>Reminders sent</span></div>
        </div>`;
      $("#offRunSweep", ovBox).onclick = e => busy(e.target, async () => {
        const hrs = Number($("#offSweepHours", ovBox).value || 0);
        const res = await api.checkFollowups(hrs);
        const escIds = Array.isArray(res.escalated_tickets) && res.escalated_tickets.length
          ? ` — Escalated: ${res.escalated_tickets.slice(0, 5).join(", ")}${res.escalated_tickets.length > 5 ? ` (+${res.escalated_tickets.length - 5} more)` : ""}`
          : "";
        toast(`Sweep complete (+${hrs}h): ${res.reminders_sent_count} reminder(s), ${res.escalated_count} escalation(s)${escIds}.`);
        if (onAfterSweep) onAfterSweep();
      });
    });
  }

  function renderEscalationAlert(box, onViewAll) {
    if (!box) return;
    api.escalations().then(res => {
      if (!box.isConnected) return;
      const openEsc = (res.escalations || []).filter(e => e.status === "OPEN");
      if (!openEsc.length) {
        box.innerHTML = "";
        return;
      }
      box.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div>
            <strong>${openEsc.length} Open Hand-off Loop Escalation(s)</strong>
            <div style="font-size:.86rem;margin-top:.2rem">Cases transferred repeatedly require reviewer assignment or override.</div>
          </div>
          ${onViewAll ? `<button type="button" class="ghost" id="offViewEscBtn" style="min-height:36px;padding:.35rem .85rem;border-color:#d98c85;color:#7a1c14">Open Tasks &amp; Loops</button>` : ""}
        </div>
      </div>`;
      const btn = $("#offViewEscBtn", box);
      if (btn && onViewAll) btn.onclick = onViewAll;
    }).catch(() => {
      if (box.isConnected) box.innerHTML = "";
    });
  }

  function renderComplaintsExplorer(container, { title, subtitle, showDeptFilter, showTalukaFilter }) {
    const options = list => list.map(v => `<option value="${esc(v)}">${label(v)}</option>`).join("");
    container.innerHTML = `
      <div class="row" style="justify-content:space-between;align-items:end;margin-bottom:.75rem">
        <div>
          <h1 style="margin-bottom:.25rem">${esc(title)}</h1>
          <p class="muted" style="margin:0">${esc(subtitle)}</p>
        </div>
        <button type="button" class="ghost" id="offRefreshQueue" style="min-height:38px;padding:.35rem .9rem">Refresh</button>
      </div>
      <div id="off-q-kpi"></div>
      <section class="panel" style="margin:1rem 0">
        <div class="row">
          <label>Search<input id="offSearch" type="search" placeholder="ID, summary, citizen, locality or dept"></label>
          <label>Status<select id="offStatus"><option value="">All</option>${options(["OPEN", "IN_PROGRESS", "HUMAN_REVIEW", "RESOLVED", "CLOSED"])}</select></label>
          <label>Priority<select id="offPriority"><option value="">All</option>${options(["CRITICAL", "HIGH", "MEDIUM", "LOW"])}</select></label>
          ${showDeptFilter ? `<label>Department<select id="offDept"><option value="">All departments</option></select></label>` : ""}
          ${showTalukaFilter ? `<label>Taluka<select id="offTaluka"><option value="">All talukas</option>${talukaOptions("").replace('<option value="">Select taluka</option>', "")}</select></label>` : ""}
          <label>Attention<select id="offAttention">
            <option value="">All</option>
            <option value="urgent">Needs human attention</option>
            <option value="awaiting">Awaiting citizen reply</option>
            <option value="silent">No citizen response</option>
            <option value="overdue">Overdue (SLA)</option>
          </select></label>
        </div>
        <div class="row" style="justify-content:space-between;align-items:center;margin-top:.2rem">
          <span class="muted" id="offMatchCount" style="font-size:.86rem"></span>
          <button type="button" class="link" id="offClearFilters" style="font-size:.86rem">Reset filters</button>
        </div>
      </section>
      <div id="off-q-list"></div>`;

    const listBox = $("#off-q-list", container);
    const kpiBox = $("#off-q-kpi", container);
    const matchCount = $("#offMatchCount", container);
    let tickets = [];

    const applyFilter = () => {
      const q = ($("#offSearch", container)?.value || "").trim().toLowerCase();
      const s = $("#offStatus", container)?.value || "";
      const p = $("#offPriority", container)?.value || "";
      const d = $("#offDept", container)?.value || "";
      const tal = $("#offTaluka", container)?.value || "";
      const a = $("#offAttention", container)?.value || "";

      const filtered = tickets.filter(t => {
        if (s && t.status !== s) return false;
        if (p && t.priority !== p) return false;
        if (d && t.department !== d) return false;
        if (tal && String(t.taluka || "").toLowerCase() !== tal.toLowerCase()) return false;
        if (a === "urgent" && !t.needs_human_attention && t.status !== "HUMAN_REVIEW") return false;
        if (a === "awaiting" && !t.awaiting_citizen_reply) return false;
        if (a === "silent" && (!t.awaiting_citizen_reply || t.last_citizen_response_at)) return false;
        if (a === "overdue" && !isOverdue(t)) return false;
        if (!q) return true;
        return `${t.grievance_id} ${t.summary} ${t.department} ${t.taluka} ${t.locality} ${t.citizen_name} ${t.citizen_mobile}`.toLowerCase().includes(q);
      });
      if (matchCount) matchCount.textContent = `Showing ${filtered.length} of ${tickets.length} complaint(s)`;
      drawList(listBox, filtered, "No complaints match your current filters.");
    };

    const loadTickets = () => load(listBox, async () => {
      const data = await api.queue();
      tickets = data.tickets || [];
      if (kpiBox.isConnected) kpiBox.innerHTML = renderKpiStrip(tickets);
      const deptSel = $("#offDept", container);
      if (deptSel) {
        const prev = deptSel.value;
        const uniqueDepts = [...new Set(tickets.map(t => t.department).filter(Boolean))].sort();
        deptSel.innerHTML = `<option value="">All departments</option>` + uniqueDepts.map(dn =>
          `<option value="${esc(dn)}" ${dn === prev ? "selected" : ""}>${esc(dn)}</option>`
        ).join("");
      }
      applyFilter();
    });

    $("#offRefreshQueue", container).onclick = loadTickets;
    $("#offClearFilters", container).onclick = () => {
      ["#offSearch", "#offStatus", "#offPriority", "#offDept", "#offTaluka", "#offAttention"].forEach(sel => {
        const el = $(sel, container);
        if (el) el.value = "";
      });
      applyFilter();
    };
    ["#offSearch", "#offStatus", "#offPriority", "#offDept", "#offTaluka", "#offAttention"].forEach(sel => {
      const el = $(sel, container);
      if (el) el.addEventListener("input", applyFilter);
    });
    loadTickets();
  }

  /* Staff Invitation & Profile Management Console
   * Senior Officer -> manages SUPERVISOR invitations
   * Supervisor     -> manages DUTY_OFFICER invitations
   */
  function renderStaffInviteManager(targetRole) {
    const u = session.user || {};
    const isSupervisorTarget = targetRole === "SUPERVISOR";
    const targetLabel = isSupervisorTarget ? "Global Supervisor" : "Duty Officer";
    const targetLabelPlural = isSupervisorTarget ? "Global Supervisor" : "Duty Officers";
    const dist = u.district || "Nanded";
    const lockedDept = "";
    const lockedTaluka = "";
    const scopeWarning = false;
    const inviterEmail = u.identifier || "";

    const savedOriginKey = "sukrut_invite_frontend_origin";
    const isFileProto = location.protocol === "file:" || location.origin === "null";
    const defaultOrigin = isFileProto
      ? "http://127.0.0.1:5500"
      : `${location.origin}${location.pathname}`.replace(/\/+$/, "");
    const storedOrigin = (localStorage.getItem(savedOriginKey) || "").trim().replace(/\/+$/, "");
    const initialOrigin = (storedOrigin && /^https?:\/\//i.test(storedOrigin)) ? storedOrigin : defaultOrigin;
    const isLocalHost = isFileProto || ["localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"].includes(location.hostname);

    const buildAcceptUrl = (base, tokenPart = "") => {
      const cleaned = String(base || defaultOrigin).trim().replace(/\/+$/, "");
      const sep = /\.html?$/i.test(cleaned) ? "" : "/";
      const rolePart = tokenPart ? `&role=${encodeURIComponent(targetRole)}` : `?role=${encodeURIComponent(targetRole)}`;
      return `${cleaned}${sep}#accept-invite${tokenPart ? `?token=${tokenPart}${rolePart}` : rolePart}`;
    };

    const getShareOrigin = () => {
      const el = $("#inviteShareOrigin");
      const raw = (el ? el.value : initialOrigin).trim().replace(/\/+$/, "");
      return /^https?:\/\//i.test(raw) ? raw : defaultOrigin;
    };

    const showShareCard = (res, record) => {
      const tokenMatch = String(res.activation_url || "").match(/[?&]token=([^&#]+)/);
      const activationUrl = tokenMatch
        ? buildAcceptUrl(getShareOrigin(), tokenMatch[1])
        : (res.activation_url || buildAcceptUrl(getShareOrigin()));
      const waDigits = String(record.phone || "").replace(/\D/g, "");
      const waNum = waDigits.length === 10 ? "91" + waDigits : waDigits;
      const summary = res.message_text
        ? res.message_text.replace(/https?:\/\/\S+#accept-invite\S*/i, activationUrl)
        : buildHandoffText(record, activationUrl);
      const waUrl = `https://wa.me/${waNum}?text=${encodeURIComponent(summary)}`;
      const mailUrl = `mailto:${encodeURIComponent(record.contact)}?subject=${encodeURIComponent(`Sukrut Portal — ${targetLabel} Invitation`)}&body=${encodeURIComponent(summary)}`;
      const localWarn = isFileProto
        ? `<div class="conn-banner" style="margin:.5rem 0"><strong>Important:</strong> You opened <code>index.html</code> as a local file (<code>file://</code>). Use <b>http://127.0.0.1:5500</b> in your browser (or your deployed public URL) so activation links work properly.</div>`
        : /127\.0\.0\.1|localhost/.test(activationUrl)
          ? `<div class="conn-banner" style="margin:.5rem 0"><strong>Heads up:</strong> This link uses <code>localhost / 127.0.0.1</code> — it will only open on <b>this computer</b>. To open it on a phone via WhatsApp, paste your deployed website URL (or same-Wi-Fi LAN URL) into <b>Shareable Portal URL</b> above, then click <b>Resend</b>.</div>`
          : "";
      const openHereHref = tokenMatch
        ? `#accept-invite?token=${tokenMatch[1]}&role=${encodeURIComponent(targetRole)}`
        : `#accept-invite?role=${encodeURIComponent(targetRole)}`;
      $("#staffInviteResult").innerHTML = `<div class="conn-banner ok">
        <strong>Invitation Ready: <code>${esc(res.invitation_id)}</code></strong>
        <p style="margin:.3rem 0 .45rem;font-size:.88rem">
          ${esc(record.full_name)} (<code>${esc(record.contact)}</code>) invited as <b>${esc(res.target_role)}</b> for
          ${esc(res.department_id ? getDepartmentPostLabel(res.department_id) : "—")}, ${esc(res.taluka)}.
          Valid until ${esc(date(res.expires_at))}.
        </p>
        ${res.email_note ? `<p class="muted" style="font-size:.82rem;margin:.1rem 0 .5rem">${esc(res.email_note)}</p>` : ""}
        <div class="box" style="font-size:.8rem;margin:.45rem 0;word-break:break-all"><b>One-click Activation Link (includes token):</b><br>${esc(activationUrl)}</div>
        ${localWarn}
        <div class="row" style="gap:.4rem">
          <button type="button" class="ghost off-sm-btn" id="copyLatestLink">Copy Activation Link</button>
          <button type="button" class="ghost off-sm-btn" id="copyLatestInv">Copy Full Message</button>
          <a class="off-btn-link off-sm-btn" href="${esc(waUrl)}" target="_blank" rel="noopener">Share on WhatsApp</a>
          <a class="off-btn-link off-sm-btn" href="${esc(mailUrl)}">Open Email app</a>
          <a class="off-btn-link off-btn-ghost off-sm-btn" href="${esc(openHereHref)}">Open Here</a>
        </div>
      </div>`;
      $("#copyLatestLink").onclick = () => copyText(activationUrl, "Activation link copied.");
      $("#copyLatestInv").onclick = () => copyText(summary, "Full invitation message copied.");
    };

    app.innerHTML = `
      <div class="row" style="justify-content:space-between;align-items:end;margin-bottom:.75rem">
        <div>
          <h1 style="margin-bottom:.25rem">Manage ${esc(targetLabelPlural)}</h1>
          <p class="muted" style="margin:0">Onboard ${esc(targetLabel.toLowerCase())} profiles, share one-click WhatsApp/Email activation links, rotate tokens, or deactivate accounts.</p>
        </div>
        <a href="#accept-invite" class="off-btn-link">Open Invitation Activation Page</a>
      </div>

      <div class="off-notice">
        <strong>One-click ${esc(targetLabel)} onboarding (3 simple steps)</strong>
        <p style="margin:.35rem 0 0;font-size:.9rem">
          1) Fill the form below and click <b>Send ${esc(targetLabel)} Invitation</b>.
          2) Click <b>Share on WhatsApp</b> or <b>Copy Activation Link</b> — the link automatically includes the one-time token (valid 24 hours).
          3) The ${esc(targetLabel)} taps the link, sets their password (10+ chars)${isSupervisorTarget ? " + 6-digit MFA code" : ""}, and signs in on the Officer tab.
        </p>
        <div class="row" style="margin-top:.65rem;align-items:end">
          <label style="margin:0;flex:1;min-width:260px">Shareable Portal URL (used inside WhatsApp/Email links)
            <input id="inviteShareOrigin" value="${esc(initialOrigin)}" placeholder="https://your-site.github.io/runtime-terrors/frontend">
          </label>
        </div>
        ${isLocalHost ? `<p class="muted" style="font-size:.82rem;margin:.35rem 0 0">You are currently viewing this portal on <code>${esc(location.hostname)}</code> (local only). Links with <code>127.0.0.1</code> only work on this PC — enter your deployed public URL above before sharing on WhatsApp to another phone.</p>` : ""}
      </div>

      ${scopeWarning ? `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14">
        <strong>Assigned department or taluka missing on your Supervisor profile.</strong>
        The backend requires a Supervisor to have both <code>department_id</code> and <code>taluka</code> assigned before inviting Duty Officers.
      </div>` : ""}

      <div class="off-split">
        <section class="panel">
          <h2>Create ${esc(targetLabel)} Profile / Invitation</h2>
          <p class="muted" style="font-size:.9rem">Fill in the officer's profile details. Official email, district, department, and taluka are sent to the backend to issue the invitation.</p>
          <form id="staffInviteForm">
            <div class="row">
              <label>Full name<input name="full_name" required placeholder="e.g. Rajesh Patil" autocomplete="off"></label>
              <label>Official email (login ID)<input name="contact" type="email" required placeholder="e.g. name@nanded.gov.in" autocomplete="off"></label>
            </div>
            <div class="row">
              <label>Phone / WhatsApp number<input name="phone" inputmode="tel" maxlength="20" placeholder="e.g. 9876543210"></label>
              <label>${isSupervisorTarget ? "Employee / Service ID" : "Badge / Employee ID"}<input name="employee_id" placeholder="e.g. ${isSupervisorTarget ? "SUP-D001-01" : "DO-D001-04"}"></label>
            </div>
            <div class="row">
              <label>Designation / Post title<input name="designation" required value="${isSupervisorTarget ? "Department Supervisor" : "Field Duty Officer"}"></label>
              <label>District<input name="district" value="${esc(dist)}" readonly></label>
            </div>
            <div class="row">
              ${isSupervisorTarget
                ? `<div class="conn-banner ok" style="width:100%;margin:.25rem 0">
                     <strong>Global Supervisor Role (All Departments)</strong> — Department is <b>not required</b> and is cleared automatically. Only <b>one active Global Supervisor</b> is allowed across the portal.
                     <input type="hidden" name="department_id" value="">
                     <input type="hidden" name="taluka" value="${esc(dist)}">
                   </div>`
                : `<label>Assigned department (required)<select name="department_id" required>${deptOptionsNoAll("")}</select></label>
                   <label>Assigned taluka<select name="taluka" required>${talukaOptions("Nanded")}</select></label>`}
            </div>
            <div class="row">
              <label>${isSupervisorTarget ? "Office / Wing" : "Assigned Ward / Beat"}<input name="office_beat" placeholder="e.g. ${isSupervisorTarget ? "Collectorate Annex, Room 204" : "Ward 4 & Bus Stand Zone"}"></label>
              <label>Shift / Duty Hours<input name="shift" placeholder="e.g. 10:00 AM – 6:00 PM"></label>
            </div>
            <label>Joining / handover notes<textarea name="notes" style="min-height:80px" placeholder="Responsibilities, escalation instructions, or reporting contact"></textarea></label>
            <div class="draft-bar" style="margin:.25rem 0 .85rem">
              <span>Idempotency Key: <code id="invIdemDisplay" class="off-mono"></code></span>
              <button type="button" class="link" id="invNewIdem">Generate new key</button>
            </div>
            <button type="submit" ${scopeWarning ? "disabled" : ""}>Send ${esc(targetLabel)} Invitation</button>
          </form>
          <div id="staffInviteResult" style="margin-top:1rem"></div>
        </section>

        <section class="panel">
          <h2>Deactivate ${esc(targetLabel)} Account</h2>
          <p class="muted" style="font-size:.9rem">Revoke access immediately and reassign open tickets so no grievance is orphaned (calls <code>POST /api/staff/{user_id}/disable</code>).</p>
          <form id="staffDisableForm">
            <label>${esc(targetLabel)} User ID (numeric)<input name="user_id" inputmode="numeric" pattern="\\d+" required placeholder="e.g. 42"></label>
            <label>Replacement Staff User ID (optional)<input name="reassign_to_user_id" inputmode="numeric" pattern="\\d*" placeholder="Leave blank to route to Senior Escalation Queue"></label>
            <label>Reason for deactivation<textarea name="reason" required minlength="3" style="min-height:80px" placeholder="e.g. Transferred to another taluka / role change"></textarea></label>
            <button type="submit" class="ghost" style="color:var(--bad);border-color:#e3b3ae">Deactivate Account</button>
          </form>
          <div id="staffDisableResult" style="margin-top:1rem"></div>
        </section>
      </div>

      <section class="panel" style="margin-top:1.25rem">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.5rem">
          <h2 style="margin:0">Active ${esc(targetLabelPlural)} (Accepted)</h2>
          <div class="row" style="gap:.5rem;align-items:center">
            <span class="muted" id="offCountBadge" style="font-size:.86rem"></span>
            <button type="button" class="ghost off-sm-btn" id="refreshStaffLive">Refresh</button>
          </div>
        </div>
        <div id="staffActiveList"><p class="muted">Loading active ${esc(targetLabelPlural.toLowerCase())}…</p></div>
      </section>

      <section class="panel" style="margin-top:1.25rem">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.5rem">
          <h2 style="margin:0">Invitations Tracker (Live Status)</h2>
          <span class="muted" id="invCountBadge" style="font-size:.86rem"></span>
        </div>
        <div id="staffInviteList"><p class="muted">Loading invitations…</p></div>
      </section>`;

    let currentIdem = makeUuidV4();
    const idemDisplay = $("#invIdemDisplay");
    const syncIdem = () => { idemDisplay.textContent = currentIdem; };
    syncIdem();
    $("#invNewIdem").onclick = () => { currentIdem = makeUuidV4(); syncIdem(); };

    const shareOriginEl = $("#inviteShareOrigin");
    if (shareOriginEl) {
      shareOriginEl.addEventListener("change", () => {
        try { localStorage.setItem(savedOriginKey, shareOriginEl.value.trim().replace(/\/$/, "")); } catch {}
      });
    }

    const buildHandoffText = (rec, activationUrl = buildAcceptUrl(getShareOrigin())) => [
      `Sukrut Grievance Portal — ${roleDisplayName(rec.target_role)} Invitation`,
      `Name: ${rec.full_name}`,
      `Official Email (Login ID): ${rec.contact}`,
      `Role: ${roleDisplayName(rec.target_role)} (${rec.target_role})`,
      `Designation: ${rec.designation || roleDisplayName(rec.target_role)}`,
      rec.employee_id ? `Employee ID: ${rec.employee_id}` : null,
      `District: ${rec.district}`,
      `Department: ${rec.department_id ? getDepartmentPostLabel(rec.department_id) : "—"}`,
      `Taluka: ${rec.taluka}`,
      rec.office_beat ? `${rec.target_role === "SUPERVISOR" ? "Office" : "Ward/Beat"}: ${rec.office_beat}` : null,
      rec.shift ? `Shift: ${rec.shift}` : null,
      `Invitation ID: ${rec.invitation_id}`,
      `Expires: ${date(rec.expires_at)}`,
      ``,
      `Tap to activate your account (valid for 24 hours):`,
      activationUrl,
      ``,
      rec.target_role === "DUTY_OFFICER"
        ? `Set your password (min 10 characters) — no MFA code required.`
        : `Set your password (min 10 characters) and link your 6-digit authenticator app (MFA).`
    ].filter(x => x !== null).join("\n");

    const drawInvites = async () => {
      const activeBox = $("#staffActiveList");
      const box = $("#staffInviteList");
      const localMap = new Map(readLocalInvites(inviterEmail).filter(x => x.target_role === targetRole).map(x => [x.invitation_id, x]));
      let serverData = null;
      try {
        serverData = await api.listStaffInvitations();
      } catch (e) {
        if (activeBox.isConnected) activeBox.innerHTML = `<p class="muted">${esc(e.message)}</p>`;
      }
      if (!box.isConnected) return;

      // 1) Active / Accepted Officers table (live from backend DB)
      const officers = serverData?.officers || [];
      $("#offCountBadge").textContent = `${officers.length} officer(s)`;
      if (activeBox.isConnected) {
        if (!officers.length) {
          activeBox.innerHTML = `<p class="pa-empty">No ${esc(targetLabelPlural.toLowerCase())} have accepted an invitation yet.</p>`;
        } else {
          activeBox.innerHTML = `<div class="pa-table-wrap"><table class="pa-table">
            <thead><tr><th>User ID</th><th>Officer</th><th>Scope</th><th>Status</th><th>MFA</th><th>Joined</th></tr></thead>
            <tbody>${officers.map(o => `<tr>
              <td><code>#${esc(o.user_id)}</code></td>
              <td><b>${esc(o.name)}</b><br><span class="muted" style="font-size:.84rem">${esc(o.email || "—")}</span></td>
              <td>${esc(o.department_id ? getDepartmentPostLabel(o.department_id) : "All Departments")}<br><span class="muted" style="font-size:.82rem">${esc(o.taluka || "—")}, ${esc(o.district || dist)}</span></td>
              <td><span class="pa-chip ${o.is_active ? "pa-chip-add" : "pa-chip-rem"}">${o.is_active ? "ACTIVE" : "DISABLED"}</span></td>
              <td><span class="pa-chip ${o.mfa_enabled ? "pa-chip-std" : "pa-chip-chg"}">${targetRole === "DUTY_OFFICER" ? "Not required" : (o.mfa_enabled ? "MFA ON" : "MFA OFF")}</span></td>
              <td class="pa-num">${esc(date(o.created_at))}</td>
            </tr>`).join("")}</tbody>
          </table></div>`;
        }
      }

      // 2) Live invitations merged with any extra browser metadata (designation, phone, notes)
      const mergedList = serverData?.invitations
        ? serverData.invitations.map(sInv => {
            const loc = localMap.get(sInv.invitation_id) || {};
            return {
              ...loc,
              invitation_id: sInv.invitation_id,
              target_role: sInv.target_role,
              full_name: loc.full_name || sInv.email,
              contact: sInv.email,
              district: sInv.district,
              department_id: sInv.department_id,
              taluka: sInv.taluka,
              status: sInv.status,
              expires_at: sInv.expires_at,
              accepted_at: sInv.accepted_at,
              accepted_user_id: sInv.accepted_user_id,
              created_at: sInv.created_at || loc.created_at
            };
          })
        : [...localMap.values()];

      $("#invCountBadge").textContent = `${mergedList.length} record(s)`;
      if (!mergedList.length) {
        box.innerHTML = `<p class="pa-empty">No ${esc(targetLabel.toLowerCase())} invitations created yet.</p>`;
        return;
      }
      box.innerHTML = `<div class="pa-table-wrap"><table class="pa-table">
        <thead><tr><th>Invitation ID</th><th>Officer Profile</th><th>Scope</th><th>Status</th><th>Expires / Accepted</th><th>Actions</th></tr></thead>
        <tbody>${mergedList.map(rec => {
          const effStatus = rec.status === "PENDING" && rec.expires_at && Date.parse(rec.expires_at) < Date.now() ? "EXPIRED" : rec.status;
          const badgeCls = effStatus === "ACCEPTED" ? "pa-chip-add" : effStatus === "PENDING" ? "pa-chip-chg" : "pa-chip-rem";
          const timeInfo = effStatus === "ACCEPTED"
            ? `<span class="LOW"><b>Accepted</b></span><br><span class="muted" style="font-size:.78rem">${esc(date(rec.accepted_at))}${rec.accepted_user_id ? ` · User #${esc(rec.accepted_user_id)}` : ""}</span>`
            : `${esc(date(rec.expires_at))}`;
          return `<tr>
            <td><code>${esc(rec.invitation_id)}</code><br><span class="muted" style="font-size:.78rem">${esc(date(rec.created_at))}</span></td>
            <td>
              <b>${esc(rec.full_name)}</b>${rec.employee_id ? ` <span class="pa-chip">${esc(rec.employee_id)}</span>` : ""}
              <br><span class="muted" style="font-size:.84rem">${esc(rec.contact)}</span>
              ${rec.designation ? `<br><span class="muted" style="font-size:.8rem">${esc(rec.designation)}${rec.phone ? ` · ${esc(rec.phone)}` : ""}</span>` : ""}
              ${rec.office_beat || rec.shift ? `<br><span class="muted" style="font-size:.78rem">${esc([rec.office_beat, rec.shift].filter(Boolean).join(" · "))}</span>` : ""}
              ${rec.notes ? `<br><span class="muted" style="font-size:.78rem">${esc(rec.notes)}</span>` : ""}
            </td>
            <td>${esc(rec.department_id ? getDepartmentPostLabel(rec.department_id) : "—")}<br><span class="muted" style="font-size:.82rem">${esc(rec.taluka)}, ${esc(rec.district)}</span></td>
            <td><span class="pa-chip ${badgeCls}">${esc(effStatus)}</span></td>
            <td class="pa-num">${timeInfo}</td>
            <td>
              <div class="row" style="gap:.35rem">
                <button type="button" class="ghost off-sm-btn" data-copy-inv="${esc(rec.invitation_id)}">Copy summary</button>
                ${effStatus === "PENDING" ? `<button type="button" class="ghost off-sm-btn" data-resend-inv="${esc(rec.invitation_id)}">Resend</button>
                <button type="button" class="ghost off-sm-btn" style="color:var(--bad)" data-revoke-inv="${esc(rec.invitation_id)}">Revoke</button>` : ""}
              </div>
            </td>
          </tr>`;
        }).join("")}</tbody>
      </table></div>`;

      box.querySelectorAll("[data-copy-inv]").forEach(btn => {
        btn.onclick = () => {
          const rec = mergedList.find(x => x.invitation_id === btn.dataset.copyInv);
          if (rec) copyText(buildHandoffText(rec), "Invitation summary copied.");
        };
      });
      box.querySelectorAll("[data-resend-inv]").forEach(btn => {
        btn.onclick = () => busy(btn, async () => {
          const res = await api.resendStaffInvite(btn.dataset.resendInv);
          const all = readLocalInvites(inviterEmail);
          const idx = all.findIndex(x => x.invitation_id === btn.dataset.resendInv);
          let rec = { invitation_id: res.invitation_id, target_role: res.target_role, full_name: targetLabel, contact: "", phone: "", district: res.district, department_id: res.department_id, taluka: res.taluka };
          if (idx >= 0) {
            all[idx].expires_at = res.expires_at;
            all[idx].status = res.status;
            rec = all[idx];
            saveLocalInvites(inviterEmail, all);
          }
          if (res.activation_url) {
            // Re-point host if the manager configured a custom Shareable Portal URL
            const tokenMatch = res.activation_url.match(/[?&]token=([^&#]+)/);
            if (tokenMatch) {
              res.activation_url = buildAcceptUrl(getShareOrigin(), tokenMatch[1]);
              res.message_text = buildHandoffText(rec, res.activation_url);
            }
          }
          showShareCard(res, rec);
          toast(`New activation link ready for ${res.invitation_id}.`);
          drawInvites();
        });
      });
      box.querySelectorAll("[data-revoke-inv]").forEach(btn => {
        btn.onclick = () => {
          const reason = window.prompt("Reason for revoking this invitation:", "Revoked by manager");
          if (!reason || reason.trim().length < 3) return;
          busy(btn, async () => {
            await api.revokeStaffInvite(btn.dataset.revokeInv, reason.trim());
            const all = readLocalInvites(inviterEmail);
            const idx = all.findIndex(x => x.invitation_id === btn.dataset.revokeInv);
            if (idx >= 0) {
              all[idx].status = "REVOKED";
              saveLocalInvites(inviterEmail, all);
            }
            toast(`Invitation ${btn.dataset.revokeInv} revoked.`);
            drawInvites();
          });
        };
      });
    };

    onSubmit($("#staffInviteForm"), async data => {
      const shareOrigin = getShareOrigin();
      const payload = {
        contact: String(data.contact || "").trim().toLowerCase(),
        district: dist,
        department_id: isSupervisorTarget ? null : (String(data.department_id || "").trim() || null),
        taluka: isSupervisorTarget ? dist : (String(data.taluka || "").trim() || dist),
        frontend_origin: shareOrigin
      };
      const res = await api.inviteStaff(payload, currentIdem);
      const record = {
        invitation_id: res.invitation_id,
        target_role: res.target_role,
        full_name: String(data.full_name || "").trim(),
        contact: payload.contact,
        phone: String(data.phone || "").trim(),
        employee_id: String(data.employee_id || "").trim(),
        designation: String(data.designation || "").trim(),
        office_beat: String(data.office_beat || "").trim(),
        shift: String(data.shift || "").trim(),
        notes: String(data.notes || "").trim(),
        district: res.district,
        department_id: res.department_id,
        taluka: res.taluka,
        status: res.status,
        expires_at: res.expires_at,
        created_at: new Date().toISOString()
      };
      const all = readLocalInvites(inviterEmail);
      const existingIdx = all.findIndex(x => x.invitation_id === res.invitation_id);
      if (existingIdx >= 0) all[existingIdx] = record;
      else all.unshift(record);
      saveLocalInvites(inviterEmail, all);

      showShareCard(res, record);

      $("#staffInviteForm").reset();
      $("#staffInviteForm").querySelector("[name=district]").value = dist;
      $("#staffInviteForm").querySelector("[name=designation]").value = isSupervisorTarget ? "Global Supervisor" : "Field Duty Officer";
      currentIdem = makeUuidV4();
      syncIdem();
      drawInvites();
      toast(`${targetLabel} invitation created (${res.invitation_id}).`);
    });

    onSubmit($("#staffDisableForm"), async data => {
      const uid = Number(String(data.user_id || "").trim());
      if (!uid) throw new Error("Please enter a valid numeric User ID.");
      const body = { reason: String(data.reason || "").trim() };
      const repRaw = String(data.reassign_to_user_id || "").trim();
      if (repRaw) body.reassign_to_user_id = Number(repRaw);
      const res = await api.disableStaff(uid, body);
      $("#staffDisableResult").innerHTML = `<div class="conn-banner ok">
        <strong>Account #${esc(res.user_id)} disabled.</strong><br>
        <span style="font-size:.86rem">Revoked pending invitations: ${esc(res.revoked_invitations)} · Open tickets reassigned to: <b>${esc(res.reassigned_to)}</b>.</span>
      </div>`;
      $("#staffDisableForm").reset();
      toast(`Staff user #${res.user_id} disabled.`);
    });

    const refreshLiveBtn = $("#refreshStaffLive");
    if (refreshLiveBtn) refreshLiveBtn.onclick = () => drawInvites();

    drawInvites();
  }

  /* Public Activation Page for Invited Supervisors & Duty Officers */
  window.renderAcceptInviteView = function renderAcceptInviteView() {
    const hashQuery = (location.hash.split("?")[1] || "");
    const params = new URLSearchParams(hashQuery);
    const prefillToken = params.get("token") || "";
    const urlRole = String(params.get("role") || "").trim().toUpperCase();
    const startsWithoutMfa = urlRole === "DUTY_OFFICER";

    app.innerHTML = `<div class="off-accept-wrap">
      <section class="panel">
        <div class="row" style="justify-content:space-between;align-items:baseline">
          <h1 style="font-size:1.75rem;margin-bottom:.25rem">Activate Staff Account</h1>
          <a href="#" class="muted" style="font-size:.88rem">← Back to Sign in</a>
        </div>
        <p class="muted" id="acceptInviteSubtitle">${startsWithoutMfa ? "Activate your <b>Duty Officer</b> account with your name and password (no MFA required)." : "For invited <b>Global Supervisors</b>, <b>Duty Officers</b>, and <b>Senior Officers</b>. Complete the steps below to activate your login."}</p>
        ${prefillToken ? `<div class="conn-banner ok" style="margin:.6rem 0"><strong>Invitation token detected automatically!</strong> You don't need to copy any token — just fill in your name and password below${startsWithoutMfa ? " (no MFA required)." : "."}</div>` : ""}
        <form id="acceptInviteForm">
          <label>1. One-time Invitation Token<input name="token" id="inviteTokenInput" value="${esc(prefillToken)}" required minlength="16" placeholder="Auto-filled from your invite link, or paste token" autocomplete="off"></label>
          <div id="inviteRoleNotice" class="conn-banner ok" hidden style="margin:.4rem 0"></div>
          <label>Full Name<input name="name" required placeholder="e.g. Rajesh Patil" autocomplete="name"></label>
          <div class="row">
            <label>Create Password (min 10 characters)<input name="password" type="password" required minlength="10" autocomplete="new-password"></label>
            <label>Confirm Password<input name="confirm_password" type="password" required minlength="10" autocomplete="new-password"></label>
          </div>
          <div id="inviteMfaSection">
            <label>MFA Base32 Secret (16–64 chars for Google Authenticator / Authy)
              <div class="row" style="gap:.5rem;margin-top:.3rem;flex-wrap:nowrap">
                <input name="mfa_secret" id="mfaSecretInput" required minlength="16" maxlength="64" placeholder="Click Generate Secret" style="margin-top:0;font-family:ui-monospace,Consolas,monospace">
                <button type="button" class="ghost" id="genMfaSecret" style="white-space:nowrap;min-height:44px">Generate Secret</button>
                <button type="button" class="ghost" id="copyMfaSecret" style="white-space:nowrap;min-height:44px">Copy</button>
              </div>
            </label>
            <div id="mfaUriBox" class="box" hidden style="font-size:.82rem"></div>
            <label>6-digit Authenticator Code (TOTP)<input name="totp_code" id="inviteTotpInput" required inputmode="numeric" pattern="\\d{6}" maxlength="6" placeholder="Enter current 6-digit code from your app" autocomplete="one-time-code"></label>
          </div>
          <button type="submit">Activate My Account</button>
        </form>
        <div id="acceptInviteResult" style="margin-top:1rem"></div>
      </section>
    </div>`;

    const tokenInput = $("#inviteTokenInput");
    const roleNotice = $("#inviteRoleNotice");
    const mfaSection = $("#inviteMfaSection");
    const secretInput = $("#mfaSecretInput");
    const totpInput = $("#inviteTotpInput");
    const uriBox = $("#mfaUriBox");
    let mfaRequired = !startsWithoutMfa;

    const applyMfaVisibility = (reqFlag, roleLabel = "") => {
      mfaRequired = Boolean(reqFlag);
      if (mfaSection) mfaSection.hidden = !mfaRequired;
      if (secretInput) {
        secretInput.required = mfaRequired;
        secretInput.disabled = !mfaRequired;
        if (!mfaRequired) secretInput.value = "";
      }
      if (totpInput) {
        totpInput.required = mfaRequired;
        totpInput.disabled = !mfaRequired;
        if (!mfaRequired) totpInput.value = "";
      }
      if (!mfaRequired && uriBox) uriBox.hidden = true;
      if (roleNotice) {
        if (!mfaRequired) {
          roleNotice.hidden = false;
          roleNotice.innerHTML = `<strong>${esc(roleLabel || "Duty Officer")} Invitation:</strong> MFA is <b>not required</b> — just enter your name and password to activate.`;
        } else {
          roleNotice.hidden = true;
        }
      }
    };
    if (startsWithoutMfa) applyMfaVisibility(false, "Duty Officer");

    const probeInviteRole = async () => {
      const tok = String(tokenInput?.value || "").trim();
      if (tok.length < 16 || !api.staffInviteInfo) return;
      try {
        const info = await api.staffInviteInfo(tok);
        applyMfaVisibility(info.mfa_required !== false, info.target_role === "DUTY_OFFICER" ? "Duty Officer" : info.target_role);
      } catch {
        // Keep startsWithoutMfa state if backend lookup is unavailable
      }
    };
    if (prefillToken) probeInviteRole();
    if (tokenInput) {
      tokenInput.addEventListener("change", probeInviteRole);
      tokenInput.addEventListener("blur", probeInviteRole);
    }

    const updateUri = () => {
      const s = secretInput.value.trim().toUpperCase().replace(/\s+/g, "");
      if (s.length >= 16) {
        const labelText = encodeURIComponent("Sukrut:Staff");
        const uri = `otpauth://totp/${labelText}?secret=${encodeURIComponent(s)}&issuer=Sukrut`;
        uriBox.hidden = false;
        uriBox.innerHTML = `<strong>Add this secret to your authenticator app (Time-based, 6 digits, 30s):</strong><br>
          Secret: <code>${esc(s)}</code><br>
          URI: <span style="word-break:break-all">${esc(uri)}</span>`;
      } else {
        uriBox.hidden = true;
      }
    };
    $("#genMfaSecret").onclick = () => {
      secretInput.value = generateBase32Secret(32);
      updateUri();
    };
    $("#copyMfaSecret").onclick = () => {
      if (!secretInput.value.trim()) return toast("Generate or enter an MFA secret first.");
      copyText(secretInput.value.trim(), "MFA secret copied.");
    };
    secretInput.addEventListener("input", updateUri);

    onSubmit($("#acceptInviteForm"), async data => {
      if (data.password !== data.confirm_password) {
        throw new Error("Passwords do not match.");
      }
      const payload = {
        token: String(data.token || "").trim(),
        name: String(data.name || "").trim(),
        password: data.password
      };
      if (mfaRequired) {
        const mfaSecret = String(data.mfa_secret || "").trim().toUpperCase().replace(/\s+/g, "");
        if (mfaSecret.length < 16) {
          throw new Error("MFA secret must be at least 16 Base32 characters.");
        }
        payload.mfa_secret = mfaSecret;
        payload.totp_code = String(data.totp_code || "").trim();
      }
      await api.acceptStaffInvite(payload);
      $("#acceptInviteResult").innerHTML = `<div class="conn-banner ok">
        <strong>Account activated!</strong> You can now sign in with your official email and password${mfaRequired ? " (plus 6-digit authenticator code)" : ""} on the Officer Login screen.
        <div style="margin-top:.5rem"><a class="off-btn-link off-sm-btn" href="#">Go to Officer Sign In</a></div>
      </div>`;
      $("#acceptInviteForm").reset();
      uriBox.hidden = true;
      toast("Staff account activated! Please sign in.");
    });
  };

  /* 1) SENIOR OFFICER CONSOLE */
  window.seniorOverviewView = function seniorOverviewView() {
    const u = session.user || {};
    app.innerHTML = `
      ${renderIdentityHero(
        u,
        "District-wide command center for complaints, department performance, escalations, and supervisor onboarding.",
        `<a class="off-btn-link" href="#senior-supervisors">+ Invite Supervisor</a>
         <a class="off-btn-link off-btn-ghost" href="#senior-complaints">All Complaints</a>`
      )}
      <div id="so-esc-alert"></div>
      <div id="so-kpi"></div>
      <div id="so-ev-pending"></div>
      <section class="panel" style="margin:1rem 0">
        <div class="row" style="justify-content:space-between;align-items:baseline">
          <h2 style="font-size:1.15rem;margin:0">District Complaint Distribution</h2>
          <span class="muted" id="so-sla-note" style="font-size:.86rem"></span>
        </div>
        <div id="so-chart" style="margin-top:.5rem"></div>
      </section>
      <div class="off-split" style="margin:1rem 0">
        <div id="so-by-dept"></div>
        <div id="so-by-taluka"></div>
      </div>
      <div id="so-conn" class="panel" style="margin:1rem 0"></div>
      <section class="panel" style="margin:1rem 0">
        <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.4rem">
          <h2 style="font-size:1.15rem;margin:0">Urgent &amp; Overdue Complaints</h2>
          <a href="#senior-complaints" class="muted" style="font-size:.88rem;font-weight:600">View all →</a>
        </div>
        <div id="so-urgent"></div>
      </section>
      <section class="panel" style="margin:1rem 0">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.4rem">
          <h2 style="font-size:1.15rem;margin:0">Security &amp; Prompt-Injection Audit Events (Ext 02)</h2>
          <button type="button" class="ghost off-sm-btn" id="so-sec-demo">Run Ext 02 Demo Check</button>
        </div>
        <div id="so-sec-demo-out" style="margin-bottom:.5rem"></div>
        <div id="so-security-events"><p class="muted">Loading security events…</p></div>
      </section>`;

    renderEscalationAlert($("#so-esc-alert"), () => { location.hash = "senior-tasks"; });
    renderConnectivityBox($("#so-conn"), seniorOverviewView);
    if (window.renderPendingEvidenceBanner) window.renderPendingEvidenceBanner($("#so-ev-pending"));

    const loadSoSecurity = async () => {
      const secBox = $("#so-security-events");
      if (!secBox) return;
      try {
        const se = await api.securityEvents();
        if (!secBox.isConnected) return;
        const evs = se.events || [];
        secBox.innerHTML = evs.length
          ? `<div class="pa-table-wrap"><table class="pa-table">
              <thead><tr><th>When</th><th>Event</th><th>Outcome</th><th>Categories</th><th>Case</th><th>Reason</th></tr></thead>
              <tbody>${evs.slice(0, 15).map(e => `<tr>
                <td class="pa-num">${esc(date(e.created_at))}</td>
                <td><b>${esc(e.event_type)}</b></td>
                <td><span class="pa-chip">${esc(e.outcome)}</span></td>
                <td>${(e.detection_categories || []).map(c => `<span class="pa-chip">${esc(c)}</span>`).join("") || "—"}</td>
                <td><code>${esc(e.grievance_id || "—")}</code></td>
                <td>${esc(e.reason)}</td>
              </tr>`).join("")}</tbody>
            </table></div>`
          : `<p class="pa-empty">No adversarial prompt-injection attempts recorded yet.</p>`;
      } catch (err) {
        if (secBox.isConnected) secBox.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
      }
    };
    loadSoSecurity();
    const soSecBtn = $("#so-sec-demo");
    if (soSecBtn) soSecBtn.onclick = () => busy(soSecBtn, async () => {
      const res = await api.runSecurityDemo();
      $("#so-sec-demo-out").innerHTML = `<div class="box"><strong>${esc(res.summary_message)}</strong><br><span class="muted">Detected: ${esc((res.detected_categories || []).join(", "))} · Synthetic demo only (no production data modified).</span></div>`;
      loadSoSecurity();
    });

    load($("#so-urgent"), async () => {
      const tickets = (await api.queue()).tickets || [];
      $("#so-kpi").innerHTML = renderKpiStrip(tickets);
      const late = tickets.filter(isOverdue).length;
      $("#so-sla-note").textContent = `${late} overdue complaint(s) across district`;
      $("#so-chart").innerHTML = donut(tickets);
      $("#so-by-dept").innerHTML = renderBreakdownTable("Breakdown by Department", tickets, t => t.department, "No complaints filed yet.");
      $("#so-by-taluka").innerHTML = renderBreakdownTable("Breakdown by Taluka", tickets, t => t.taluka, "No complaints filed yet.");
      const urgent = tickets
        .filter(t => !done(t) && (isOverdue(t) || t.needs_human_attention || t.status === "HUMAN_REVIEW" || ["CRITICAL", "HIGH"].includes(t.priority)))
        .slice(0, 8);
      drawList($("#so-urgent"), urgent, "No urgent or overdue complaints right now.");
    });
  };

  window.seniorComplaintsView = function seniorComplaintsView() {
    renderComplaintsExplorer(app, {
      title: "All District Complaints",
      subtitle: "Monitor, filter, inspect field evidence, follow up, and update complaints across every department and taluka.",
      showDeptFilter: true,
      showTalukaFilter: true
    });
  };

  window.seniorSupervisorsView = function seniorSupervisorsView() {
    renderStaffInviteManager("SUPERVISOR");
  };

  window.seniorTasksView = function seniorTasksView() {
    app.innerHTML = `<div style="margin-bottom:.75rem"><h1>Tasks &amp; Hand-off Loops</h1>
      <p class="muted" style="margin:0">Track cross-department dependencies and resolve escalated hand-off loops across the district.</p></div>
      <div id="so-tasks-panel" class="panel"></div>`;
    if (window.renderTasksPanel) window.renderTasksPanel($("#so-tasks-panel"));
  };

  window.seniorHotspotsView = function seniorHotspotsView() {
    app.innerHTML = `<div style="margin-bottom:.75rem"><h1>District Recurring Hotspots</h1>
      <p class="muted" style="margin:0">Analyze spatial clusters, repeat failures, and root-cause recommendations across all talukas.</p></div>
      <div id="so-hotspots-panel" class="panel"></div>`;
    if (window.renderHotspotsPanel) window.renderHotspotsPanel($("#so-hotspots-panel"));
  };

  function renderSupervisorConflictQueue(container, { title, subtitle }) {
    const TABS = [
      { key: "pending", label: "Pending Manual Assignment" },
      { key: "unclassified", label: "Unclassified" },
      { key: "conflicts", label: "Department Conflicts" },
      { key: "incorrect", label: "Incorrect Assignments" },
      { key: "loops", label: "Hand-off Loop Alerts" },
      { key: "no_officer", label: "No Available Officer" },
      { key: "escalated", label: "Escalated Complaints" },
      { key: "all", label: "All Complaints" },
      { key: "workload", label: "Department Workload" },
      { key: "history", label: "Assignment History" }
    ];
    let activeTab = "pending";
    let page = 0;
    const PAGE_SIZE = 15;
    let departments = [];
    let allOfficers = [];
    let overview = { counts: {}, department_workload: [] };
    let tickets = [];
    let totalMatching = 0;

    container.innerHTML = `
      <div class="row" style="justify-content:space-between;align-items:end;margin-bottom:.75rem">
        <div>
          <h1 style="margin-bottom:.25rem">${esc(title)}</h1>
          <p class="muted" style="margin:0">${esc(subtitle)}</p>
        </div>
        <button type="button" class="ghost" id="supRefreshQueue" style="min-height:38px;padding:.35rem .9rem">Refresh</button>
      </div>
      <div id="sup-q-kpi"></div>
      <div id="sup-tabs" class="row" style="gap:.4rem;margin:1rem 0;flex-wrap:wrap"></div>
      <section class="panel" id="sup-filter-bar" style="margin:0 0 1rem">
        <div class="row">
          <label style="flex:2;min-width:200px">Search<input id="supSearch" type="search" placeholder="ID, title, description, location or reason"></label>
          <label>Department<select id="supDeptFilter"><option value="">All departments</option></select></label>
          <label>Priority<select id="supPriFilter"><option value="">All</option><option value="CRITICAL">Critical</option><option value="HIGH">High</option><option value="MEDIUM">Medium</option><option value="LOW">Low</option></select></label>
          <label>Status<select id="supStatusFilter"><option value="">All</option><option value="OPEN">Open</option><option value="IN_PROGRESS">In Progress</option><option value="HUMAN_REVIEW">Human Review</option><option value="RESOLVED">Resolved</option><option value="CLOSED">Closed</option></select></label>
        </div>
        <div class="row" style="justify-content:space-between;align-items:center;margin-top:.35rem">
          <span class="muted" id="supMatchCount" style="font-size:.86rem"></span>
          <div class="row" style="gap:.4rem">
            <button type="button" class="ghost off-sm-btn" id="supPrevPage">← Prev</button>
            <span class="muted" id="supPageInfo" style="font-size:.84rem"></span>
            <button type="button" class="ghost off-sm-btn" id="supNextPage">Next →</button>
          </div>
        </div>
      </section>
      <div id="sup-q-list"></div>`;

    const listBox = $("#sup-q-list", container);
    const kpiBox = $("#sup-q-kpi", container);
    const tabsBox = $("#sup-tabs", container);
    const filterBar = $("#sup-filter-bar", container);
    const matchCount = $("#supMatchCount", container);
    const pageInfo = $("#supPageInfo", container);

    const drawTabs = () => {
      const c = overview.counts || {};
      tabsBox.innerHTML = TABS.map(tb => {
        const cnt = c[tb.key];
        const isAct = tb.key === activeTab;
        return `<button type="button" class="${isAct ? "" : "ghost"} off-sm-btn" data-sup-tab="${esc(tb.key)}">${esc(tb.label)}${cnt !== undefined ? ` (${cnt})` : ""}</button>`;
      }).join("");
      tabsBox.querySelectorAll("[data-sup-tab]").forEach(btn => {
        btn.onclick = () => {
          activeTab = btn.dataset.supTab;
          page = 0;
          drawTabs();
          loadActiveTab();
        };
      });
    };

    const populateDeptFilter = () => {
      const sel = $("#supDeptFilter", container);
      if (!sel) return;
      const prev = sel.value;
      sel.innerHTML = `<option value="">All departments</option>` + departments.map(d =>
        `<option value="${esc(d.department_id)}" ${d.department_id === prev ? "selected" : ""}>${esc(d.department_id)} — ${esc(d.department_name)}${d.is_active ? "" : " (INACTIVE)"}</option>`
      ).join("");
    };

    const buildOfficerOptions = (deptId, blockedIds, selectedUid) => {
      const dUp = String(deptId || "").trim().toUpperCase();
      const aliasMap = { D001: ["D001", "D021"], D021: ["D001", "D021"], D002: ["D002", "D022"], D022: ["D002", "D022"], D003: ["D003", "D023"], D023: ["D003", "D023"], D004: ["D004", "D026"], D026: ["D004", "D026"] };
      const allowed = aliasMap[dUp] || [dUp];
      const matching = allOfficers.filter(o => allowed.includes(String(o.department_id || "").toUpperCase()));
      if (!matching.length) return `<option value="">No eligible Duty Officers in ${esc(dUp || "dept")}</option>`;
      return `<option value="">Select Duty Officer…</option>` + matching.map(o => {
        const isBlocked = blockedIds.includes(Number(o.user_id));
        const selAttr = (!isBlocked && Number(o.user_id) === Number(selectedUid)) ? "selected" : "";
        return `<option value="${esc(o.user_id)}" ${isBlocked ? "disabled" : ""} ${selAttr}>${esc(o.name)} (${esc(o.department_id)} · ${esc(o.active_ticket_count)} active · ${o.is_available ? "Available" : "Unavailable"})${isBlocked ? " — Blocked (max E4 attempts)" : ""}</option>`;
      }).join("");
    };

    const renderWorkload = () => {
      filterBar.hidden = true;
      const wl = overview.department_workload || [];
      if (!wl.length) {
        listBox.innerHTML = `<p class="panel">No department workload data available.</p>`;
        return;
      }
      listBox.innerHTML = `<section class="panel"><h2 style="margin-top:0">Department Workload &amp; Officer Availability</h2>
        <div class="pa-table-wrap"><table class="pa-table">
          <thead><tr><th>Department</th><th>Status</th><th>Active Officers</th><th>Total</th><th>Open</th><th>Pending Manual</th><th>Overdue</th></tr></thead>
          <tbody>${wl.map(d => `<tr>
            <td><b>${esc(d.department_id)}</b> — ${esc(d.department_name)}</td>
            <td><span class="pa-chip ${d.is_active ? "pa-chip-add" : "pa-chip-rem"}">${d.is_active ? "ACTIVE" : "INACTIVE"}</span></td>
            <td class="pa-num ${d.active_officers === 0 ? "CRITICAL" : ""}">${esc(d.active_officers)}</td>
            <td class="pa-num">${esc(d.total)}</td>
            <td class="pa-num">${esc(d.open)}</td>
            <td class="pa-num ${d.pending_assignment ? "MEDIUM" : ""}">${esc(d.pending_assignment)}</td>
            <td class="pa-num ${d.overdue ? "CRITICAL" : ""}">${esc(d.overdue)}</td>
          </tr>`).join("")}</tbody>
        </table></div></section>`;
    };

    const renderHistory = async () => {
      filterBar.hidden = true;
      await load(listBox, async () => {
        const res = await api.supervisorHistory("limit=100");
        const items = res.items || [];
        if (!items.length) {
          listBox.innerHTML = `<p class="panel">No assignment history recorded yet.</p>`;
          return;
        }
        listBox.innerHTML = `<section class="panel"><h2 style="margin-top:0">Global Assignment History (${esc(res.total)})</h2>
          <div class="pa-table-wrap"><table class="pa-table">
            <thead><tr><th>When</th><th>Complaint</th><th>Event</th><th>From → To</th><th>Actor</th><th>AI Suggestion</th><th>Reason</th></tr></thead>
            <tbody>${items.map(h => `<tr>
              <td class="pa-num" style="white-space:nowrap">${esc(date(h.created_at))}</td>
              <td><code>${esc(h.grievance_id)}</code></td>
              <td><span class="pa-chip">${esc(h.event_type)}</span></td>
              <td>${esc(h.from_label || h.from_department_id || "—")} <span class="pa-arrow">→</span> <b>${esc(h.to_label || h.to_department_id || "—")}</b></td>
              <td>${esc(h.actor_label || h.actor_role || "SYSTEM")}</td>
              <td>${esc(h.ai_suggested_department_id || "—")}${h.ai_confidence !== null && h.ai_confidence !== undefined ? ` (${Math.round(Number(h.ai_confidence) * 100)}%)` : ""}</td>
              <td style="max-width:260px;font-size:.82rem">${esc(h.reason || "")}</td>
            </tr>`).join("")}</tbody>
          </table></div></section>`;
      });
    };

    const drawCards = () => {
      filterBar.hidden = false;
      const totalPages = Math.max(1, Math.ceil(totalMatching / PAGE_SIZE));
      if (matchCount) matchCount.textContent = `Showing ${tickets.length} of ${totalMatching} complaint(s) in "${TABS.find(x => x.key === activeTab)?.label || activeTab}"`;
      if (pageInfo) pageInfo.textContent = `Page ${page + 1} / ${totalPages}`;
      $("#supPrevPage", container).disabled = page <= 0;
      $("#supNextPage", container).disabled = (page + 1) >= totalPages;

      if (!tickets.length) {
        listBox.innerHTML = `<p class="panel">No complaints in this section right now.</p>`;
        return;
      }
      listBox.innerHTML = `<div class="hs-cards">${tickets.map(t => {
        const blockedIds = Array.isArray(t.blocked_duty_officer_ids) ? t.blocked_duty_officer_ids.map(Number) : [];
        const hasMaxE4 = String(t.conflict_reason || "").includes("E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED");
        const deptOpts = departments.map(d => {
          const sel = (d.department_id === String(t.department_id || "").toUpperCase()) ? "selected" : "";
          return `<option value="${esc(d.department_id)}" ${!d.is_active ? "disabled" : ""} ${sel}>${esc(d.department_id)} — ${esc(d.department_name)}${d.is_active ? ` (${d.active_duty_officers} officers)` : " (INACTIVE)"}</option>`;
        }).join("");
        const aiConfTxt = (t.ai_confidence !== null && t.ai_confidence !== undefined)
          ? `${Math.round(Number(t.ai_confidence) * 100)}%`
          : "N/A";
        const remTxt = (t.remaining_hours !== null && t.remaining_hours !== undefined)
          ? (t.remaining_hours < 0 ? `${Math.abs(t.remaining_hours)}h overdue` : `${t.remaining_hours}h left`)
          : "—";
        const assignedChip = t.assigned_role === "DUTY_OFFICER" && t.assigned_officer && !t.pending_assignment
          ? `<span class="pa-chip pa-chip-add">Assigned: ${esc(t.assigned_officer)}</span>`
          : `<span class="pa-chip pa-chip-chg">Pending Manual Assignment</span>`;
        const catChip = t.supervisor_queue_category
          ? `<span class="pa-chip pa-chip-prot">${esc(t.supervisor_queue_category)}</span>`
          : "";
        const multiChip = (t.is_multi_department || Number(t.total_mandatory_tasks || 0) >= 2)
          ? `<span class="pa-chip pa-chip-chg">Tasks: ${esc(t.completed_mandatory_tasks ?? 0)}/${esc(t.total_mandatory_tasks ?? 0)} (${esc(t.progress_percent ?? 0)}%)</span>`
          : "";
        return `<article class="panel" style="padding:1rem" data-sup-card="${esc(t.grievance_id)}">
          <div class="row" style="justify-content:space-between;align-items:baseline;gap:.5rem">
            <div>
              <strong>${esc(t.grievance_id)}</strong> · <b>${esc(t.summary || "(No summary)")}</b>
              <div class="row" style="gap:.35rem;margin-top:.3rem;flex-wrap:wrap">
                <span class="tag ${esc(t.status)}">${label(t.status)}</span>
                <span class="pa-chip">${esc(label(t.priority))}</span>
                ${multiChip}
                ${catChip}
                ${hasMaxE4 ? `<span class="pa-chip pa-chip-rem" style="font-weight:700">E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED</span>` : ""}
                ${t.conflict_reason ? `<span class="pa-chip pa-chip-rem">${esc(t.conflict_reason)}</span>` : ""}
                ${assignedChip}
              </div>
            </div>
            <button type="button" class="ghost off-sm-btn" data-sup-detail="${esc(t.grievance_id)}">Open details &amp; history</button>
          </div>
          <p style="margin:.45rem 0;font-size:.9rem">${esc(String(t.masked_text || "").slice(0, 220))}</p>
          <p class="muted" style="font-size:.83rem;margin:.25rem 0">
            <b>Location:</b> ${esc(t.locality || "Unspecified")}, ${esc(t.taluka)} ·
            <b>Current Dept:</b> ${esc(t.department)} (${esc(t.department_id || "—")}) ·
            <b>AI Suggested:</b> ${esc(t.ai_suggested_department || t.ai_suggested_department_id || "—")} (${esc(aiConfTxt)}) ·
            <b>Evidence:</b> ${esc(t.evidence_count || 0)} ·
            <b>Filed:</b> ${esc(date(t.created_at))} ·
            <b>SLA Due:</b> ${esc(date(t.sla_deadline))} (<b>${esc(remTxt)}</b>)
          </p>
          <div class="row" style="align-items:end;gap:.5rem;margin-top:.55rem;flex-wrap:wrap">
            <label style="flex:1;min-width:190px;margin:0">Target Department
              <select data-sup-dept="${esc(t.grievance_id)}">${deptOpts}</select>
            </label>
            <label style="flex:1;min-width:210px;margin:0">Duty Officer
              <select data-sup-select="${esc(t.grievance_id)}">${buildOfficerOptions(t.department_id, blockedIds, t.assigned_to_user_id)}</select>
            </label>
            <label style="flex:1;min-width:180px;margin:0">Assignment Remarks
              <input type="text" data-sup-note="${esc(t.grievance_id)}" placeholder="Reason / instructions">
            </label>
            <button type="button" data-sup-assign="${esc(t.grievance_id)}">${t.pending_assignment ? "Assign" : "Reassign"}</button>
          </div>
        </article>`;
      }).join("")}</div>`;

      listBox.querySelectorAll("[data-sup-detail]").forEach(btn => {
        btn.onclick = () => showDetail(tickets.find(x => x.grievance_id === btn.dataset.supDetail));
      });
      listBox.querySelectorAll("[data-sup-dept]").forEach(deptSel => {
        deptSel.onchange = () => {
          const gid = deptSel.dataset.supDept;
          const tk = tickets.find(x => x.grievance_id === gid);
          const offSel = listBox.querySelector(`[data-sup-select="${gid}"]`);
          const blockedIds = Array.isArray(tk?.blocked_duty_officer_ids) ? tk.blocked_duty_officer_ids.map(Number) : [];
          if (offSel) offSel.innerHTML = buildOfficerOptions(deptSel.value, blockedIds, null);
        };
      });
      listBox.querySelectorAll("[data-sup-assign]").forEach(btn => {
        btn.onclick = () => busy(btn, async () => {
          const gid = btn.dataset.supAssign;
          const tk = tickets.find(x => x.grievance_id === gid);
          const deptVal = listBox.querySelector(`[data-sup-dept="${gid}"]`)?.value || "";
          const uid = Number(listBox.querySelector(`[data-sup-select="${gid}"]`)?.value || 0);
          const noteVal = listBox.querySelector(`[data-sup-note="${gid}"]`)?.value || "";
          if (!deptVal) throw new Error("Please select a target department.");
          if (!uid) throw new Error("Please select a Duty Officer.");
          const res = await api.assignTicketToDutyOfficer(gid, uid, noteVal, deptVal, tk?.rev ?? null);
          toast(`Assigned ${gid} to ${res.assigned_officer} (${res.department_id}).`);
          await loadAll();
        });
      });
    };

    const loadActiveTab = async () => {
      if (activeTab === "workload") { renderWorkload(); return; }
      if (activeTab === "history") { await renderHistory(); return; }
      const qs = new URLSearchParams({ queue: activeTab, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
      const s = ($("#supSearch", container)?.value || "").trim();
      const d = $("#supDeptFilter", container)?.value || "";
      const p = $("#supPriFilter", container)?.value || "";
      const st = $("#supStatusFilter", container)?.value || "";
      if (s) qs.set("search", s);
      if (d) qs.set("department_id", d);
      if (p) qs.set("priority", p);
      if (st) qs.set("status", st);
      await load(listBox, async () => {
        const qRes = await api.queue(qs.toString());
        tickets = qRes.tickets || [];
        totalMatching = qRes.total ?? tickets.length;
        drawCards();
      });
    };

    const loadAll = async () => {
      const [ovRes, deptRes, doRes] = await Promise.all([
        api.supervisorOverview().catch(() => ({ counts: {}, department_workload: [] })),
        api.departments(true).catch(() => ({ departments: [] })),
        api.supervisorDutyOfficers().catch(() => ({ duty_officers: [] }))
      ]);
      overview = ovRes || { counts: {}, department_workload: [] };
      departments = deptRes.departments || [];
      allOfficers = doRes.duty_officers || [];
      const c = overview.counts || {};
      if (kpiBox.isConnected) {
        kpiBox.innerHTML = `<div class="off-kpi-grid">
          <div class="conn-stat"><b class="${c.pending ? "HIGH" : ""}">${esc(c.pending ?? 0)}</b><span>Pending Assignment</span></div>
          <div class="conn-stat"><b class="${c.unclassified ? "MEDIUM" : ""}">${esc(c.unclassified ?? 0)}</b><span>Unclassified / Low AI</span></div>
          <div class="conn-stat"><b class="${c.conflicts ? "MEDIUM" : ""}">${esc(c.conflicts ?? 0)}</b><span>Dept Conflicts</span></div>
          <div class="conn-stat"><b class="${c.incorrect ? "HIGH" : ""}">${esc(c.incorrect ?? 0)}</b><span>Incorrect Assignments</span></div>
          <div class="conn-stat"><b class="${c.loops ? "CRITICAL" : ""}">${esc(c.loops ?? 0)}</b><span>Hand-off Loops</span></div>
          <div class="conn-stat"><b class="${c.no_officer ? "CRITICAL" : ""}">${esc(c.no_officer ?? 0)}</b><span>No Officer Available</span></div>
          <div class="conn-stat"><b class="${c.escalated ? "HIGH" : ""}">${esc(c.escalated ?? 0)}</b><span>Escalated</span></div>
          <div class="conn-stat"><b>${esc(c.all ?? 0)}</b><span>All Complaints</span></div>
        </div>`;
      }
      populateDeptFilter();
      drawTabs();
      await loadActiveTab();
    };

    $("#supRefreshQueue", container).onclick = loadAll;
    $("#supPrevPage", container).onclick = () => { if (page > 0) { page--; loadActiveTab(); } };
    $("#supNextPage", container).onclick = () => { page++; loadActiveTab(); };
    ["#supSearch", "#supDeptFilter", "#supPriFilter", "#supStatusFilter"].forEach(sel => {
      const el = $(sel, container);
      if (el) el.addEventListener("input", () => { page = 0; loadActiveTab(); });
    });
    loadAll();
  }

  /* 2) GLOBAL SUPERVISOR CONSOLE */
  window.supervisorOverviewView = function supervisorOverviewView() {
    const u = session.user || {};
    app.innerHTML = `
      ${renderIdentityHero(
        u,
        "Global Supervisor command center across ALL departments — triage unclassified, conflicting, reassigned, escalated, and officer-unavailable complaints while confident cases route directly to Duty Officers.",
        `<a class="off-btn-link" href="#supervisor-officers">+ Invite Duty Officer</a>
         <a class="off-btn-link off-btn-ghost" href="#supervisor-complaints">Open Global Queue</a>`
      )}
      <div id="sup-esc-alert"></div>
      <div id="sup-kpi"></div>
      <div id="sup-ev-pending"></div>
      <div class="off-split" style="margin:1rem 0">
        <section class="panel">
          <h2 style="font-size:1.15rem">All-Department Complaint Summary</h2>
          <div id="sup-chart"></div>
        </section>
        <div id="sup-by-dept"></div>
      </div>
      <div id="sup-conn" class="panel" style="margin:1rem 0"></div>
      <section class="panel" style="margin:1rem 0">
        <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.4rem">
          <h2 style="font-size:1.15rem;margin:0">Pending Manual Assignment &amp; Conflicts</h2>
          <a href="#supervisor-complaints" class="muted" style="font-size:.88rem;font-weight:600">Open full queue →</a>
        </div>
        <div id="sup-urgent"></div>
      </section>`;

    renderEscalationAlert($("#sup-esc-alert"), () => { location.hash = "supervisor-tasks"; });
    renderConnectivityBox($("#sup-conn"), supervisorOverviewView);
    if (window.renderPendingEvidenceBanner) window.renderPendingEvidenceBanner($("#sup-ev-pending"));

    load($("#sup-urgent"), async () => {
      const [ticketsRes, ovRes] = await Promise.all([api.queue("queue=pending"), api.supervisorOverview().catch(() => ({ department_workload: [] }))]);
      const tickets = ticketsRes.tickets || [];
      $("#sup-kpi").innerHTML = renderKpiStrip(tickets);
      $("#sup-chart").innerHTML = donut(tickets);
      const wl = ovRes.department_workload || [];
      $("#sup-by-dept").innerHTML = wl.length
        ? `<section class="panel"><h2 style="font-size:1.15rem;margin-bottom:.4rem">Department Workload</h2>
            <div class="pa-table-wrap"><table class="pa-table"><thead><tr><th>Department</th><th>Open</th><th>Pending</th><th>Officers</th></tr></thead>
            <tbody>${wl.slice(0, 12).map(d => `<tr><td><b>${esc(d.department_id)}</b> — ${esc(d.department_name)}</td><td class="pa-num">${esc(d.open)}</td><td class="pa-num ${d.pending_assignment ? "HIGH" : ""}">${esc(d.pending_assignment)}</td><td class="pa-num">${esc(d.active_officers)}</td></tr>`).join("")}</tbody></table></div></section>`
        : `<section class="panel"><p class="pa-empty">No departments loaded.</p></section>`;
      drawList($("#sup-urgent"), tickets.slice(0, 8), "No pending complaints need manual assignment right now. Clean complaints route straight to Duty Officers.");
    });
  };

  window.supervisorComplaintsView = function supervisorComplaintsView() {
    renderSupervisorConflictQueue(app, {
      title: "Global Supervisor Dashboard",
      subtitle: "Cross-department queue covering pending manual assignment, unclassified complaints, department conflicts, incorrect assignments, hand-off loops, no-officer cases, workload, and assignment history."
    });
  };

  window.supervisorOfficersView = function supervisorOfficersView() {
    renderStaffInviteManager("DUTY_OFFICER");
  };

  window.supervisorTasksView = function supervisorTasksView() {
    app.innerHTML = `<div style="margin-bottom:.75rem"><h1>Tasks &amp; Hand-off Loops</h1>
      <p class="muted" style="margin:0">Coordinate linked tasks, assign ownership, and clear hand-off escalations for your department.</p></div>
      <div id="sup-tasks-panel" class="panel"></div>`;
    if (window.renderTasksPanel) window.renderTasksPanel($("#sup-tasks-panel"));
  };

  window.supervisorHotspotsView = function supervisorHotspotsView() {
    app.innerHTML = `<div style="margin-bottom:.75rem"><h1>Recurring Hotspots</h1>
      <p class="muted" style="margin:0">Identify repeat complaints and infrastructure root causes affecting your area.</p></div>
      <div id="sup-hotspots-panel" class="panel"></div>`;
    if (window.renderHotspotsPanel) window.renderHotspotsPanel($("#sup-hotspots-panel"));
  };

  /* 3) DUTY OFFICER WORKBENCH */
  window.dutyOverviewView = function dutyOverviewView() {
    const u = session.user || {};
    app.innerHTML = `
      ${renderIdentityHero(
        u,
        "Field execution workbench for handling assigned complaints, uploading before/after verification photos, and updating citizens.",
        `<a class="off-btn-link" href="#duty-complaints">Open My Queue</a>
         <a class="off-btn-link off-btn-ghost" href="#duty-tasks">Assigned Tasks</a>`
      )}
      <div id="do-kpi"></div>
      <div class="off-split" style="margin:1rem 0">
        <section class="panel">
          <h2 style="font-size:1.15rem">Workload Progress</h2>
          <div id="do-chart"></div>
        </section>
        <section class="panel">
          <h2 style="font-size:1.15rem">Priority &amp; SLA Snapshot</h2>
          <div id="do-priority"></div>
        </section>
      </div>
      <div id="do-conn" class="panel" style="margin:1rem 0"></div>
      <section class="panel" style="margin:1rem 0">
        <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.4rem">
          <h2 style="font-size:1.15rem;margin:0">Action Queue (Due Soon / High Priority)</h2>
          <a href="#duty-complaints" class="muted" style="font-size:.88rem;font-weight:600">View all →</a>
        </div>
        <div id="do-urgent"></div>
      </section>`;

    renderConnectivityBox($("#do-conn"), dutyOverviewView);

    load($("#do-urgent"), async () => {
      const tickets = (await api.queue()).tickets || [];
      $("#do-kpi").innerHTML = renderKpiStrip(tickets);
      $("#do-chart").innerHTML = donut(tickets);

      const priCount = p => tickets.filter(t => !done(t) && t.priority === p).length;
      const due24 = tickets.filter(t => {
        if (done(t) || !t.sla_deadline) return false;
        const left = Date.parse(t.sla_deadline) - Date.now();
        return left >= 0 && left <= 24 * 36e5;
      }).length;
      $("#do-priority").innerHTML = `<dl style="margin:.4rem 0 0">
        <dt>Critical (Active)</dt><dd class="${priCount("CRITICAL") ? "CRITICAL" : ""}">${priCount("CRITICAL")}</dd>
        <dt>High (Active)</dt><dd class="${priCount("HIGH") ? "HIGH" : ""}">${priCount("HIGH")}</dd>
        <dt>Medium (Active)</dt><dd class="${priCount("MEDIUM") ? "MEDIUM" : ""}">${priCount("MEDIUM")}</dd>
        <dt>Low (Active)</dt><dd>${priCount("LOW")}</dd>
        <dt>Due within 24 hours</dt><dd class="${due24 ? "MEDIUM" : ""}"><b>${due24}</b></dd>
        <dt>Overdue</dt><dd class="${tickets.some(isOverdue) ? "CRITICAL" : ""}"><b>${tickets.filter(isOverdue).length}</b></dd>
      </dl>`;

      const urgent = [...tickets]
        .filter(t => !done(t))
        .sort((a, b) => {
          const ao = isOverdue(a) ? 0 : 1, bo = isOverdue(b) ? 0 : 1;
          if (ao !== bo) return ao - bo;
          return (Date.parse(a.sla_deadline || "") || Infinity) - (Date.parse(b.sla_deadline || "") || Infinity);
        })
        .slice(0, 8);
      drawList($("#do-urgent"), urgent, "All complaints in your queue are resolved!");
    });
  };

  window.dutyComplaintsView = function dutyComplaintsView() {
    renderComplaintsExplorer(app, {
      title: "My Assigned Queue",
      subtitle: "Complaints auto-assigned to you directly or assigned by your department supervisor, with department, status, SOP, and field evidence tools.",
      showDeptFilter: false,
      showTalukaFilter: false
    });
  };

  window.dutyTasksView = function dutyTasksView() {
    app.innerHTML = `<div style="margin-bottom:.75rem"><h1>Assigned Tasks</h1>
      <p class="muted" style="margin:0">View department dependencies, update progress, and coordinate transfers for your assigned tasks.</p></div>
      <div id="do-tasks-panel" class="panel"></div>`;
    if (window.renderTasksPanel) window.renderTasksPanel($("#do-tasks-panel"));
  };

  /* 4) SHARED OFFICER PROFILE VIEW */
  window.officerProfileView = function officerProfileView() {
    const u = session.user || {};
    const r = staffRoleOf(u);
    const deptText = u.department_id ? getDepartmentPostLabel(u.department_id) : "All Departments (District-wide)";
    const perms = {
      SENIOR_OFFICER: [
        "View and manage all complaints across all departments & talukas in the district",
        "Review and resolve escalated hand-off loops across departments",
        "Review field verification evidence submissions",
        "Analyze recurring hotspots and root causes district-wide",
        "Invite, resend, or revoke Supervisor accounts via /api/auth/invitations",
        "Deactivate Supervisor or Duty Officer accounts with ticket reassignment"
      ],
      SUPERVISOR: [
        "Global access across ALL departments (no department restriction; only 1 active allowed)",
        "Triage unclassified, low-confidence, AI-failed, invalid/inactive-dept, and no-officer complaints",
        "Assign or reassign complaints to ANY valid active department's Duty Officer",
        "Review incorrect-assignment reports, conflicts, E4 escalations, and hand-off loop alerts",
        "View department workload, officer availability, and complete assignment history",
        "Invite Duty Officers for any department (without bypassing Senior Officer loop escalation)"
      ],
      DUTY_OFFICER: [
        "View and update complaints within assigned department and taluka",
        "Read citizen contact details and AI-suggested SOPs",
        "Upload before/after field verification photos",
        "Send citizen follow-up requests, reminders, and escalate cases for review",
        "Work on assigned cross-department tasks and transfer with notes"
      ]
    };

    app.innerHTML = `
      <div style="margin-bottom:.75rem">
        <h1>Officer Profile &amp; Permissions</h1>
        <p class="muted" style="margin:0">Account details authenticated by the backend server.</p>
      </div>
      <div class="off-split">
        <section class="panel">
          <h2>Account Information</h2>
          <dl>
            <dt>Full Name</dt><dd>${esc(u.name || "—")}</dd>
            <dt>Role</dt><dd><span class="off-badge off-badge-role">${esc(roleDisplayName(r))}</span> <code>${esc(u.role || r)}</code></dd>
            <dt>Official Email</dt><dd>${esc(u.identifier || "—")}</dd>
            <dt>District</dt><dd>${esc(u.district || "Nanded")}</dd>
            <dt>Department</dt><dd>${esc(deptText)}</dd>
            <dt>Taluka</dt><dd>${esc(u.taluka || "—")}</dd>
            <dt>Access Scope</dt><dd>${esc(roleScopeSummary(u))}</dd>
          </dl>
          <div class="row" style="margin-top:1rem">
            <a href="#change-password" class="off-btn-link">Change Password</a>
            <a href="#accept-invite" class="off-btn-link off-btn-ghost">Activate Another Invite</a>
            <button type="button" class="ghost" id="profileSignOut" style="color:var(--bad);border-color:#e3b3ae">Sign out</button>
          </div>
        </section>
        <section class="panel">
          <h2>Authorized Capabilities</h2>
          <ul class="hs-list" style="margin-top:.5rem">
            ${(perms[r] || perms.DUTY_OFFICER).map(p => `<li>${esc(p)}</li>`).join("")}
          </ul>
        </section>
      </div>`;
    $("#profileSignOut").onclick = () => {
      session.user = null;
      if (window.syncChatbotAuth) window.syncChatbotAuth();
      location.hash = "";
      render();
    };
  };
})();
