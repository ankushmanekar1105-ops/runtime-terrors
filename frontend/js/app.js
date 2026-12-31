const $ = (s, root = document) => root.querySelector(s);
const app = $("#app"), dialog = $("#detail");
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const label = v => esc(String(v || "").replace(/_/g, " ").toLowerCase().replace(/^./, c => c.toUpperCase()));
const date = v => v ? new Date(/Z|[+-]\d\d:\d\d$/.test(v) ? v : v + "Z").toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "Not set";
const values = form => Object.fromEntries(new FormData(form));
let toastTimer;
function toast(msg) {
  const out = window.SukrutI18n ? window.SukrutI18n.t(String(msg ?? "")) : msg;
  $("#toast").textContent = out;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").textContent = ""), 5000);
}
// Disables the button while a request runs and reports any error.
async function busy(button, task) {
  const text = button.textContent;
  button.disabled = true; button.textContent = "Please wait…";
  try { await task(); } catch (e) { toast(e.message); }
  finally { button.disabled = false; button.textContent = text; }
}
const onSubmit = (form, task) => form.addEventListener("submit", e => {
  e.preventDefault();
  busy(e.submitter, () => task(values(form), e.submitter));
});

/* Voice: record, then the backend returns a letter and a summary */
function recorder(box, onResult) {
  box.innerHTML = `<div class="voice"><button type="button" class="mic" aria-label="Start recording"></button>
    <p class="status" role="status">Tap and speak in any of the three languages</p>
    <label>Write the letter in<select><option value="en">English</option><option value="hi">हिन्दी</option><option value="mr">मराठी</option></select></label></div>`;
  const mic = $(".mic", box), status = $(".status", box), language = $("select", box);
  if (window.SukrutI18n) {
    language.value = window.SukrutI18n.getLang();
    const syncVoiceLang = e => {
      if (!box.isConnected) return removeEventListener("sukrut:langchange", syncVoiceLang);
      language.value = e.detail?.lang || window.SukrutI18n.getLang();
    };
    addEventListener("sukrut:langchange", syncVoiceLang);
  }
  let media;
  const reset = () => { mic.classList.remove("on"); mic.disabled = false; mic.setAttribute("aria-label", "Start recording"); status.textContent = "Tap and speak in any of the three languages"; };
  mic.onclick = async () => {
    if (media) return media.stop();
    mic.disabled = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks = [];
      media = new MediaRecorder(stream);
      media.ondataavailable = e => chunks.push(e.data);
      media.onstop = async () => {
        const type = media.mimeType;
        media = null;
        stream.getTracks().forEach(t => t.stop());
        if (!box.isConnected) return;
        mic.classList.remove("on"); mic.disabled = true; status.textContent = "Writing your letter…";
        const form = new FormData();
        form.append("file", new Blob(chunks, { type }), "speech." + (type.includes("mp4") ? "mp4" : "webm"));
        form.append("language", language.value);
        form.append("taluka", session.user?.taluka || "Nanded");
        try { const result = await api.voice(form); if (box.isConnected) onResult(result, language.value); }
        catch (e) { toast(e.message); }
        reset();
      };
      media.start();
      mic.disabled = false; mic.classList.add("on"); mic.setAttribute("aria-label", "Stop recording");
      status.textContent = "Listening. Tap again to finish.";
      const current = media;
      setTimeout(() => current.state === "recording" && current.stop(), 120000);
      const watch = setInterval(() => { if (!box.isConnected && current.state === "recording") current.stop(); if (current.state !== "recording") clearInterval(watch); }, 500);
    } catch {
      reset();
      toast("Could not use the microphone. Allow access and open the site on localhost or HTTPS.");
    }
  };
}

/* Home: sign in first */
function home(role = "CITIZEN", signup = false) {
  const officer = role === "OFFICER";
  const rs = [["reduce", "Reduce", "Buy and use only what you need, so less becomes waste."],
  ["reuse", "Reuse", "Repair, share and use things again before throwing them away."],
  ["recycle", "Recycle", "Keep wet and dry waste apart so it can be processed."]];
  app.innerHTML = `<div class="split split-home"><section><h1>Your complaint should not have to wait in a queue.</h1>
      <p class="lead">Type or speak your problem. AI agents sort it, send it to the right department and set a deadline. Officers stay in charge of decisions.</p>
      <ol class="route">
        <li><b>You describe the problem</b><span>Text or voice, in English, Hindi or Marathi.</span></li>
        <li><b>Personal details are masked</b><span>Then the complaint is classified and prioritised.</span></li>
        <li><b>Past and duplicate cases are checked</b><span>So repeat problems are handled together.</span></li>
        <li><b>The department gets it with a deadline</b><span>You can follow every step and dispute the outcome.</span></li>
      </ol>
      <ul class="highlights" aria-label="Key features">
        <li>English · हिन्दी · मराठी</li>
        <li>20 departments</li>
        <li>Voice &amp; text intake</li>
      </ul></section>
    <section class="panel" id="account"></section></div>
    <section class="band"><h2>What you can report</h2>${gallery()}</section>
    <section class="band"><h2>Waste less, keep your area clean</h2>
      <div class="rs">${rs.map(([f, h, p]) => `<article><img src="img/${f}.svg" alt=""><h3>${h}</h3><p>${p}</p></article>`).join("")}</div></section>
    <section class="band"><h2>Complaints on Sukrut so far</h2><div id="public"></div></section>`;
  const box = $("#public");
  load(box, async () => {
    const n = await api.stats();
    box.innerHTML = chart(n.solved, n.in_progress, n.waiting, [["Citizens registered", n.citizens ?? "–"], ["From urban areas", n.urban ?? "–"], ["From rural areas", n.rural ?? "–"], ["Area not recorded", n.unknown ?? "–"]], "", "global") + `<p class="muted">Live totals from this website. ${esc(n.sample ?? 0)} of these are sample records from the project data.</p>`;
  });
  $("#account").innerHTML = `
    <div class="tabs">
      <button type="button" data-role="CITIZEN" aria-pressed="${!officer}">Citizen</button>
      <button type="button" data-role="OFFICER" aria-pressed="${officer}">Officer</button>
    </div>
    <h2>${signup ? "Create your account" : "Sign in"}</h2>
    <form id="auth">
    ${signup ? `<label>Full name<input name="name" required autocomplete="name"></label>
      <label>Taluka<input name="taluka" value="Nanded" required></label>` : ""}
      ${officer
      ? `<label>Officer post / role<select name="officer_role" id="officerRole" required>${buildOfficerRoleOptionsHtml()}</select></label>
           <label id="officerDepartmentWrap" hidden>Associated department / post<select name="officer_department" id="officerDepartment">${buildDepartmentPostOptionsHtml()}</select></label>
           <label>Official email<input name="identifier" type="email" required autocomplete="username"></label>
           <label>Password<input name="secret" type="password" required autocomplete="current-password"></label>
           <label id="officerMfaWrap">MFA Code (6-digit, if enabled)<input name="totp_code" id="officerTotpInput" inputmode="numeric" pattern="\\d{6}" maxlength="6" autocomplete="one-time-code"></label>`
      : `<label>Mobile number<input name="${signup ? "mobile_number" : "identifier"}" inputmode="numeric" pattern="\\d{10}" maxlength="10" title="10 digits" required></label>
           <label>4-digit PIN<input name="secret" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" title="4 digits" required></label>`}
      <button>${signup ? "Create account" : "Sign in"}</button>
    </form>
    ${officer
      ? `<p class="muted" style="margin:1rem 0 0"><a href="#forgot-password">Forgot password?</a></p>
         <p class="muted" style="margin:.4rem 0 0">Have an invitation token? <a href="#accept-invite">Activate your staff account</a></p>`
      : `<p class="muted" style="margin:1rem 0 0">${signup ? "Already registered?" : "New here?"} <button type="button" class="link" id="swap">${signup ? "Sign in" : "Create an account"}</button>${signup ? "" : ` · <a href="#forgot-password">Forgot PIN?</a>`}</p>`}`;
  app.querySelectorAll("[data-role]").forEach(b => (b.onclick = () => home(b.dataset.role)));
  if (officer) {
    const roleEl = $("#officerRole"), deptWrap = $("#officerDepartmentWrap"), deptEl = $("#officerDepartment");
    const mfaWrap = $("#officerMfaWrap"), mfaEl = $("#officerTotpInput");
    const syncRoleInfo = () => {
      const needsDept = roleRequiresDepartment(roleEl.value);
      deptWrap.hidden = !needsDept;
      deptEl.required = needsDept;
      if (!needsDept) deptEl.value = "";
      const hideMfa = roleEl.value === "duty_officer";
      if (mfaWrap) mfaWrap.hidden = hideMfa;
      if (mfaEl) {
        mfaEl.disabled = hideMfa;
        if (hideMfa) mfaEl.value = "";
      }
    };
    roleEl.addEventListener("change", syncRoleInfo);
    syncRoleInfo();
  }
  if (!officer) $("#swap").onclick = () => home(role, !signup);
  onSubmit($("#auth"), async data => {
    if (officer) {
      const officerRole = (data.officer_role || "").trim();
      const needsDept = roleRequiresDepartment(officerRole);
      const officerDepartment = needsDept ? (data.officer_department || "").trim() : "";
      if (!ROLE_MATRIX[officerRole]) {
        $("#officerRole").focus();
        throw new Error("Please select your officer post / role before signing in.");
      }
      if (needsDept && !officerDepartment) {
        $("#officerDepartment").focus();
        throw new Error("Please select your associated department / post before signing in.");
      }
      const loginPayload = { identifier: data.identifier, secret: data.secret };
      if (officerRole !== "duty_officer" && data.totp_code) loginPayload.totp_code = data.totp_code;
      const res = await api.login(loginPayload);
      if (!res?.access_token) throw new Error("Sign in did not return an access token.");
      const meta = ROLE_MATRIX[officerRole];
      session.user = {
        ...res,
        officer_role: officerRole,
        officer_role_label: meta.label,
        officer_department_id: officerDepartment,
        officer_department: officerDepartment ? getDepartmentPostLabel(officerDepartment) : ""
      };
      const r = session.user.role === "OFFICER" ? "DUTY_OFFICER" : session.user.role;
      location.hash = r === "POLICY_ADMIN"
        ? "policy-admin"
        : r === "SENIOR_OFFICER"
          ? "senior-overview"
          : r === "SUPERVISOR"
            ? "supervisor-overview"
            : r === "DUTY_OFFICER"
              ? "duty-overview"
              : "home";
      return;
    }
    if (signup) {
      const res = await api.signup(data);
      if (!res?.access_token) throw new Error("Account created, but sign in failed. Please sign in with your mobile number and PIN.");
      session.user = res;
      toast("Account created! Welcome.");
      location.hash = "home";
      return;
    }
    const res = await api.login({ ...data, role });
    if (!res?.access_token) throw new Error("Sign in did not return an access token.");
    session.user = res;
    location.hash = "home";
  });
}

/* Dashboard */
const TALUKAS = "Nanded Ardhapur Mudkhed Bhokar Biloli Degloor Kandhar Loha Naigaon Hadgaon Kinwat Mahur Dharmabad Umri Himayatnagar Mukhed".split(" ");
function donut(tickets) {
  const solved = tickets.filter(done).length, progress = tickets.filter(t => t.status === "IN_PROGRESS").length;
  return chart(solved, progress, tickets.length - solved - progress, [], "", "user");
}
function chart(solved, progress, waiting, extra = [], national = "", scope = "global") {
  const total = solved + progress + waiting;
  const parts = [["Solved", solved, "#157347"], ["In progress", progress, "#1f4fd1"], ["Waiting", waiting, "#d99026"]];
  // Ring segments with rounded corners; show soft neutral ring when empty.
  const shown = parts.filter(p => p[1] > 0);
  let ring = `<circle cx="110" cy="110" r="86" fill="none" stroke="#e9edf4" stroke-width="26"/>`;
  if (shown.length > 0 && total > 0) {
    const sweeps = shown.map(p => Math.max(18, (p[1] / total) * 360));
    const scale = 360 / sweeps.reduce((a, b) => a + b, 0);
    const point = (r, deg) => `${110 + r * Math.sin((deg * Math.PI) / 180)} ${110 - r * Math.cos((deg * Math.PI) / 180)}`;
    let at = 0;
    const gap = shown.length > 1 ? 4 : 0;
    ring = shown.map(([, , c], i) => {
      const a = at + gap, b = (at += sweeps[i] * scale) - gap, big = b - a > 180 ? 1 : 0;
      if (shown.length === 1) {
        return `<circle cx="110" cy="110" r="86" fill="none" stroke="${c}" stroke-width="26"/>`;
      }
      return `<path fill="${c}" stroke="${c}" stroke-width="6" stroke-linejoin="round" d="M${point(100, a)}A100 100 0 ${big} 1 ${point(100, b)}L${point(72, b)}A72 72 0 ${big} 0 ${point(72, a)}Z"/>`;
    }).join("");
  }
  const legendRows = [...extra, ...(national ? [["Closed", solved, parts[0][2]], ["Pending", progress, parts[1][2]]] : parts)];
  return `<div class="chart chart-${esc(scope)}"><svg viewBox="0 0 220 220" role="img" aria-label="${total} complaints">${ring}<text x="110" y="112" class="big" style="${national ? "font-size:30px" : ""}">${national || total}</text><text x="110" y="135">${national ? "complaints" : "registered"}</text></svg>
    <ul>${legendRows.map(([k, n, c]) => `<li><i style="background:${c || "#dde2ea"}"></i><span>${k}</span><b>${esc(typeof n === "number" ? n.toLocaleString("en-IN") : n)}</b></li>`).join("")}</ul></div>`;
}
const SERVICES = [["water", "Water supply"], ["road", "Roads and potholes"], ["garbage", "Cleanliness and garbage"], ["light", "Street lights"], ["charging", "EV charging stations"]];
const SERVICE_ICONS = {
  water: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2.7s6.5 7 6.5 11.8a6.5 6.5 0 0 1-13 0C5.5 9.7 12 2.7 12 2.7Z"/></svg>`,
  garbage: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v5M14 11v5"/></svg>`,
  road: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20L9 4M20 20L15 4M12 6v2M12 11v3M12 17v2"/></svg>`,
  light: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2V16h5v-.1c0-.8.4-1.5 1-2A6 6 0 0 0 12 3Z"/></svg>`,
  charging: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="4" width="10" height="16" rx="2"/><path d="M14 8h2a2 2 0 0 1 2 2v5a1.5 1.5 0 0 0 3 0V9l-2-2M9.5 8l-2 4h3l-2 4"/></svg>`
};
// Photos before login, crisp icon cards after login.
const gallery = () => `<div class="gallery">${SERVICES.map(([f, t]) => `<figure><img src="img/${f}.jpg" alt="${t}" loading="lazy"><figcaption>${t}</figcaption></figure>`).join("")}</div>`;
const serviceList = () => `<div class="service-grid">${SERVICES.map(([f, t]) => `<a class="service-card" href="#file" data-service="${f}"><span class="service-ico">${SERVICE_ICONS[f] || ""}</span><span>${t}</span></a>`).join("")}</div>`;
let mode = "type", prefillService = null, activeDraftId = null;

function isNetworkFailure(err) {
  const msg = String(err?.message || "");
  return !navigator.onLine || msg.includes("Cannot reach the server") || err?.name === "TypeError";
}

async function renderCitizenConnectivityPanels(targetEl) {
  if (!targetEl || !window.SukrutOffline) return;
  const uid = session.user?.identifier || null;
  const [pending, drafts, notifData] = await Promise.all([
    SukrutOffline.listPendingSubmissions(uid),
    SukrutOffline.listAllDrafts(Boolean(session.user), uid),
    navigator.onLine && session.user ? api.notifications().catch(() => ({ notifications: [], unread_count: 0 })) : Promise.resolve({ notifications: [], unread_count: 0 })
  ]);
  if (!targetEl.isConnected) return;
  const notifs = (notifData.notifications || []).filter(n => !n.is_read).slice(0, 5);
  const lastSync = SukrutOffline.getLastSyncedAt();

  const statusLabelMap = {
    WAITING_FOR_INTERNET: "Waiting for internet",
    SUBMISSION_PENDING: "Submission pending",
    SUBMITTING: "Submitting"
  };

  targetEl.innerHTML = `
    <div class="draft-bar" style="margin-top:0">
      <span>Last sync: <b>${lastSync ? esc(date(lastSync)) : "Not synced yet"}</b></span>
      ${pending.length ? `<button type="button" class="ghost" id="retryPendingAll" style="padding:.35rem .85rem;min-height:0">Retry pending (${pending.length})</button>` : ""}
    </div>
    ${pending.length ? `<div class="conn-banner">
      <strong>Pending Offline Submissions (${pending.length})</strong>
      <p class="muted" style="margin:.25rem 0 .6rem">These reports have NOT reached the server yet. They will retry safely with their original idempotency key.</p>
      <ul class="tickets">${pending.map(p => `<li style="padding:.75rem 1rem">
        <div class="row" style="justify-content:space-between">
          <strong>${esc(String(p.payload?.raw_text || "").slice(0, 90) || "Pending grievance")}</strong>
          <span class="tag badge-warn">${esc(statusLabelMap[p.status] || "Submission pending")}</span>
        </div>
        <div class="muted" style="font-size:.8rem;margin-top:.25rem">Key: ${esc(p.idempotency_key)} · Saved ${esc(date(p.created_at))}${p.last_error ? ` · ${esc(p.last_error)}` : ""}</div>
      </li>`).join("")}</ul>
    </div>` : ""}
    ${drafts.length ? `<div class="panel" style="margin:.75rem 0">
      <h3 style="margin-bottom:.5rem">Saved Unfinished Drafts (${drafts.length})</h3>
      <ul class="tickets">${drafts.map(d => `<li style="padding:.75rem 1rem">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div>
            <strong>${esc((d.raw_text || "").slice(0, 80) || "(No description yet)")}</strong>
            <div class="muted" style="font-size:.8rem">Draft saved • ${esc(date(d.last_saved_at))} · ${esc(d.taluka || "Nanded")}</div>
          </div>
          <div class="row">
            <button type="button" class="ghost" data-resume-draft="${esc(d.draft_id)}" style="padding:.35rem .8rem;min-height:0">Resume</button>
            <button type="button" class="ghost" data-del-draft="${esc(d.draft_id)}" style="padding:.35rem .8rem;min-height:0;color:var(--bad)">Delete</button>
          </div>
        </div>
      </li>`).join("")}</ul>
    </div>` : ""}
    ${notifs.length ? `<div class="panel" style="margin:.75rem 0">
      <h3 style="margin-bottom:.5rem">Follow-ups &amp; Reminders (${notifs.length} unread)</h3>
      <ul class="tickets">${notifs.map(n => `<li style="padding:.75rem 1rem">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div>
            <strong>${esc(n.title)}</strong>
            <div class="muted" style="font-size:.85rem">${esc(n.message)}</div>
          </div>
          <button type="button" class="ghost" data-read-notif="${esc(n.id)}" style="padding:.35rem .8rem;min-height:0">Mark read</button>
        </div>
      </li>`).join("")}</ul>
    </div>` : ""}
  `;

  const retryBtn = $("#retryPendingAll", targetEl);
  if (retryBtn) retryBtn.onclick = () => busy(retryBtn, async () => {
    const res = await SukrutOffline.retryPendingSubmissions(uid);
    const okCount = res.filter(r => r.ok).length;
    if (okCount) toast(`Synced ${okCount} pending grievance(s) successfully.`);
    else toast("Still unable to reach the server. Pending submissions remain saved.");
    render();
  });

  targetEl.querySelectorAll("[data-resume-draft]").forEach(btn => {
    btn.onclick = () => {
      activeDraftId = btn.dataset.resumeDraft;
      mode = "type";
      location.hash = "file";
    };
  });

  targetEl.querySelectorAll("[data-del-draft]").forEach(btn => {
    btn.onclick = async () => {
      await SukrutOffline.deleteDraftEverywhere(btn.dataset.delDraft, Boolean(session.user));
      toast("Draft deleted.");
      renderCitizenConnectivityPanels(targetEl);
    };
  });

  targetEl.querySelectorAll("[data-read-notif]").forEach(btn => {
    btn.onclick = async () => {
      await api.markNotifRead(btn.dataset.readNotif).catch(() => undefined);
      renderCitizenConnectivityPanels(targetEl);
    };
  });
}

function dashView() {
  app.innerHTML = `<section class="dash-hero">
      <h1>Namaste, ${esc(session.user.name)}</h1>
      <p class="lead">File a complaint by voice or text, or track your recent reports.</p>
      <div class="modes">
        <a href="#file" data-mode="speak" class="mode talk"><span class="mode-ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/></svg></span><b>Talk</b><small>Speak and get a letter written for you</small></a>
        <a href="#file" data-mode="type" class="mode"><span class="mode-ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg></span><b>Type</b><small>Write it in your own words</small></a>
      </div>
    </section>
    <section id="dash-connectivity"></section>
    <section class="dash-overview">
      <h2>Your complaints</h2>
      <div id="chart"></div>
    </section>
    <section class="dash-recent">
      <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.6rem">
        <h2 style="margin:0;font-size:1.15rem">Recent complaints</h2>
        <a href="#mine" class="muted" style="font-size:.88rem;font-weight:600">View all →</a>
      </div>
      <div id="recent"></div>
    </section>
    <section class="dash-services"><h2>What you can report</h2>${serviceList()}</section>`;
  app.querySelectorAll("[data-mode]").forEach(a => (a.onclick = () => (mode = a.dataset.mode)));
  app.querySelectorAll("[data-service]").forEach(a => (a.onclick = () => (prefillService = a.dataset.service)));
  renderCitizenConnectivityPanels($("#dash-connectivity"));
  const chartBox = $("#chart"), recentBox = $("#recent");
  load(chartBox, async () => {
    const tickets = (await api.mine()).tickets || [];
    if (window.SukrutOffline) SukrutOffline.setLastSyncedAt();
    const active = tickets.filter(t => !done(t)).length;
    const overdue = tickets.filter(t => !done(t) && Date.parse(t.sla_deadline) < Date.now()).length;
    const solved = tickets.filter(done).length;
    chartBox.innerHTML = `<div class="dash-chart-row">${donut(tickets)}
      <div class="mini-stats">
        <div><b>${active}</b><span>Active</span></div>
        <div><b class="${overdue ? "CRITICAL" : ""}">${overdue}</b><span>Overdue</span></div>
        <div><b class="LOW">${solved}</b><span>Solved</span></div>
      </div></div>`;
    if (!tickets.length) {
      recentBox.innerHTML = `<div class="panel empty-compact"><p class="muted" style="margin:0">No complaints submitted yet. Choose <b>Talk</b> or <b>Type</b> above to file your first report.</p></div>`;
    } else {
      recentBox.innerHTML = `<ul class="tickets">${tickets.slice(0, 3).map(t => `<li><button type="button" class="ticket" data-recent="${esc(t.grievance_id)}"><strong>${esc(t.summary)}</strong><span class="tag ${esc(t.status)}">${label(t.status)}</span><span class="muted">${esc(t.grievance_id)} • ${esc(t.department)}</span></button></li>`).join("")}</ul>`;
      recentBox.querySelectorAll("[data-recent]").forEach(b => (b.onclick = () => showDetail(tickets.find(t => t.grievance_id === b.dataset.recent))));
    }
  });
}
async function removeTicket(g) {
  if (!confirm(`Delete complaint ${g}? This cannot be undone.`)) return;
  try { await api.remove(g); render(); toast("Complaint deleted."); } catch (e) { toast(e.message); }
}

/* Citizen: write, review, submit */
function fileView() {
  app.innerHTML = `<div class="split"><section><h1>File a complaint</h1>
    <p class="lead">Speak or type what is wrong, where, and since when.</p>
    <h3>How do you want to file it?</h3>
    <div class="row choice"><button type="button" class="ghost" data-mode="speak" aria-pressed="false">Speak</button><button type="button" class="ghost" data-mode="type" aria-pressed="false">Type</button></div>
    <div class="panel" id="voice" hidden></div><p id="summary" class="muted"></p>
    <form id="draft" hidden>
      <div class="row"><label>Language<select name="language"><option value="en">English</option><option value="hi">हिन्दी</option><option value="mr">मराठी</option></select></label>
      <label>Taluka<select name="taluka">${TALUKAS.map(t => `<option ${t === session.user.taluka ? "selected" : ""}>${t}</option>`).join("")}</select></label></div>
      <label>Category ID<select name="category_id" id="categorySelect">${buildCategoryOptionsHtml("", true)}</select></label>
      <label id="customCategoryWrap" hidden>Describe your category<input name="custom_category" id="customCategoryInput" placeholder="Enter the category or issue type (since it is not listed above)"></label>
      <label>Area type<select name="area" required><option value="">Choose one</option><option>Urban</option><option>Rural</option></select></label>
      <label>Area or ward<input name="locality" placeholder="For example, Ward 4, near the bus stand"></label>
      <label>Your complaint<textarea name="raw_text" required></textarea></label>
      <p class="muted" style="font-size:.84rem;margin:-.4rem 0 .85rem">Your complaint will be automatically translated into English for official processing.</p>
      <label>Optional photo attachment (uploaded to storage on submit)<input type="file" id="draftAttachment" accept="image/jpeg,image/png,image/webp"><span id="draftAttachInfo" class="muted" style="display:block;font-size:.82rem;margin-top:.25rem"></span></label>
      <div class="draft-bar">
        <span id="draftStatus">Auto-save ready</span>
        <button type="button" class="ghost" id="saveDraftNow" style="padding:.35rem .85rem;min-height:0">Save draft</button>
      </div>
      <div id="resumeBanner"></div>
      <div class="row"><button>Review complaint</button><button type="button" class="ghost" id="queueDirect">Submit / Save Offline</button></div>
    </form></section>
    <section id="review" class="panel review-sticky" aria-live="polite"><h2>Review</h2><p class="muted">The department, priority and deadline will appear here before anything is submitted.</p>
      <ol class="review-steps"><li><b>1. Describe the issue</b><span>Pick a language, category and location.</span></li><li><b>2. Privacy &amp; routing</b><span>Personal details are masked automatically.</span></li><li><b>3. Confirm &amp; track</b><span>Submit once you verify the deadline and department.</span></li></ol></section></div>`;
  const form = $("#draft");
  if (window.SukrutI18n) {
    form.language.value = window.SukrutI18n.getLang();
    const syncFormLang = e => {
      if (!form.isConnected) return removeEventListener("sukrut:langchange", syncFormLang);
      form.language.value = e.detail?.lang || window.SukrutI18n.getLang();
    };
    addEventListener("sukrut:langchange", syncFormLang);
  }
  const categorySelect = $("#categorySelect");
  const customWrap = $("#customCategoryWrap");
  const customInput = $("#customCategoryInput");
  const draftStatus = $("#draftStatus");
  const attachInput = $("#draftAttachment");
  const attachInfo = $("#draftAttachInfo");
  let draftAttachmentMeta = {};
  let selectedAttachmentFile = null;
  let currentDraftId = activeDraftId;
  activeDraftId = null;

  const syncCustomCategory = () => {
    const isOther = categorySelect.value === OTHER_CATEGORY_VALUE;
    customWrap.hidden = !isOther;
    customInput.required = isOther;
    if (!isOther) customInput.value = "";
  };
  categorySelect.addEventListener("change", syncCustomCategory);

  if (attachInput) {
    attachInput.addEventListener("change", () => {
      const f = attachInput.files?.[0];
      if (!f) return;
      selectedAttachmentFile = f;
      draftAttachmentMeta = { name: f.name, size: f.size, type: f.type };
      attachInfo.textContent = `Ready to upload on submit: ${f.name} (${Math.round(f.size / 1024)} KB)`;
      if (f.size <= 350 * 1024) {
        const reader = new FileReader();
        reader.onload = () => {
          draftAttachmentMeta.data_url = String(reader.result || "");
          triggerAutoSave();
        };
        reader.readAsDataURL(f);
      } else {
        triggerAutoSave();
      }
    });
  }

  const collectDraftPayload = () => ({
    draft_id: currentDraftId || undefined,
    user_id: session.user?.identifier || null,
    language: form.language.value,
    taluka: form.taluka.value,
    category_id: categorySelect.value,
    custom_category: customInput.value,
    area_type: form.area.value,
    locality: form.locality.value,
    raw_text: form.raw_text.value,
    attachment_meta: draftAttachmentMeta
  });

  const persistDraftNow = async () => {
    if (!window.SukrutOffline || !form.isConnected) return;
    const p = collectDraftPayload();
    if (!p.raw_text.trim() && !p.locality.trim() && !p.category_id) return;
    const saved = await SukrutOffline.saveDraftEverywhere(p, Boolean(session.user));
    currentDraftId = saved.draft_id;
    if (draftStatus.isConnected) {
      draftStatus.textContent = `Draft saved • ${date(saved.last_saved_at)}`;
    }
  };

  let saveTimer = null;
  const triggerAutoSave = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(persistDraftNow, 900);
  };
  form.addEventListener("input", triggerAutoSave);
  form.addEventListener("change", triggerAutoSave);
  window.addEventListener("pagehide", persistDraftNow, { once: true });
  $("#saveDraftNow").onclick = async () => {
    await persistDraftNow();
    toast("Draft saved.");
  };

  const applyDraftToForm = d => {
    currentDraftId = d.draft_id;
    if (d.language) form.language.value = d.language;
    if (d.taluka) form.taluka.value = d.taluka;
    if (d.category_id) categorySelect.value = d.category_id;
    syncCustomCategory();
    if (d.custom_category) customInput.value = d.custom_category;
    if (d.area_type) form.area.value = d.area_type;
    if (d.locality) form.locality.value = d.locality;
    if (d.raw_text) form.raw_text.value = d.raw_text;
    if (d.attachment_meta?.name) {
      draftAttachmentMeta = d.attachment_meta;
      attachInfo.textContent = d.attachment_meta.data_url
        ? `Restored attachment: ${d.attachment_meta.name}`
        : `Draft referenced "${d.attachment_meta.name}" — please re-select the photo file before submitting (files over 350 KB aren't cached offline).`;
    }
    draftStatus.textContent = `Resumed draft • saved ${date(d.last_saved_at)}`;
    choose("type");
  };

  if (window.SukrutOffline) {
    SukrutOffline.listAllDrafts(Boolean(session.user), session.user?.identifier || null).then(drafts => {
      if (!form.isConnected || !drafts.length) return;
      if (currentDraftId) {
        const match = drafts.find(x => x.draft_id === currentDraftId);
        if (match) applyDraftToForm(match);
      } else {
        const latest = drafts[0];
        $("#resumeBanner").innerHTML = `<div class="conn-banner ok" style="margin:.4rem 0">
          <div class="row" style="justify-content:space-between;align-items:center">
            <span>Unfinished draft from ${esc(date(latest.last_saved_at))}</span>
            <button type="button" class="ghost" id="resumeLatestBtn" style="padding:.3rem .75rem;min-height:0">Resume draft</button>
          </div>
        </div>`;
        $("#resumeLatestBtn").onclick = () => {
          applyDraftToForm(latest);
          $("#resumeBanner").innerHTML = "";
        };
      }
    });
  }
  if (prefillService === "charging") {
    categorySelect.value = OTHER_CATEGORY_VALUE;
    syncCustomCategory();
    customInput.value = "EV charging station issue";
  }
  prefillService = null;
  refreshCategoriesFromApi().then(() => {
    if (!form.isConnected) return;
    const prev = categorySelect.value;
    categorySelect.innerHTML = buildCategoryOptionsHtml(prev, true);
    syncCustomCategory();
  });
  const choose = mode => {
    app.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", b.dataset.mode === mode));
    $("#voice").hidden = mode !== "speak";
    form.hidden = mode !== "type" && !form.raw_text.value;
  };
  app.querySelectorAll("[data-mode]").forEach(b => (b.onclick = () => choose(b.dataset.mode)));
  recorder($("#voice"), (r, language) => {
    form.hidden = false;
    form.raw_text.value = r.transcript || r.masked_text || "";
    $("#voice").scrollIntoView();
    form.language.value = language;
    $("#summary").textContent = r.summary ? "Summary: " + r.summary : "";
    clearReview();
  });
  choose(mode);
  // An edited complaint needs a new review, so the old one is removed.
  let version = 0;
  const clearReview = () => { version++; $("#review").innerHTML = `<h2>Review</h2><p class="muted">Select “Review complaint” to see the result.</p>`; };
  form.addEventListener("input", clearReview);
  form.addEventListener("change", clearReview);
  const queueOfflineSubmission = async (payload, idemKey, reasonMsg) => {
    const rec = await SukrutOffline.addPendingSubmission({
      idempotency_key: idemKey,
      user_id: session.user?.identifier || null,
      payload
    });
    $("#review").innerHTML = `<h2>Submission Pending</h2>
      <div class="conn-banner">
        <strong>${navigator.onLine ? "Submission Pending" : "Waiting for Internet"}</strong>
        <p style="margin:.4rem 0 0">${esc(reasonMsg)}</p>
        <p class="muted" style="margin:.4rem 0 0;font-size:.85rem">Idempotency Key: <code>${esc(rec.idempotency_key)}</code></p>
      </div>
      <div class="row"><button type="button" id="retryNowBtn">Retry submission now</button><a class="ghost" href="#mine" style="padding:.6rem 1rem;border:1px solid var(--line);border-radius:99px;text-decoration:none">View pending queue</a></div>`;
    $("#retryNowBtn").onclick = e => busy(e.target, async () => {
      const res = await SukrutOffline.retryPendingSubmissions(session.user?.identifier || null);
      const hit = res.find(r => r.idempotency_key === rec.idempotency_key && r.ok);
      if (hit) {
        toast(`Complaint ${hit.response.grievance_id} submitted successfully!`);
        location.hash = "mine";
      } else {
        toast("Still waiting for connection. Saved safely in offline queue.");
      }
    });
  };

  const uploadSelectedIssuePhoto = async (grievanceId) => {
    let photoToUpload = selectedAttachmentFile || attachInput?.files?.[0] || null;
    if (!photoToUpload && draftAttachmentMeta?.data_url) {
      try {
        const blob = await (await fetch(draftAttachmentMeta.data_url)).blob();
        photoToUpload = new File(
          [blob],
          draftAttachmentMeta.name || "issue.jpg",
          { type: draftAttachmentMeta.type || blob.type || "image/jpeg" }
        );
      } catch (e) {
        console.warn("[Sukrut Upload] Could not restore draft photo:", e);
      }
    }
    if (!photoToUpload) {
      console.info("[Sukrut Upload] No photo attached for", grievanceId);
      return "";
    }
    console.info("[Sukrut Upload] Uploading", photoToUpload.name, photoToUpload.size, "bytes for", grievanceId);
    try {
      const det = await api.detail(grievanceId).catch(() => null);
      const fd = new FormData();
      fd.append("file", photoToUpload, photoToUpload.name || "issue.jpg");
      fd.append("purpose", "ISSUE");
      fd.append("rev", String(det?.rev ?? 1));
      const idem = (window.crypto && crypto.randomUUID)
        ? crypto.randomUUID()
        : `issue-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const up = await api.uploadCaseImage(grievanceId, fd, idem);
      console.info("[Sukrut Upload] Stored attachment:", up?.attachment_id, up?.scan_status);
      if (up?.attachment_id) await api.scanAttachment(up.attachment_id);
      return " Photo uploaded & scanned.";
    } catch (upErr) {
      console.error("[Sukrut Upload] Failed:", upErr);
      return ` (Photo upload failed: ${upErr.message})`;
    }
  };

  $("#queueDirect").onclick = () => {
    if (!form.raw_text.value.trim()) return toast("Please enter your complaint first.");
    const idemKey = SukrutOffline.generateKey("idem");
    const chosenCat = categorySelect.value && categorySelect.value !== OTHER_CATEGORY_VALUE ? getCategoryById(categorySelect.value) : null;
    const offlinePayload = {
      raw_text: form.raw_text.value.trim(),
      language: form.language.value,
      taluka: form.taluka.value,
      category_id: chosenCat ? chosenCat.category_id : "",
      department: chosenCat ? chosenCat.department_name : "",
      locality: `${form.area.value || "Area"}: ${form.locality.value || "Not given"}`,
      draft_id: currentDraftId || undefined,
      needs_offline_draft: true
    };
    if (!navigator.onLine) {
      queueOfflineSubmission(offlinePayload, idemKey, "You are offline. Your grievance has NOT been submitted yet — it is saved in IndexedDB and will auto-retry when internet returns.");
      return;
    }
    busy($("#queueDirect"), async () => {
      try {
        const d = await api.draft({ raw_text: offlinePayload.raw_text, language: offlinePayload.language, taluka: offlinePayload.taluka });
        const finalPayload = {
          ...d,
          category_id: offlinePayload.category_id || d.category_id,
          department: offlinePayload.department || d.department,
          raw_text: offlinePayload.raw_text,
          language: offlinePayload.language,
          locality: offlinePayload.locality,
          draft_id: currentDraftId || undefined
        };
        const r = await api.submit(finalPayload, idemKey);
        const photoNote = await uploadSelectedIssuePhoto(r.grievance_id);
        if (currentDraftId) await SukrutOffline.deleteDraftEverywhere(currentDraftId, Boolean(session.user));
        SukrutOffline.setLastSyncedAt(r.last_synced_at);
        toast(`Complaint ${r.grievance_id} submitted successfully.${photoNote}`);
        location.hash = "mine";
      } catch (err) {
        if (isNetworkFailure(err)) {
          await queueOfflineSubmission(offlinePayload, idemKey, "Connection lost while submitting. Saved locally with your idempotency key — retrying will NOT create a duplicate.");
        } else {
          throw err;
        }
      }
    });
  };

  onSubmit(form, async data => {
    const asked = version;
    const selectedCategory = (data.category_id || "").trim();
    const customCategory = (data.custom_category || "").trim();
    const isOther = selectedCategory === OTHER_CATEGORY_VALUE;
    if (isOther && !customCategory) {
      customInput.focus();
      throw new Error("Please describe your category since it is not in the listed options.");
    }
    const rawTextForApi = isOther
      ? `[Custom Category: ${customCategory}] ${data.raw_text}`
      : data.raw_text;
    const draftPayload = { raw_text: rawTextForApi, language: data.language, taluka: data.taluka };
    if (selectedCategory && !isOther) draftPayload.category_id = selectedCategory;

    const submissionIdemKey = SukrutOffline.generateKey("idem");
    let d;
    try {
      d = await api.draft(draftPayload);
    } catch (err) {
      if (isNetworkFailure(err)) {
        await queueOfflineSubmission(
          {
            ...draftPayload,
            category_id: isOther ? OTHER_FALLBACK_CATEGORY_ID : (selectedCategory || ""),
            locality: `${data.area}: ${data.locality || "Not given"}`,
            draft_id: currentDraftId || undefined,
            needs_offline_draft: true
          },
          submissionIdemKey,
          "You appear to be offline or the server is unreachable. Your grievance has NOT reached the server yet and is queued locally."
        );
        return;
      }
      throw err;
    }
    if (asked !== version || !form.isConnected) return;

    const chosenCat = selectedCategory && !isOther ? getCategoryById(selectedCategory) : null;
    const effectiveCategoryId = isOther ? OTHER_FALLBACK_CATEGORY_ID : (selectedCategory || d.category_id);
    const effectiveCatMeta = getCategoryById(effectiveCategoryId);
    const effectiveDepartment = isOther
      ? (effectiveCatMeta?.department_name || "District Grievance Coordination Cell")
      : (chosenCat?.department_name || d.department);
    const effectiveSummary = isOther && !String(d.summary || "").includes(customCategory)
      ? `[Custom Category: ${customCategory}] ${d.summary}`
      : d.summary;
    const categoryDisplay = isOther
      ? `Other — ${customCategory} (routed to ${effectiveCategoryId}: ${effectiveDepartment})`
      : `${effectiveCategoryId}${effectiveCatMeta?.subcategory_name ? ` — ${effectiveCatMeta.subcategory_name}` : ""}`;

    const plannedTasks = Array.isArray(d.planned_tasks) ? d.planned_tasks : [];
    const routedDisplay = plannedTasks.length >= 2
      ? plannedTasks.map(pt => pt.department_name).join(" • ")
      : effectiveDepartment;
    const plannedTasksHtml = plannedTasks.length >= 2
      ? `<h3>Linked departments (${plannedTasks.length} tasks)</h3>
         <div class="hs-cards" style="margin-bottom:.9rem">${plannedTasks.map(pt => {
        const cls = pt.status === "BLOCKED" ? "ev-NEEDS_MORE_EVIDENCE" : "badge-info";
        const depNames = Array.isArray(pt.blocked_by_departments) && pt.blocked_by_departments.length
          ? pt.blocked_by_departments.join(" AND ")
          : (pt.blocked_by_department || "");
        return `<div class="ev-card" style="padding:.65rem .85rem">
             <div class="row" style="justify-content:space-between;align-items:baseline">
               <strong>${esc(pt.task_id ? `${pt.task_id}: ` : "")}${esc(pt.department_name)} (${esc(pt.department_id)})</strong>
               <span class="ev-badge ${cls}">${label(pt.status)}</span>
             </div>
             <div class="muted" style="font-size:.84rem;margin-top:.15rem">${esc(pt.title)}</div>
             ${depNames ? `<div class="tk-block" style="margin-top:.25rem">Waits for ${esc(depNames)} to finish first</div>` : `<div class="muted" style="font-size:.78rem;margin-top:.15rem">Can start in parallel</div>`}
             ${pt.readiness_condition ? `<div class="muted" style="font-size:.78rem;margin-top:.15rem">Readiness condition: <b>${esc(pt.readiness_condition)}</b></div>` : ""}
           </div>`;
      }).join("")}</div>`
      : "";

    const pendingPhoto = selectedAttachmentFile || attachInput?.files?.[0] || (draftAttachmentMeta?.data_url ? draftAttachmentMeta : null);
    const photoPreviewHtml = pendingPhoto
      ? `<p class="muted" style="font-size:.86rem">Photo to upload on submit: <strong>${esc(pendingPhoto.name || "issue.jpg")}</strong> (${Math.round((pendingPhoto.size || 0) / 1024)} KB)</p>`
      : `<p class="muted" style="font-size:.86rem">Photo to upload on submit: <em>None attached</em></p>`;

    const showTxPreview = d.original_language && d.original_language !== "English";
    const origComplaintDisplay = d.original_complaint_text || data.raw_text;
    const txPreviewHtml = showTxPreview
      ? (d.translation_status === "COMPLETED" && d.translated_complaint_text
        ? `<h3>English translation <span class="tag LOW">Translation status: Completed</span></h3><div class="box">${esc(d.translated_complaint_text)}</div>`
        : `<div class="conn-banner" style="margin:.6rem 0"><strong>Translation status: Unavailable (${esc(d.translation_status || "FAILED_FALLBACK")})</strong> — Automatic English translation could not be completed right now. Your original ${esc(d.original_language)} complaint is preserved and will be translated when the service is available.</div>`)
      : "";

    $("#review").innerHTML = `<h2>Review</h2><div class="routed">Will be sent to${plannedTasks.length >= 2 ? ` (${plannedTasks.length} departments)` : ""}<b>${esc(routedDisplay)}</b>${esc(data.locality || "Area not given")}, ${esc(data.taluka)} taluka</div><p>${esc(effectiveSummary)}</p>
      ${d.duplicate_count ? `<p class="same">${esc(d.duplicate_count)} earlier report(s) of this type in your taluka.</p>` : ""}
      <dl><dt>Category</dt><dd>${esc(categoryDisplay)}</dd>
      <dt>Policy</dt><dd>${esc(d.policy_version || "V1")}</dd>
      <dt>Priority</dt><dd class="${esc(d.priority)}">${label(d.priority)}</dd>
      <dt>Target time</dt><dd>${esc(d.estimated_sla_hours)} hours</dd></dl>
      ${photoPreviewHtml}
      ${plannedTasksHtml}
      ${showTxPreview ? `<h3>Your original complaint (${esc(d.original_language)})</h3><div class="box">${esc(origComplaintDisplay)}</div>` : ""}
      ${txPreviewHtml}
      ${!showTxPreview ? `<h3>Text with personal details masked</h3><div class="box">${esc(d.masked_text)}</div>` : ""}
      <button id="send">Submit complaint</button>`;
    $("#send").onclick = e => busy(e.target, async () => {
      const { duplicate_count, similar_cases, planned_tasks, policy_version, is_multi_department, ...fields } = d;
      const submitBody = {
        ...fields,
        category_id: effectiveCategoryId,
        department: effectiveDepartment,
        summary: effectiveSummary,
        raw_text: rawTextForApi,
        language: data.language,
        locality: `${data.area}: ${data.locality || "Not given"}`,
        draft_id: currentDraftId || undefined,
        confidence: typeof d.confidence === "number" ? d.confidence : undefined,
        draft_source: d.draft_source || undefined,
        secondary_category_id: d.secondary_category_id || undefined,
        ai_planned_tasks: Array.isArray(planned_tasks) && planned_tasks.length >= 2 ? planned_tasks : undefined
      };
      try {
        const r = await api.submit(submitBody, submissionIdemKey);
        const photoNote = await uploadSelectedIssuePhoto(r.grievance_id);
        if (currentDraftId) await SukrutOffline.deleteDraftEverywhere(currentDraftId, Boolean(session.user));
        SukrutOffline.setLastSyncedAt(r.last_synced_at);
        toast(`Complaint ${r.grievance_id} submitted.${photoNote}`);
        location.hash = "mine";
      } catch (err) {
        if (isNetworkFailure(err)) {
          await queueOfflineSubmission(
            submitBody,
            submissionIdemKey,
            "Connection dropped during submission. Saved safely with your original idempotency key — retrying will NOT create a duplicate."
          );
        } else {
          throw err;
        }
      }
    });
  });
}

/* Lists */
const done = t => ["RESOLVED", "CLOSED"].includes(t.status);
function deadline(t) {
  if (!t.sla_deadline || done(t)) return "";
  const start = Date.parse(t.created_at), end = Date.parse(t.sla_deadline), left = end - Date.now();
  const used = Math.min(100, Math.max(3, ((Date.now() - start) / (end - start)) * 100 || 100));
  const hours = Math.ceil(Math.abs(left) / 36e5);
  return `<span class="muted">${left < 0 ? `Overdue by ${hours} h` : `${hours} h left`}</span><span class="sla ${left < 0 ? "late" : ""}"><i style="width:${used}%"></i></span>`;
}
const row = t => {
  const isStaff = ["OFFICER", "DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"].includes(session.user?.role);
  const conflictBadge = isStaff && t.has_conflict
    ? ` <span class="pa-chip pa-chip-rem" title="${esc(t.conflict_reason || "Conflict review required")}">Conflict</span>`
    : "";
  const assignMeta = isStaff
    ? (t.assigned_role === "DUTY_OFFICER" && t.assigned_officer
      ? ` · <span class="LOW">Assigned: ${esc(t.assigned_officer)}</span>`
      : t.assigned_role === "SUPERVISOR"
        ? ` · <span class="MEDIUM">Awaiting supervisor assignment</span>`
        : ` · <span class="muted">Unassigned</span>`)
    : "";
  const reasonLine = isStaff && t.has_conflict && t.conflict_reason
    ? `<span class="muted" style="font-size:.82rem;color:#8a2c24"><b>Reason:</b> ${esc(t.conflict_reason)}</span>`
    : "";
  const multiBadge = t.is_multi_department || Number(t.total_mandatory_tasks || 0) >= 2
    ? ` <span class="pa-chip">${esc(t.completed_mandatory_tasks ?? 0)}/${esc(t.total_mandatory_tasks ?? 0)} tasks · ${esc(t.progress_percent ?? 0)}%</span>`
    : "";
  return `<li><button class="ticket" data-id="${esc(t.grievance_id)}">
  <strong>${esc(t.summary)}${conflictBadge}${multiBadge}</strong><span class="tag ${esc(t.status)}">${esc(t.citizen_display_status || label(t.status))}</span>
  <span class="muted">${esc(t.grievance_id)}, ${esc(t.department)}, ${esc(t.taluka)}. <span class="${esc(t.priority)}">${label(t.priority)} priority</span>${assignMeta}${t.awaiting_citizen_reply ? ` · <span class="MEDIUM">Response requested</span>` : ""}${t.needs_human_attention ? ` · <span class="HIGH">Needs human attention</span>` : ""}</span>
  ${reasonLine}
  ${t.others ? `<span class="same">${t.others} other report(s) of this type in your taluka</span>` : ""}
  ${deadline(t)}</button>${session.user.role === "CITIZEN" && ["OPEN", "HUMAN_REVIEW"].includes(t.status) ? `<button type="button" class="del" data-del="${esc(t.grievance_id)}">Delete</button>` : ""}</li>`;
};
function drawList(box, tickets, empty, shown = 25) {
  box.innerHTML = tickets.length ? `<ul class="tickets">${tickets.slice(0, shown).map(row).join("")}</ul>${tickets.length > shown ? `<button type="button" class="ghost" data-more>Show more (${tickets.length - shown} left)</button>` : ""}` : `<p class="panel">${empty}</p>`;
  const more = $("[data-more]", box);
  if (more) more.onclick = () => drawList(box, tickets, empty, shown + 25);
  box.querySelectorAll("[data-del]").forEach(b => (b.onclick = () => removeTicket(b.dataset.del)));
  box.querySelectorAll("[data-id]").forEach(b => (b.onclick = () => showDetail(tickets.find(t => t.grievance_id === b.dataset.id))));
}
async function load(box, task) {
  box.innerHTML = `<p class="muted">Loading…</p>`;
  try { await task(); } catch (e) { box.innerHTML = `<p class="error">${esc(e.message)}</p>`; }
}

function mineView() {
  app.innerHTML = `<h1>My complaints</h1><div id="mine-conn"></div><div id="list"></div>`;
  renderCitizenConnectivityPanels($("#mine-conn"));
  const box = $("#list");
  load(box, async () => {
    const [mine, others] = await Promise.all([api.mine(), api.similar().catch(() => ({}))]);
    if (window.SukrutOffline) SukrutOffline.setLastSyncedAt();
    drawList(box, mine.tickets.map(t => ({ ...t, others: others[t.grievance_id] })), `You have no complaints yet. <a href="#file">File your first one</a>.`);
  });
}

function queueView() {
  const options = list => list.map(v => `<option value="${v}">${label(v)}</option>`).join("");
  const u = session.user || {};
  const roleCard = u.officer_role ? `<div class="panel" style="margin-bottom:1.25rem">
      <div class="row" style="justify-content:space-between;align-items:baseline">
        <strong>${esc(u.officer_role_label || u.officer_role)}</strong>
        <span class="tag">${esc(u.officer_role)}</span>
      </div>
      ${u.officer_department ? `<p class="muted" style="margin:.35rem 0 0">${esc(u.officer_department)}</p>` : ""}
    </div>` : "";
  app.innerHTML = `<h1>Complaint queue</h1>${roleCard}<div id="counts"></div>
    <div id="officer-ev-pending"></div>
    <div id="officer-conn" class="panel" style="margin:1rem 0"></div>
    <div id="officer-tasks" class="panel" style="margin:1rem 0"></div>
    <div id="officer-hotspots" class="panel" style="margin:1rem 0"></div>
    <div class="row"><label>Search<input id="search" type="search" placeholder="ID, summary or department"></label>
    <label>Status<select id="status"><option value="">All</option>${options(["OPEN", "IN_PROGRESS", "HUMAN_REVIEW", "RESOLVED", "CLOSED"])}</select></label>
    <label>Priority<select id="priority"><option value="">All</option>${options(["CRITICAL", "HIGH", "MEDIUM", "LOW"])}</select></label>
    <label>Attention<select id="attention"><option value="">All</option><option value="urgent">Needs human attention</option><option value="awaiting">Awaiting citizen response</option><option value="silent">No citizen response</option><option value="overdue">Overdue</option></select></label></div><div id="list"></div>`;
  const box = $("#list");
  let tickets = [];
  const filter = () => {
    const q = $("#search").value.toLowerCase(), s = $("#status").value, p = $("#priority").value, a = $("#attention").value;
    drawList(box, tickets.filter(t => {
      if (s && t.status !== s) return false;
      if (p && t.priority !== p) return false;
      if (a === "urgent" && !t.needs_human_attention && t.status !== "HUMAN_REVIEW") return false;
      if (a === "awaiting" && !t.awaiting_citizen_reply) return false;
      if (a === "silent" && (!t.awaiting_citizen_reply || t.last_citizen_response_at)) return false;
      if (a === "overdue" && (done(t) || !(Date.parse(t.sla_deadline) < Date.now()))) return false;
      return `${t.grievance_id} ${t.summary} ${t.department}`.toLowerCase().includes(q);
    }), "No complaints match these filters.");
  };
  const loadOverview = async () => {
    const ovBox = $("#officer-conn");
    try {
      const ov = await api.connectivityOverview();
      if (!ovBox.isConnected) return;
      const c = ov.counts || {};
      ovBox.innerHTML = `<div class="row" style="justify-content:space-between;align-items:center">
        <h3 style="margin:0">Silent Citizens &amp; Urgent Escalations</h3>
        <div class="row">
          <select id="sweepHours" style="width:auto;margin:0;min-height:36px;padding:.3rem .6rem"><option value="0">Current time</option><option value="24">Simulate +24h</option><option value="48">Simulate +48h</option><option value="72">Simulate +72h</option><option value="96">Simulate +96h</option><option value="120">Simulate +120h</option><option value="168">Simulate +168h (7d)</option></select>
          <button type="button" class="ghost" id="runSweepBtn" style="padding:.35rem .85rem;min-height:36px">Run reminder sweep</button>
        </div>
      </div>
      <div class="conn-grid">
        <div class="conn-stat"><b class="HIGH">${esc(c.needs_human_attention ?? 0)}</b><span>Needs human attention</span></div>
        <div class="conn-stat"><b class="MEDIUM">${esc(c.awaiting_citizen_response ?? 0)}</b><span>Awaiting citizen reply</span></div>
        <div class="conn-stat"><b>${esc(c.no_citizen_response ?? 0)}</b><span>No citizen response</span></div>
        <div class="conn-stat"><b class="${c.overdue ? "CRITICAL" : ""}">${esc(c.overdue ?? 0)}</b><span>Overdue</span></div>
        <div class="conn-stat"><b>${esc(c.total_reminders_sent ?? 0)}</b><span>Reminders sent</span></div>
      </div>`;
      $("#runSweepBtn").onclick = e => busy(e.target, async () => {
        const hrs = Number($("#sweepHours").value || 0);
        const res = await api.checkFollowups(hrs);
        const escIds = Array.isArray(res.escalated_tickets) && res.escalated_tickets.length
          ? ` — Escalated: ${res.escalated_tickets.slice(0, 5).join(", ")}${res.escalated_tickets.length > 5 ? ` (+${res.escalated_tickets.length - 5} more)` : ""}`
          : "";
        toast(`Sweep complete (+${hrs}h): ${res.reminders_sent_count} reminder(s), ${res.escalated_count} escalation(s)${escIds}.`);
        queueView();
      });
    } catch {
      ovBox.innerHTML = `<p class="muted" style="margin:0">Connectivity overview unavailable.</p>`;
    }
  };
  load(box, async () => {
    tickets = (await api.queue({})).tickets;
    const late = tickets.filter(t => !done(t) && Date.parse(t.sla_deadline) < Date.now()).length;
    $("#counts").innerHTML = donut(tickets) + `<p class="muted">${late} overdue</p>`;
    filter();
  });
  loadOverview();
  if (window.renderPendingEvidenceBanner) window.renderPendingEvidenceBanner($("#officer-ev-pending"));
  if (window.renderTasksPanel) window.renderTasksPanel($("#officer-tasks"));
  if (window.renderHotspotsPanel) window.renderHotspotsPanel($("#officer-hotspots"));
  ["#search", "#status", "#priority", "#attention"].forEach(s => ($(s).oninput = filter));
}

/* Detail, history, officer update and citizen dispute */
async function showDetail(t) {
  const officer = ["OFFICER", "DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"].includes(session.user?.role);
  dialog.innerHTML = `<div class="row" style="justify-content:space-between"><h2>${esc(t.grievance_id)}</h2><button class="ghost" id="close">Close</button></div>
    <p>${esc(t.summary)}</p><div class="box">${esc(t.translated_complaint_text || t.masked_text)}</div>
    ${t.original_complaint_text && t.original_language && t.original_language !== "English" ? `<details style="margin-bottom:.85rem"><summary class="muted" style="cursor:pointer;font-size:.86rem">View original complaint (${esc(t.original_language)} · ${esc(t.translation_status || "COMPLETED")})</summary><div class="box" style="margin-top:.4rem">${esc(t.original_complaint_text)}</div></details>` : ""}
    <dl><dt>Status</dt><dd>${label(t.status)}</dd><dt>Department</dt><dd>${esc(t.department)}</dd>
    <dt>Filed</dt><dd>${date(t.created_at)}</dd><dt>Deadline</dt><dd>${date(t.sla_deadline)}</dd>
    <dt>Policy Version</dt><dd><span id="detPolicyVer">${esc(t.policy_version || "V1")}</span></dd>
    <dt>Escalation</dt><dd id="detEscLevel">Level ${esc(t.escalation_level ?? 0)} (${esc(label(t.escalation_owner_role || "DUTY_OFFICER"))})</dd>
    ${officer ? `<dt>Citizen</dt><dd>${esc(t.citizen_name)}, ${esc(t.citizen_mobile)}</dd>` : ""}
    ${officer ? `<dt>Assigned To</dt><dd id="detAssigned">${esc(t.assigned_officer || "Unassigned")} ${t.assigned_role ? `<span class="pa-chip">${esc(t.assigned_role)}</span>` : ""}</dd>` : ""}
    ${officer && (t.ai_suggested_department || t.ai_suggested_department_id) ? `<dt>AI Suggestion</dt><dd id="detAiSug">${esc(t.ai_suggested_department || t.ai_suggested_department_id)} (${t.ai_confidence !== null && t.ai_confidence !== undefined ? `${Math.round(Number(t.ai_confidence) * 100)}%` : "N/A"})</dd>` : ""}
    ${officer && t.has_conflict ? `<dt>Review Reason</dt><dd><span class="pa-chip pa-chip-rem">${esc(t.supervisor_queue_category || "Conflict")}</span> ${esc(t.conflict_reason || "Supervisor review required")}</dd>` : ""}
    ${t.resolution_notes ? `<dt>Resolution</dt><dd>${esc(t.resolution_notes)}</dd>` : ""}</dl>
    <div id="supervisorAssignBox"></div>
    <div id="dutyIncorrectBox"></div>
    <div id="missingFieldsBox"></div>
    <div id="linkedTasksBox"></div>
    <div id="assignmentHistoryBox"></div>
    ${officer ? `<h3>Suggested procedure</h3><div class="box">${esc(t.suggested_sop || "None")}</div>
    <form id="update"><label>New status<select name="status">${["OPEN", "IN_PROGRESS", "HUMAN_REVIEW", "RESOLVED", "CLOSED"].map(s => `<option value="${s}" ${s === t.status ? "selected" : ""}>${label(s)}</option>`).join("")}</select></label>
    <label>Resolution notes<textarea name="resolution_notes">${esc(t.resolution_notes)}</textarea></label><button>Save update</button></form>`
      : done(t) ? `<form id="dispute"><label>Not solved? Tell us why<textarea name="reason" required></textarea></label><button>Reopen complaint</button></form>` : ""}
    <h3 style="margin-top:1.5rem">Department Task Coordination</h3>
    <div id="grievanceTasks"></div>
    <h3 style="margin-top:1.5rem">Follow-ups &amp; Reminders</h3>
    <div id="followups"></div>
    <h3 style="margin-top:1.5rem">Field Verification (Before / After Photos)</h3>
    <div id="evidence"></div>
    <h3 style="margin-top:1.5rem">History</h3><div id="history"></div>`;
  $("#close").onclick = () => dialog.close();
  if (!dialog.open) dialog.showModal();
  const saved = msg => { dialog.close(); render(); toast(msg); };
  const update = $("#update"), dispute = $("#dispute");
  if (update) onSubmit(update, async data => { await api.update(t.grievance_id, data); saved("Update saved."); });
  if (dispute) onSubmit(dispute, async data => { await api.dispute(t.grievance_id, data.reason); saved("Complaint reopened."); });
  const history = $("#history");
  const followupsBox = $("#followups");
  const tasksBox = $("#grievanceTasks");
  const evidenceBox = $("#evidence");
  if (evidenceBox && window.renderEvidencePanel) {
    window.renderEvidencePanel(evidenceBox, t.grievance_id, () => showDetail(t));
  }
  load(history, async () => {
    const d = await api.detail(t.grievance_id);
    const supAssignBox = $("#supervisorAssignBox");
    const isReviewer = ["SUPERVISOR", "SENIOR_OFFICER"].includes(session.user?.role);
    const isDutyRole = ["DUTY_OFFICER", "OFFICER"].includes(session.user?.role);
    const dutyIncBox = $("#dutyIncorrectBox");
    if (dutyIncBox && isDutyRole && !done(d)) {
      dutyIncBox.innerHTML = `<form id="reportIncorrectForm" class="ev-card" style="margin:.75rem 0">
        <strong>Report Incorrect Assignment / Request Reassignment</strong>
        <p class="muted" style="font-size:.82rem;margin:.2rem 0 .4rem">Send this complaint to the Global Supervisor for ownership review.</p>
        <label>Reason (min 5 chars)<input type="text" name="reason" required minlength="5" placeholder="e.g. This is a drainage issue, not electrical."></label>
        <button type="submit" class="ghost" style="color:var(--bad);border-color:#e3b3ae">Report Incorrect Assignment</button>
      </form>`;
      const rif = $("#reportIncorrectForm", dutyIncBox);
      if (rif) onSubmit(rif, async fd => {
        await api.reportIncorrectAssignment(t.grievance_id, fd.reason);
        saved("Sent to Global Supervisor for reassignment review.");
      });
    }
    const ahBox = $("#assignmentHistoryBox");
    if (ahBox && officer && Array.isArray(d.assignment_history) && d.assignment_history.length) {
      ahBox.innerHTML = `<h3 style="margin-top:1.25rem">Assignment History (${d.assignment_history.length})</h3>
        <div class="pa-table-wrap"><table class="pa-table">
          <thead><tr><th>When</th><th>Event</th><th>From → To</th><th>Actor</th><th>Reason</th></tr></thead>
          <tbody>${d.assignment_history.map(h => `<tr>
            <td class="pa-num">${date(h.created_at)}</td>
            <td><span class="pa-chip">${esc(h.event_type)}</span></td>
            <td>${esc(h.from_label || h.from_department_id || "—")} → <b>${esc(h.to_label || h.to_department_id || "—")}</b></td>
            <td>${esc(h.actor_label || h.actor_role || "SYSTEM")}</td>
            <td style="font-size:.82rem">${esc(h.reason || "")}</td>
          </tr>`).join("")}</tbody>
        </table></div>`;
    }
    if (supAssignBox && isReviewer) {
      try {
        const [deptRes, doRes] = await Promise.all([
          api.departments(true).catch(() => ({ departments: [] })),
          api.supervisorDutyOfficers("", t.grievance_id)
        ]);
        const depts = deptRes.departments || [];
        const allOfficers = doRes.duty_officers || [];
        const blockedIds = Array.isArray(d.blocked_duty_officer_ids) ? d.blocked_duty_officer_ids.map(Number) : [];
        const aliasMap = { D001: ["D001", "D021"], D021: ["D001", "D021"], D002: ["D002", "D022"], D022: ["D002", "D022"], D003: ["D003", "D023"], D023: ["D003", "D023"], D004: ["D004", "D026"], D026: ["D004", "D026"] };
        const buildOpts = (deptId) => {
          const dup = String(deptId || "").trim().toUpperCase();
          const allow = aliasMap[dup] || [dup];
          const matches = allOfficers.filter(o => allow.includes(String(o.department_id || "").toUpperCase()));
          if (!matches.length) return `<option value="">No active Duty Officers in ${esc(dup || "department")}</option>`;
          return `<option value="">Select duty officer…</option>` + matches.map(o => {
            const isBlocked = Boolean(o.disabled_for_ticket) || blockedIds.includes(Number(o.user_id));
            const selAttr = (!isBlocked && Number(o.user_id) === Number(d.assigned_to_user_id)) ? "selected" : "";
            return `<option value="${esc(o.user_id)}" ${isBlocked ? "disabled" : ""} ${selAttr}>${esc(o.name)} (${esc(o.department_id)} · ${esc(o.taluka || "")} · ${esc(o.active_ticket_count)} active)${isBlocked ? " — Blocked (max E4 attempts)" : ""}</option>`;
          }).join("");
        };
        const curDept = String(d.department_id || t.department_id || "").toUpperCase();
        supAssignBox.innerHTML = `<form id="supAssignForm" class="ev-card" style="margin:.75rem 0">
          <strong>Manual Assignment / Reassignment (Global Supervisor)</strong>
          ${blockedIds.length ? `<div class="muted" style="font-size:.82rem;margin-top:.2rem">Officers blocked after 5 failed E4 attempts cannot be reassigned to this ticket.</div>` : ""}
          <div class="row" style="align-items:end;margin-top:.35rem;flex-wrap:wrap">
            <label style="flex:1;min-width:180px;margin:0">Department<select name="department_id" id="detSupDept" required>
              ${depts.length ? depts.map(dp => `<option value="${esc(dp.department_id)}" ${!dp.is_active ? "disabled" : ""} ${dp.department_id === curDept ? "selected" : ""}>${esc(dp.department_id)} — ${esc(dp.department_name)}${dp.is_active ? "" : " (INACTIVE)"}</option>`).join("") : `<option value="${esc(curDept)}">${esc(curDept)}</option>`}
            </select></label>
            <label style="flex:1;min-width:200px;margin:0">Duty Officer<select name="duty_officer_user_id" id="detSupOfficer" required>${buildOpts(curDept)}</select></label>
          </div>
          <label style="margin-top:.4rem">Remarks / Reason<input type="text" name="note" placeholder="Assignment or conflict resolution reason"></label>
          <button type="submit" style="margin-top:.4rem">Assign / Reassign</button>
        </form>`;
        const detDept = $("#detSupDept", supAssignBox);
        const detOff = $("#detSupOfficer", supAssignBox);
        if (detDept && detOff) detDept.onchange = () => { detOff.innerHTML = buildOpts(detDept.value); };
        const saf = $("#supAssignForm", supAssignBox);
        if (saf) onSubmit(saf, async fd => {
          await api.assignTicketToDutyOfficer(t.grievance_id, fd.duty_officer_user_id, fd.note || "", fd.department_id || curDept, d.rev ?? null);
          saved("Complaint assigned to Duty Officer.");
        });
      } catch {
        supAssignBox.innerHTML = "";
      }
    }
    const pvEl = $("#detPolicyVer"), escEl = $("#detEscLevel"), mfBox = $("#missingFieldsBox"), ltBox = $("#linkedTasksBox");
    if (ltBox) {
      const lTasks = d.linked_tasks || [];
      if (lTasks.length) {
        ltBox.innerHTML = `<h3 style="margin-top:1.25rem">Linked Department Tasks (${lTasks.length})</h3>
          <div class="hs-cards">${lTasks.map(tk => {
          const cls = tk.status === "COMPLETED" ? "badge-ok" : tk.status === "BLOCKED" ? "ev-NEEDS_MORE_EVIDENCE" : tk.status === "ESCALATED" ? "ev-SUSPICIOUS" : "badge-info";
          return `<div class="ev-card" style="padding:.7rem .9rem">
              <div class="row" style="justify-content:space-between;align-items:baseline">
                <strong>${esc(tk.task_id)}: ${esc(tk.title)}</strong>
                <span class="ev-badge ${cls}">${label(tk.status)}</span>
              </div>
              <div class="muted" style="font-size:.84rem;margin-top:.2rem">${esc(tk.department_name)} (${esc(tk.department_id)}) · Due ${date(tk.deadline)}</div>
              ${tk.blocked_by?.length ? `<div class="tk-block" style="margin-top:.3rem">Waiting on: ${tk.blocked_by.map(b => `${esc(b.task_id)} (${esc(b.department_name)})`).join(", ")}</div>` : `<div class="muted" style="font-size:.78rem;margin-top:.2rem">Ready to execute in parallel</div>`}
            </div>`;
        }).join("")}</div>`;
      } else {
        ltBox.innerHTML = "";
      }
    }
    if (tasksBox && window.renderGrievanceTasks) {
      window.renderGrievanceTasks(tasksBox, d, officer, () => showDetail(t));
    }
    if (update && Array.isArray(d.mandatory_tasks_remaining) && d.mandatory_tasks_remaining.length > 0) {
      const stSel = update.querySelector("select[name='status']");
      if (stSel) {
        stSel.querySelectorAll("option").forEach(opt => {
          if (["RESOLVED", "CLOSED"].includes(opt.value)) {
            opt.disabled = true;
            opt.textContent = `${label(opt.value)} (locked: ${d.mandatory_tasks_remaining.length} task(s) remaining)`;
          }
        });
      }
      const btn = update.querySelector("button");
      if (btn && !update.querySelector(".tk-parent-note")) {
        const note = document.createElement("p");
        note.className = "muted tk-parent-note";
        note.style.cssText = "font-size:.82rem;margin:.35rem 0 0";
        note.textContent = `Multi-department grievance: use "Complete My Task" on your department task card below. Parent grievance stays open until all ${d.total_mandatory_tasks || d.mandatory_tasks_remaining.length} mandatory tasks are completed & verified.`;
        update.appendChild(note);
      }
    }
    if (pvEl) pvEl.textContent = d.policy_version || "V1";
    if (escEl) escEl.textContent = `Level ${d.escalation_level ?? 0} (${d.human_intervention_required ? "HUMAN_INTERVENTION_REQUIRED" : label(d.escalation_owner_role || "DUTY_OFFICER")})${d.prior_sla_deadline ? ` · Prior deadline: ${date(d.prior_sla_deadline)}` : ""}`;
    if (mfBox) {
      const mList = d.missing_fields || [];
      const specs = d.missing_field_specs || {};
      if (!officer && mList.length && !done(d)) {
        mfBox.innerHTML = `<form id="missingAnswersForm" class="ev-card" style="margin:.75rem 0">
          <strong>Additional Details Required (${esc(d.policy_version || "Policy")})</strong>
          ${mList.map(k => {
          const sp = specs[k] || { prompt: k, kind: "text", rule: "" };
          if (sp.kind === "boolean") {
            return `<label>${esc(sp.prompt)}<select name="${esc(k)}" data-kind="boolean" required><option value="">Choose…</option><option value="true">Yes</option><option value="false">No</option></select></label>`;
          }
          if (sp.kind === "enum") {
            const opts = String(sp.rule || "").split("|").filter(Boolean);
            return `<label>${esc(sp.prompt)}<select name="${esc(k)}" data-kind="enum" required><option value="">Choose…</option>${opts.map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join("")}</select></label>`;
          }
          if (sp.kind === "integer") {
            return `<label>${esc(sp.prompt)} (${esc(sp.rule)})<input type="number" name="${esc(k)}" data-kind="integer" required></label>`;
          }
          return `<label>${esc(sp.prompt)}<input type="text" name="${esc(k)}" data-kind="text" required></label>`;
        }).join("")}
          <button type="submit">Submit missing details</button>
        </form>`;
        const mfForm = $("#missingAnswersForm", mfBox);
        if (mfForm) onSubmit(mfForm, async () => {
          const payload = {};
          mfForm.querySelectorAll("[name]").forEach(el => {
            const kind = el.dataset.kind;
            if (kind === "boolean") payload[el.name] = el.value === "true";
            else if (kind === "integer") payload[el.name] = parseInt(el.value, 10);
            else payload[el.name] = el.value.trim();
          });
          await api.submitAnswers(t.grievance_id, payload);
          saved("Additional details saved.");
        });
      } else {
        mfBox.innerHTML = "";
      }
    }
    if (followupsBox) {
      const fList = d.follow_ups || [];
      const rList = d.reminders || [];
      followupsBox.innerHTML = `
        ${d.awaiting_citizen_reply ? `<div class="conn-banner"><strong>Awaiting citizen response</strong> (Reminders sent: ${esc(d.reminder_count || 0)})</div>` : ""}
        ${d.needs_human_attention ? `<div class="conn-banner"><strong>${d.human_intervention_required ? "HUMAN_INTERVENTION_REQUIRED" : "Requires human attention"}:</strong> ${esc(d.escalation_reason || "Flagged for human review")}</div>` : ""}
        ${fList.length ? fList.map(f => `<div class="box"><b>${esc(f.sender_role)} (${esc(label(f.message_type))})</b> · <span class="muted">${esc(date(f.created_at))}</span><br>${esc(f.message_text)}</div>`).join("") : `<p class="muted">No follow-up messages yet.</p>`}
        ${rList.length ? `<p class="muted">Reminders sent: ${rList.map(r => `#${r.reminder_number} (${date(r.sent_at)})`).join(", ")}</p>` : ""}
        ${officer ? `<form id="followupForm" class="ev-card">
            <strong>Send Follow-up / Reminder</strong>
            <label>Message<textarea name="message_text" style="min-height:68px" required placeholder="Request clarification or confirmation from citizen"></textarea></label>
            <div class="row">
              <button>Send follow-up</button>
              <button type="button" class="ghost" id="sendReminderBtn">Send reminder</button>
              <button type="button" class="ghost" id="escalateBtn">Escalate</button>
            </div>
          </form>` : d.awaiting_citizen_reply ? `<form id="citizenReplyForm" class="ev-card">
            <strong>Reply to Officer</strong>
            <label>Your response<textarea name="message_text" style="min-height:68px" required placeholder="Share requested details"></textarea></label>
            <button>Send reply</button>
          </form>` : ""}`;
      const fForm = $("#followupForm", followupsBox);
      if (fForm) onSubmit(fForm, async fd => { await api.followup(t.grievance_id, { message_type: "INFO_REQUEST", message_text: fd.message_text, requires_response: true }); saved("Follow-up sent."); });
      const remBtn = $("#sendReminderBtn", followupsBox);
      if (remBtn) remBtn.onclick = () => busy(remBtn, async () => { await api.remind(t.grievance_id); saved("Reminder sent."); });
      const escBtn = $("#escalateBtn", followupsBox);
      if (escBtn) escBtn.onclick = () => busy(escBtn, async () => { await api.escalate(t.grievance_id, "Escalated for human review from officer detail."); saved("Case escalated."); });
      const cForm = $("#citizenReplyForm", followupsBox);
      if (cForm) onSubmit(cForm, async fd => { await api.reply(t.grievance_id, fd.message_text); saved("Reply sent."); });
    }
    const escList = Array.isArray(d.escalations) ? d.escalations : [];
    const escHtml = escList.length
      ? `<h4>Escalation History (${escList.length})</h4><ol class="route">${escList.map(ev => `<li><b>${label(ev.reason_code)}</b><span>${date(ev.created_at)} · By: ${esc(ev.escalated_by || "SYSTEM")} · Priority: ${esc(ev.priority_at_trigger || "—")}</span><span>${esc(ev.reason_detail || "")}</span></li>`).join("")}</ol>`
      : "";
    const ovList = Array.isArray(d.override_history) ? d.override_history : [];
    const ovHtml = ovList.length
      ? `<h4>Schedule &amp; Override History (${ovList.length})</h4><ol class="route">${ovList.map(ov => `<li><b>${esc(ov.scope)} OVERRIDE</b><span>${date(ov.created_at)} · By: ${esc(ov.admin_email || "POLICY_ADMIN")}</span><span>SLA: ${esc(ov.previous_values?.sla_days ?? "—")}d → ${esc(ov.updated_values?.sla_days ?? "—")}d · Due: ${esc(date(ov.previous_values?.sla_deadline))} → ${esc(date(ov.updated_values?.sla_deadline))} · Reason: ${esc(ov.reason)}</span></li>`).join("")}</ol>`
      : "";
    history.innerHTML = `<p class="muted">Reports in this cluster: ${esc(d.cluster_count)}${d.created_at ? ` · Original filing preserved: ${esc(date(d.created_at))}` : ""}${d.individual_override_active ? ` · <b>Individual Override Active</b>` : ""}</p>` + ovHtml + escHtml + (d.audit_logs.length
      ? `<h4>Complete Timeline</h4><ol class="route">${d.audit_logs.map(a => `<li><b>${label(a.action_type)}</b><span>${date(a.timestamp)}</span><span>${esc(a.reasoning)}</span></li>`).join("")}</ol>`
      : "<p>No activity recorded yet.</p>");
  });
}

/* Policy Admin Version Management Dashboard (V1-V4) */
function policyAdminView() {
  app.innerHTML = `<h1>Policy Version Management</h1>
    <p class="muted">Single database schema · immutable version-scoped snapshots · atomic sequential activation (V1 → V4). No citizen PII or raw complaint text is exposed here.</p>
    <div id="pa-overview" class="panel"><p class="muted">Loading active policy…</p></div>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Create Senior Officer &amp; Send Invite</h2>
      <p class="muted">Invite a Senior Officer for your district and send the one-time activation link via <strong>WhatsApp</strong>, <strong>Email</strong>, or <strong>Copy Message</strong> (100% free — optional SMTP auto-send if configured).</p>
      <form id="pa-so-form">
        <div class="row">
          <label>Full name<input name="name" placeholder="e.g. Rajesh Deshmukh" required></label>
          <label>Official email<input name="email" type="email" placeholder="senior.officer@nanded.gov.in" required></label>
          <label>WhatsApp number (optional)<input name="whatsapp_number" inputmode="tel" placeholder="10-digit or +919876543210"></label>
        </div>
        <button type="submit">Create Invite &amp; Get WhatsApp / Email Links</button>
      </form>
      <div id="pa-so-result" style="margin-top:1rem"></div>
      <div id="pa-so-list" style="margin-top:1.25rem"><p class="muted">Loading senior officers…</p></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Live Policy &amp; Schema Update (Instant — No Restart)</h2>
      <p class="muted">Apply rules to <b>one specific grievance</b> (by Grievance ID), a <b>Category + Taluka</b>, or an entire <b>Category</b>. Individual overrides never alter global policy or affect other complaints.</p>
      <form id="pa-live-patch">
        <div class="box" style="margin-bottom:.85rem">
          <div class="row" style="align-items:end;gap:.5rem;flex-wrap:wrap">
            <label style="flex:2;min-width:240px;margin:0">Grievance ID (Optional — Apply to a single complaint)
              <input name="grievance_id" id="lpGrievanceId" placeholder="e.g. GRV-2026-0001">
            </label>
            <button type="button" class="ghost" id="lpFetchBtn" style="min-height:42px">Search / Fetch Grievance</button>
            <button type="button" class="ghost" id="lpClearBtn" hidden style="min-height:42px">Clear Selection</button>
          </div>
          <div id="lpScopeBanner" class="muted" style="font-size:.84rem;margin-top:.45rem">Scope: <b>Category-level bulk policy update</b> (leave Grievance ID empty).</div>
          <div id="lpGrievanceCard" hidden style="margin-top:.65rem"></div>
        </div>
        <div class="row">
          <label>Category ID<input name="category_id" id="lpCategoryId" required pattern="C[0-9]{3}" placeholder="e.g. C001" value="C001"></label>
          <label>Taluka (optional — blank for all)<input name="taluka" id="lpTaluka" placeholder="e.g. Nanded"></label>
          <label>New Department ID (optional)<input name="department_id" id="lpDeptId" pattern="D[0-9]{3}" placeholder="e.g. D003 or D021"></label>
        </div>
        <div class="row">
          <label>New SLA Days (optional — from original filing)<input name="sla_days" id="lpSlaDays" type="number" min="1" max="3650" placeholder="e.g. 7"></label>
          <label>New Deadline (date &amp; time, individual only)<input name="new_deadline" id="lpNewDeadline" type="datetime-local"></label>
        </div>
        <div class="row">
          <label>Add Required Field ID (optional)<input name="field_id" pattern="[a-z][a-z0-9_]{0,47}" placeholder="e.g. nearest_landmark"></label>
          <label>Field Prompt<input name="field_prompt" placeholder="e.g. Nearest public landmark"></label>
          <label>Field Type<select name="field_kind"><option value="text">text</option><option value="integer">integer</option><option value="boolean">boolean</option><option value="enum">enum</option></select></label>
          <label>Constraint (for int/enum)<input name="field_rule" placeholder="e.g. 1..100 or a|b"></label>
        </div>
        <label>Reason for update (mandatory)<input name="reason" id="lpReason" required minlength="3" placeholder="e.g. Additional repair work required"></label>
        <button type="submit" id="lpPreviewBtn">Preview &amp; Apply Update</button>
      </form>
      <div id="pa-live-patch-preview" style="margin-top:1rem"></div>
      <div id="pa-live-patch-result" style="margin-top:1rem"></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Upload, Validate &amp; Activate Snapshot</h2>
      <form id="pa-upload">
        <label>Target Version<select name="version_id" required><option value="V2">V2</option><option value="V3">V3</option><option value="V4">V4</option></select></label>
        <div class="row">
          <label>department_directory.csv<input type="file" name="department_directory" accept=".csv" required></label>
          <label>fields.csv<input type="file" name="fields" accept=".csv" required></label>
        </div>
        <div class="row">
          <label>grievance_category_master.csv<input type="file" name="grievance_category_master" accept=".csv" required></label>
          <label>local_rules.csv<input type="file" name="local_rules" accept=".csv" required></label>
        </div>
        <div class="row">
          <button type="button" class="ghost" id="pa-validate">Validate (Dry Run)</button>
          <button type="submit">Activate Sequentially</button>
        </div>
      </form>
      <div id="pa-upload-result" style="margin-top:1rem"></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Read-Only Historical Preview &amp; Affected Grievances</h2>
      <div id="pa-version-buttons" class="row"></div>
      <div id="pa-preview" style="margin-top:1rem"></div>
      <div id="pa-impact" style="margin-top:1rem"></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Side-by-Side Version Comparison</h2>
      <form id="pa-compare" class="row">
        <label>From<select name="from_v" id="pa-from"></select></label>
        <label>To<select name="to_v" id="pa-to"></select></label>
        <button type="submit">Compare Versions</button>
      </form>
      <div id="pa-diff" style="margin-top:1rem"></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <h2>Invalid Policy Rejection Logs</h2>
      <div id="pa-rejections"></div>
    </section>
    <section class="panel" id="pa-global-sup-section" style="margin-top:1.25rem">
      <h2 style="margin-top:0">Global Supervisor &amp; Staff User Management</h2>
      <p class="muted" style="margin-top:0">Single active <b>Global Supervisor</b> oversees all departments (no department required). <b>Duty Officers</b> must belong to a valid active department.</p>
      <div id="pa-gs-status" style="margin-bottom:1rem"><p class="muted">Loading Global Supervisor status…</p></div>
      <div class="off-split">
        <form id="adminCreateUserForm" class="box" style="margin:0">
          <h3 style="margin-top:0">Create Staff User</h3>
          <label>Role<select name="role" id="adminCreateRole" required>
            <option value="SUPERVISOR">Global Supervisor (All Departments — only 1 active)</option>
            <option value="DUTY_OFFICER">Duty Officer (Department mandatory)</option>
            <option value="SENIOR_OFFICER">Senior Officer (Escalation Owner)</option>
            <option value="POLICY_ADMIN">Policy Admin</option>
          </select></label>
          <div id="adminGlobalSupBadge" class="conn-banner ok" style="margin:.45rem 0;font-size:.86rem">
            <strong>Global Supervisor Role:</strong> Accesses all departments. Department selection is hidden &amp; cleared automatically. Only <b>1 active Global Supervisor</b> is allowed.
          </div>
          <label id="adminDeptWrap" hidden>Department (mandatory for Duty Officer)<select name="department_id" id="adminCreateDept">
            <option value="">Select department…</option>
            ${DEPARTMENT_POSTS.filter(d => d.department_id !== "ALL" && d.department_id !== "OTHER").map(d => `<option value="${esc(d.department_id)}">${esc(d.department_id)} — ${esc(d.department_name)}</option>`).join("")}
          </select></label>
          <label>Full Name<input name="name" required placeholder="e.g. Global Supervisor"></label>
          <label>Official Email<input name="email" type="email" required placeholder="e.g. globalsup@nanded.gov.in"></label>
          <label>Password (min 10 chars)<input name="password" type="password" required minlength="10"></label>
          <button type="submit" style="margin-top:.5rem">Create User</button>
          <div id="adminCreateUserResult" style="margin-top:.65rem"></div>
        </form>
        <form id="replaceGlobalSupForm" class="box" style="margin:0">
          <h3 style="margin-top:0">Replace Active Global Supervisor</h3>
          <p class="muted" style="font-size:.84rem;margin-top:0">Safely deactivates the current Global Supervisor and transfers all pending complaints &amp; history to the replacement with zero data loss.</p>
          <label>Replacement Name<input name="name" required placeholder="New supervisor name"></label>
          <label>Replacement Email<input name="email" type="email" required placeholder="new.globalsup@nanded.gov.in"></label>
          <label>Password (min 10 chars)<input name="password" type="password" required minlength="10"></label>
          <label>Replacement Reason<input name="reason" required minlength="3" placeholder="e.g. Planned rotation"></label>
          <button type="submit" class="ghost" style="margin-top:.5rem">Replace Global Supervisor</button>
          <div id="replaceGlobalSupResult" style="margin-top:.65rem"></div>
        </form>
      </div>
      <div id="pa-gs-migrate" style="margin-top:1rem"></div>
    </section>
    <section class="panel" style="margin-top:1.25rem">
      <div class="row" style="justify-content:space-between;align-items:center">
        <h2 style="margin:0">Security &amp; Prompt-Injection Audit Events</h2>
        <button type="button" class="ghost" id="pa-sec-demo">Run Ext 02 Demo Check</button>
      </div>
      <div id="pa-sec-demo-out" style="margin-top:.6rem"></div>
      <div id="pa-security-events" style="margin-top:.75rem"></div>
    </section>`;

  const fmtMode = m => ({ before_after: "Before & after photos", officer_note: "Officer note", legacy: "Legacy" }[m] || m || "—");
  const fmtEsc = (sup, sen) => (sup != null && sen != null) ? `Sup ${sup}h · Sen ${sen}h` : "—";
  const deptName = (id, dMap) => (dMap && dMap[id] && dMap[id].name) ? `${id} — ${dMap[id].name}` : (id || "—");
  const fmtReq = arr => (Array.isArray(arr) && arr.length) ? arr.map(f => `<span class="pa-chip">${esc(f)}</span>`).join("") : `<span class="muted">None</span>`;
  const policyBadge = (sensitive, hidden) => (sensitive || hidden)
    ? `<span class="pa-chip pa-chip-prot">${sensitive && hidden ? "Sensitive · Hidden ID" : sensitive ? "Sensitive" : "Hidden ID"}</span>`
    : `<span class="pa-chip pa-chip-std">Standard</span>`;
  const wrapTable = (headers, rowsHtml) => `<div class="pa-table-wrap"><table class="pa-table"><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rowsHtml}</tbody></table></div>`;
  const changeLine = (fieldLabel, oldVal, newVal) => `<li><span class="pa-field-name">${esc(fieldLabel)}</span><span class="pa-old">${oldVal}</span><span class="pa-arrow">→</span><span class="pa-new">${newVal}</span></li>`;

  const renderErrors = (errs) => Array.isArray(errs)
    ? wrapTable(["File", "Row", "Cause"], errs.map(e => `<tr><td><code>${esc(e.file)}</code></td><td class="pa-num">${esc(e.row)}</td><td>${esc(e.cause)}</td></tr>`).join(""))
    : `<p class="error">${esc(errs)}</p>`;

  const showPreview = async (vid) => {
    const pBox = $("#pa-preview"), iBox = $("#pa-impact");
    pBox.innerHTML = `<p class="muted">Loading ${esc(vid)} snapshot…</p>`;
    try {
      const [pv, imp] = await Promise.all([api.policyPreview(vid), api.policyImpact(vid)]);
      const s = pv.snapshot || {};
      const dMap = s.departments || {};
      const fieldRows = Object.entries(s.fields || {}).map(([k, f]) =>
        `<tr><td><code>${esc(k)}</code></td><td>${esc(f.kind)}</td><td>${f.rule ? `<code>${esc(f.rule)}</code>` : `<span class="muted">—</span>`}</td><td>${esc(f.prompt)}</td></tr>`
      ).join("");
      const catEntries = Object.entries(s.categories || {});
      const catRows = catEntries.map(([k, c]) =>
        `<tr><td><code>${esc(k)}</code></td><td>${esc(c.label || "—")}</td><td>${esc(deptName(c.dept, dMap))}</td><td class="pa-num">${esc(c.days)} day${Number(c.days) === 1 ? "" : "s"}</td><td>${esc(fmtMode(c.mode))}</td><td class="pa-num">${esc(fmtEsc(c.sup, c.sen))}</td><td>${fmtReq(c.required)}</td><td>${policyBadge(c.sensitive, c.hidden)}</td></tr>`
      ).join("");
      pBox.innerHTML = `<h3>${esc(pv.version_id)} (${pv.is_active ? "ACTIVE" : "READ-ONLY HISTORY"})</h3>
        <p class="muted">Digest: <code>${esc((pv.content_digest || "").slice(0, 16))}…</code> · Activated: ${date(pv.activated_at)}</p>
        <div class="pa-summary">
          <span class="pa-chip">${Object.keys(dMap).length} departments</span>
          <span class="pa-chip">${Object.keys(s.fields || {}).length} dynamic fields</span>
          <span class="pa-chip">${catEntries.length} categories</span>
          <span class="pa-chip">${Object.keys(s.local_rules || {}).length} local rules</span>
        </div>
        ${fieldRows ? `<h4>Dynamic Questions</h4>${wrapTable(["Field", "Type", "Constraint", "Question Asked"], fieldRows)}` : ""}
        <h4>Categories (${catEntries.length})</h4>
        ${wrapTable(["ID", "Category", "Department", "SLA", "Evidence", "Escalation", "Required Questions", "Policy"], catRows)}`;

      iBox.innerHTML = `<h4>Affected Grievances (${esc(imp.total_affected)})</h4>` + (imp.cases.length
        ? wrapTable(
          ["Case ID", "Submitted", "Department Change", "New SLA Due", "Missing Questions", "Evidence", "Audit"],
          imp.cases.map(c => `<tr><td><code>${esc(c.grievance_id)}</code></td><td class="pa-num">${date(c.original_submitted_at)}</td><td>${c.old_department && c.old_department !== c.new_department ? `<span class="pa-old">${esc(deptName(c.old_department, dMap))}</span> <span class="pa-arrow">→</span> ` : ""}${esc(deptName(c.new_department, dMap))}</td><td class="pa-num">${date(c.new_sla_deadline)}</td><td>${fmtReq(c.missing_fields)}</td><td class="pa-num">${esc(c.evidence_count)}</td><td class="pa-num">${esc(c.audit_count)}</td></tr>`).join("")
        )
        : `<p class="pa-empty">No grievances re-evaluated on ${esc(vid)}.</p>`);
    } catch (e) {
      pBox.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    }
  };

  const refresh = async () => {
    const ov = $("#pa-overview");
    try {
      const data = await api.policyVersions();
      ov.innerHTML = `<div class="row" style="justify-content:space-between;align-items:center">
        <div><strong>Active Version: ${esc(data.active_version)}</strong> · ${esc(data.versions.length)} immutable snapshots · ${esc(data.rejections.length)} rejections logged</div>
        ${data.demo_reset_enabled ? `<button type="button" class="ghost" id="pa-reset">Reset Isolated Demo to V1</button>` : `<span class="muted">Demo reset disabled (set HF_DEMO_RESET=1)</span>`}
      </div>`;
      const resetBtn = $("#pa-reset");
      if (resetBtn) {
        resetBtn.onclick = async () => {
          if (!confirm("Reset active policy back to V1 for demo replay? All grievance IDs, timestamps, evidence, and audit logs are preserved.")) return;
          try { await api.policyDemoReset(); toast("Demo reset to V1 complete."); refresh(); }
          catch (e) { toast(e.message); }
        };
      }
      const vBtns = $("#pa-version-buttons");
      vBtns.innerHTML = data.versions.map(v => `<button type="button" class="${v.is_active ? "" : "ghost"}" data-pv="${esc(v.version_id)}">${esc(v.version_id)}${v.is_active ? " (Active)" : ""}</button>`).join("");
      vBtns.querySelectorAll("[data-pv]").forEach(b => (b.onclick = () => showPreview(b.dataset.pv)));

      const opts = data.versions.map(v => `<option value="${esc(v.version_id)}">${esc(v.version_id)}</option>`).join("");
      $("#pa-from").innerHTML = opts;
      $("#pa-to").innerHTML = opts;
      if (data.versions.length >= 2) $("#pa-to").value = data.versions[data.versions.length - 1].version_id;

      $("#pa-rejections").innerHTML = data.rejections.length
        ? data.rejections.map(r => `<div class="box" style="margin-bottom:.75rem"><strong>${esc(r.version_id)}</strong> · ${date(r.created_at)}${renderErrors(r.errors)}</div>`).join("")
        : `<p class="muted">No invalid policy uploads rejected yet.</p>`;
      if (data.active_version) showPreview(data.active_version);
    } catch (e) {
      ov.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    }
    const secBox = $("#pa-security-events");
    if (secBox) {
      try {
        const se = await api.securityEvents();
        const evs = se.events || [];
        secBox.innerHTML = evs.length
          ? wrapTable(
            ["When", "Event", "Outcome", "Categories", "Case", "Reason"],
            evs.slice(0, 20).map(e => `<tr><td class="pa-num">${date(e.created_at)}</td><td><b>${esc(e.event_type)}</b></td><td><span class="pa-chip">${esc(e.outcome)}</span></td><td>${fmtReq(e.detection_categories)}</td><td><code>${esc(e.grievance_id || "—")}</code></td><td>${esc(e.reason)}</td></tr>`).join("")
          )
          : `<p class="pa-empty">No adversarial prompt-injection attempts recorded yet.</p>`;
      } catch (err) {
        secBox.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
      }
    }
  };

  $("#pa-validate").onclick = async () => {
    const out = $("#pa-upload-result");
    const fd = new FormData($("#pa-upload"));
    out.innerHTML = `<p class="muted">Validating snapshot…</p>`;
    try {
      const r = await api.policyValidate(fd);
      out.innerHTML = `<div class="box"><strong>VALID:</strong> ${esc(r.version_id)} · digest <code>${esc(r.content_digest.slice(0, 16))}…</code> · ${esc(r.counts.departments)} depts, ${esc(r.counts.fields)} fields, ${esc(r.counts.categories)} cats, ${esc(r.counts.local_rules)} local rules</div>`;
    } catch (e) {
      out.innerHTML = `<p class="error">Validation rejected: ${esc(e.message)}</p>`;
      refresh();
    }
  };

  $("#pa-upload").addEventListener("submit", async e => {
    e.preventDefault();
    const out = $("#pa-upload-result");
    const fd = new FormData(e.currentTarget);
    out.innerHTML = `<p class="muted">Activating snapshot atomically…</p>`;
    try {
      const r = await api.policyActivate(fd);
      out.innerHTML = `<div class="box"><strong>${r.noop ? "IDEMPOTENT NO-OP" : "ACTIVATED"}:</strong> ${esc(r.active_version)} · affected grievances: ${esc(r.affected_count)}</div>`;
      refresh();
    } catch (err) {
      out.innerHTML = `<p class="error">Activation rejected (previous version preserved): ${esc(err.message)}</p>`;
      refresh();
    }
  });

  $("#pa-compare").addEventListener("submit", async e => {
    e.preventDefault();
    const box = $("#pa-diff");
    const fromV = $("#pa-from").value, toV = $("#pa-to").value;
    box.innerHTML = `<p class="muted">Comparing ${esc(fromV)} → ${esc(toV)}…</p>`;
    try {
      const [d, pvFrom, pvTo] = await Promise.all([
        api.policyCompare(fromV, toV),
        api.policyPreview(fromV).catch(() => ({ snapshot: {} })),
        api.policyPreview(toV).catch(() => ({ snapshot: {} }))
      ]);
      const sFrom = pvFrom.snapshot || {}, sTo = pvTo.snapshot || {};
      const allDepts = { ...(sFrom.departments || {}), ...(sTo.departments || {}) };
      const allCats = { ...(sFrom.categories || {}), ...(sTo.categories || {}) };

      const summaryChips = obj => `<div class="pa-summary">
        <span class="pa-chip ${obj.added.length ? "pa-chip-add" : ""}">+${obj.added.length} added</span>
        <span class="pa-chip ${obj.removed.length ? "pa-chip-rem" : ""}">−${obj.removed.length} removed</span>
        <span class="pa-chip ${obj.changed.length ? "pa-chip-chg" : ""}">${obj.changed.length} changed</span>
      </div>`;

      const renderDeptSection = obj => {
        if (!obj.added.length && !obj.removed.length && !obj.changed.length)
          return `<div class="pa-section"><h4>Departments</h4>${summaryChips(obj)}<p class="pa-empty">No department changes between ${esc(fromV)} and ${esc(toV)}.</p></div>`;
        let html = `<div class="pa-section"><h4>Departments</h4>${summaryChips(obj)}`;
        if (obj.added.length) {
          html += wrapTable(["Status", "ID", "Department Name"], obj.added.map(k =>
            `<tr><td><span class="pa-chip pa-chip-add">Added</span></td><td><code>${esc(k)}</code></td><td>${esc((sTo.departments || {})[k]?.name || "—")}</td></tr>`
          ).join(""));
        }
        if (obj.removed.length) {
          html += wrapTable(["Status", "ID", "Department Name"], obj.removed.map(k =>
            `<tr><td><span class="pa-chip pa-chip-rem">Removed</span></td><td><code>${esc(k)}</code></td><td>${esc((sFrom.departments || {})[k]?.name || "—")}</td></tr>`
          ).join(""));
        }
        if (obj.changed.length) {
          html += wrapTable(["ID", "What Changed"], obj.changed.map(ch => {
            const lines = [];
            if (ch.from.name !== ch.to.name) lines.push(changeLine("Name", esc(ch.from.name || "—"), esc(ch.to.name || "—")));
            if (ch.from.mock_id !== ch.to.mock_id) lines.push(changeLine("Webhook ID", esc(ch.from.mock_id || "—"), esc(ch.to.mock_id || "—")));
            return `<tr><td><code>${esc(ch.key)}</code></td><td><ul class="pa-list">${lines.join("") || "<li>Updated</li>"}</ul></td></tr>`;
          }).join(""));
        }
        return html + `</div>`;
      };

      const renderFieldSection = obj => {
        if (!obj.added.length && !obj.removed.length && !obj.changed.length)
          return `<div class="pa-section"><h4>Dynamic Questions</h4>${summaryChips(obj)}<p class="pa-empty">No dynamic question changes between ${esc(fromV)} and ${esc(toV)}.</p></div>`;
        let html = `<div class="pa-section"><h4>Dynamic Questions</h4>${summaryChips(obj)}`;
        if (obj.added.length) {
          html += wrapTable(["Status", "Field", "Type", "Constraint", "Question Asked"], obj.added.map(k => {
            const f = (sTo.fields || {})[k] || {};
            return `<tr><td><span class="pa-chip pa-chip-add">Added</span></td><td><code>${esc(k)}</code></td><td>${esc(f.kind || "—")}</td><td>${f.rule ? `<code>${esc(f.rule)}</code>` : `<span class="muted">—</span>`}</td><td>${esc(f.prompt || "—")}</td></tr>`;
          }).join(""));
        }
        if (obj.removed.length) {
          html += wrapTable(["Status", "Field", "Type", "Constraint", "Question Asked"], obj.removed.map(k => {
            const f = (sFrom.fields || {})[k] || {};
            return `<tr><td><span class="pa-chip pa-chip-rem">Removed</span></td><td><code>${esc(k)}</code></td><td>${esc(f.kind || "—")}</td><td>${f.rule ? `<code>${esc(f.rule)}</code>` : `<span class="muted">—</span>`}</td><td>${esc(f.prompt || "—")}</td></tr>`;
          }).join(""));
        }
        if (obj.changed.length) {
          html += wrapTable(["Field", "What Changed"], obj.changed.map(ch => {
            const lines = [];
            if (ch.from.kind !== ch.to.kind) lines.push(changeLine("Type", esc(ch.from.kind || "—"), esc(ch.to.kind || "—")));
            if ((ch.from.rule || "") !== (ch.to.rule || "")) lines.push(changeLine("Constraint", esc(ch.from.rule || "None"), esc(ch.to.rule || "None")));
            if (ch.from.prompt !== ch.to.prompt) lines.push(changeLine("Question", esc(ch.from.prompt || "—"), esc(ch.to.prompt || "—")));
            return `<tr><td><code>${esc(ch.key)}</code></td><td><ul class="pa-list">${lines.join("") || "<li>Updated</li>"}</ul></td></tr>`;
          }).join(""));
        }
        return html + `</div>`;
      };

      const renderCatDiffLines = (a, b) => {
        const lines = [];
        if (a.label !== b.label) lines.push(changeLine("Name", esc(a.label || "—"), esc(b.label || "—")));
        if (a.dept !== b.dept) lines.push(changeLine("Department", esc(deptName(a.dept, allDepts)), esc(deptName(b.dept, allDepts))));
        if (a.days !== b.days) lines.push(changeLine("Deadline (SLA)", `${esc(a.days)} day${Number(a.days) === 1 ? "" : "s"}`, `${esc(b.days)} day${Number(b.days) === 1 ? "" : "s"}`));
        if (a.priority !== b.priority) lines.push(changeLine("Priority", esc(a.priority || "—"), esc(b.priority || "—")));
        const reqA = (a.required || []).join(", ") || "None";
        const reqB = (b.required || []).join(", ") || "None";
        if (reqA !== reqB) lines.push(changeLine("Required Qs", esc(reqA), esc(reqB)));
        if (Boolean(a.sensitive) !== Boolean(b.sensitive)) lines.push(changeLine("Sensitive", a.sensitive ? "Yes" : "No", b.sensitive ? "Yes" : "No"));
        if (Boolean(a.hidden) !== Boolean(b.hidden)) lines.push(changeLine("Hide Identity", a.hidden ? "Yes" : "No", b.hidden ? "Yes" : "No"));
        if (Boolean(a.auto_ok) !== Boolean(b.auto_ok)) lines.push(changeLine("Auto-resolve", a.auto_ok ? "Allowed" : "Manual review", b.auto_ok ? "Allowed" : "Manual review"));
        if (a.mode !== b.mode) lines.push(changeLine("Evidence Mode", esc(fmtMode(a.mode)), esc(fmtMode(b.mode))));
        if (a.sup !== b.sup || a.sen !== b.sen) lines.push(changeLine("Escalation", esc(fmtEsc(a.sup, a.sen)), esc(fmtEsc(b.sup, b.sen))));
        return lines;
      };

      const renderCatSection = obj => {
        if (!obj.added.length && !obj.removed.length && !obj.changed.length)
          return `<div class="pa-section"><h4>Categories</h4>${summaryChips(obj)}<p class="pa-empty">No category changes between ${esc(fromV)} and ${esc(toV)}.</p></div>`;
        let html = `<div class="pa-section"><h4>Categories</h4>${summaryChips(obj)}`;
        if (obj.changed.length) {
          html += wrapTable(["Category", "What Changed (" + fromV + " → " + toV + ")"], obj.changed.map(ch => {
            const label = ch.to.label || ch.from.label || "";
            const lines = renderCatDiffLines(ch.from, ch.to);
            return `<tr><td><code>${esc(ch.key)}</code>${label ? `<br><span class="muted">${esc(label)}</span>` : ""}</td><td><ul class="pa-list">${lines.join("") || "<li>No displayable differences</li>"}</ul></td></tr>`;
          }).join(""));
        }
        if (obj.added.length) {
          const rows = obj.added.map(k => {
            const c = (sTo.categories || {})[k] || {};
            return `<tr><td><span class="pa-chip pa-chip-add">Added</span></td><td><code>${esc(k)}</code></td><td>${esc(c.label || "—")}</td><td>${esc(deptName(c.dept, allDepts))}</td><td class="pa-num">${esc(c.days ?? "—")}d</td><td>${esc(c.priority || "—")}</td><td>${fmtReq(c.required)}</td><td>${policyBadge(c.sensitive, c.hidden)}</td></tr>`;
          }).join("");
          html += `<details class="pa-details" ${obj.added.length <= 10 ? "open" : ""}><summary>Added categories (${obj.added.length})</summary>${wrapTable(["Status", "ID", "Category", "Department", "SLA", "Priority", "Required Qs", "Policy"], rows)}</details>`;
        }
        if (obj.removed.length) {
          const rows = obj.removed.map(k => {
            const c = (sFrom.categories || {})[k] || {};
            return `<tr><td><span class="pa-chip pa-chip-rem">Removed</span></td><td><code>${esc(k)}</code></td><td>${esc(c.label || "—")}</td><td>${esc(deptName(c.dept, allDepts))}</td><td class="pa-num">${esc(c.days ?? "—")}d</td></tr>`;
          }).join("");
          html += `<details class="pa-details" open><summary>Removed categories (${obj.removed.length})</summary>${wrapTable(["Status", "ID", "Category", "Department", "SLA"], rows)}</details>`;
        }
        return html + `</div>`;
      };

      const renderLocalGroupTable = (keys, ruleMap, statusLabel, chipCls) => {
        const grouped = new Map();
        for (const k of keys) {
          const [cat, taluka] = k.includes("|") ? k.split("|", 2) : [k, "—"];
          if (!grouped.has(cat)) grouped.set(cat, []);
          grouped.get(cat).push({ taluka, rule: ruleMap[k] || {} });
        }
        const rows = [...grouped.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([cat, items]) => {
          const catLabel = allCats[cat]?.label || "";
          const towns = items.map(x => `<span class="pa-chip">${esc(x.taluka)}</span>`).join("");
          const sample = items[0].rule;
          const allSame = items.every(x => x.rule.dept === sample.dept && x.rule.days === sample.days && Boolean(x.rule.review) === Boolean(sample.review));
          const ruleSummary = allSame && sample.dept
            ? `${esc(deptName(sample.dept, allDepts))} · ${esc(sample.days)}d · ${sample.review ? "Manual review" : "Standard"}`
            : items.map(x => `${esc(x.taluka)}: ${esc(x.rule.dept || "—")} (${esc(x.rule.days ?? "—")}d${x.rule.review ? ", review" : ""})`).join("; ");
          return `<tr><td><span class="pa-chip ${chipCls}">${esc(statusLabel)}</span></td><td><code>${esc(cat)}</code>${catLabel ? `<br><span class="muted">${esc(catLabel)}</span>` : ""}</td><td>${towns}</td><td>${ruleSummary}</td></tr>`;
        }).join("");
        return `<details class="pa-details"><summary>${esc(statusLabel)} local rules (${keys.length} rule${keys.length === 1 ? "" : "s"} across ${grouped.size} categor${grouped.size === 1 ? "y" : "ies"}) — click to expand</summary>${wrapTable(["Status", "Category", "Talukas Covered", "Rule Override"], rows)}</details>`;
      };

      const renderLocalSection = obj => {
        if (!obj.added.length && !obj.removed.length && !obj.changed.length)
          return `<div class="pa-section"><h4>Local Rules (Taluka Overrides)</h4>${summaryChips(obj)}<p class="pa-empty">No local rule changes between ${esc(fromV)} and ${esc(toV)}.</p></div>`;
        let html = `<div class="pa-section"><h4>Local Rules (Taluka Overrides)</h4>${summaryChips(obj)}`;
        if (obj.changed.length) {
          html += wrapTable(["Category", "Taluka", "What Changed (" + fromV + " → " + toV + ")"], obj.changed.map(ch => {
            const [cat, taluka] = ch.key.includes("|") ? ch.key.split("|", 2) : [ch.key, "—"];
            const catLabel = allCats[cat]?.label || "";
            const lines = [];
            if (ch.from.dept !== ch.to.dept) lines.push(changeLine("Department", esc(deptName(ch.from.dept, allDepts)), esc(deptName(ch.to.dept, allDepts))));
            if (ch.from.days !== ch.to.days) lines.push(changeLine("Deadline (SLA)", `${esc(ch.from.days)}d`, `${esc(ch.to.days)}d`));
            if (Boolean(ch.from.review) !== Boolean(ch.to.review)) lines.push(changeLine("Manual Review", ch.from.review ? "Required" : "Not required", ch.to.review ? "Required" : "Not required"));
            return `<tr><td><code>${esc(cat)}</code>${catLabel ? `<br><span class="muted">${esc(catLabel)}</span>` : ""}</td><td>${esc(taluka)}</td><td><ul class="pa-list">${lines.join("") || "<li>Updated</li>"}</ul></td></tr>`;
          }).join(""));
        }
        if (obj.added.length) html += renderLocalGroupTable(obj.added, sTo.local_rules || {}, "Added", "pa-chip-add");
        if (obj.removed.length) html += renderLocalGroupTable(obj.removed, sFrom.local_rules || {}, "Removed", "pa-chip-rem");
        return html + `</div>`;
      };

      box.innerHTML = renderDeptSection(d.departments) + renderFieldSection(d.fields) + renderCatSection(d.categories) + renderLocalSection(d.local_rules);
    } catch (err) {
      box.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  });

  const refreshSeniorOfficers = async () => {
    const listBox = $("#pa-so-list");
    try {
      const data = await api.seniorOfficers();
      const officers = data.officers || [];
      const invs = data.invitations || [];
      const officerHtml = officers.length
        ? wrapTable(
          ["Name", "Email", "District", "MFA", "Status"],
          officers.map(u => `<tr><td>${esc(u.name)}</td><td><code>${esc(u.email)}</code></td><td>${esc(u.district)}</td><td>${u.mfa_enabled ? `<span class="pa-chip pa-chip-add">Enabled</span>` : `<span class="pa-chip">Off</span>`}</td><td>${u.is_active ? `<span class="pa-chip pa-chip-add">Active</span>` : `<span class="pa-chip pa-chip-rem">Inactive</span>`}</td></tr>`).join("")
        )
        : `<p class="pa-empty">No Senior Officer accounts created yet.</p>`;
      const statusChip = st => {
        const cls = st === "ACCEPTED" ? "pa-chip-add" : st === "PENDING" ? "pa-chip-chg" : "pa-chip-rem";
        return `<span class="pa-chip ${cls}">${esc(st)}</span>`;
      };
      const invHtml = invs.length
        ? wrapTable(
          ["Email", "District", "Status", "Expires", "Action"],
          invs.map(i => `<tr><td><code>${esc(i.email)}</code></td><td>${esc(i.district)}</td><td>${statusChip(i.status)}</td><td class="pa-num">${date(i.expires_at)}</td><td>${i.status === "PENDING" ? `<button type="button" class="ghost" style="padding:.35rem .75rem;min-height:0;font-size:.82rem" data-revoke-inv="${esc(i.invitation_id)}">Revoke</button>` : `<span class="muted">—</span>`}</td></tr>`).join("")
        )
        : `<p class="pa-empty">No Senior Officer invitations sent yet.</p>`;
      listBox.innerHTML = `<h4>Senior Officers (${officers.length})</h4>${officerHtml}<h4>Invitations (${invs.length})</h4>${invHtml}`;
      listBox.querySelectorAll("[data-revoke-inv]").forEach(btn => {
        btn.onclick = async () => {
          if (!confirm("Revoke this pending invitation? The link will stop working immediately.")) return;
          try {
            await api.revokeInvitation(btn.dataset.revokeInv, "Revoked from Policy Admin dashboard");
            toast("Invitation revoked.");
            refreshSeniorOfficers();
          } catch (err) {
            toast(err.message);
          }
        };
      });
    } catch (err) {
      listBox.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  };

  onSubmit($("#pa-so-form"), async data => {
    const out = $("#pa-so-result");
    const frontendOrigin = location.origin && location.origin.startsWith("http")
      ? `${location.origin}${location.pathname.replace(/\/index\.html$/i, "").replace(/\/$/, "")}`
      : "";
    const payload = {
      name: data.name.trim(),
      email: data.email.trim(),
      whatsapp_number: (data.whatsapp_number || "").trim() || null,
      frontend_origin: frontendOrigin || null
    };
    const r = await api.inviteSeniorOfficer(payload);
    out.innerHTML = `<div class="conn-banner ok">
      <strong>Invite created for ${esc(r.name)} (<code>${esc(r.email)}</code>)</strong> — expires ${date(r.expires_at)}.
      <div class="pa-invite-actions">
        <a class="pa-btn-link pa-btn-wa" href="${esc(r.whatsapp_url)}" target="_blank" rel="noopener">Send via WhatsApp</a>
        <a class="pa-btn-link" href="${esc(r.mailto_url)}">Send via Email App</a>
        <button type="button" class="ghost" id="pa-copy-msg">Copy Message</button>
        <button type="button" class="ghost" id="pa-copy-link">Copy Activation Link</button>
      </div>
      <div class="pa-msg-preview">${esc(r.message_text)}</div>
      <p class="muted" style="margin:.25rem 0 0">${esc(r.email_note)}</p>
    </div>`;
    $("#pa-copy-msg").onclick = () => navigator.clipboard?.writeText(r.message_text).then(() => toast("Invite message copied!")).catch(() => toast("Select and copy the message above."));
    $("#pa-copy-link").onclick = () => navigator.clipboard?.writeText(r.activation_url).then(() => toast("Activation link copied!")).catch(() => toast("Copy the link from the message above."));
    $("#pa-so-form").reset();
    toast("Senior Officer invite created.");
    refreshSeniorOfficers();
  });

  refreshSeniorOfficers();
  const refreshGlobalSup = async () => {
    const sBox = $("#pa-gs-status");
    const mBox = $("#pa-gs-migrate");
    if (!sBox) return;
    try {
      const gs = await api.globalSupervisorStatus();
      const act = gs.active_supervisor;
      sBox.innerHTML = act
        ? `<div class="conn-banner ok"><strong>Active Global Supervisor:</strong> ${esc(act.name)} (<code>${esc(act.email)}</code>) · Scope: <b>Global (All Departments)</b> · Pending complaints: <b>${esc(gs.pending_complaints)}</b></div>`
        : `<div class="conn-banner" style="border-color:var(--warn);background:#fff9ec"><strong>No Active Global Supervisor!</strong> ${esc(gs.pending_complaints)} pending complaint(s) are safely preserved in the durable pending queue. Create a Global Supervisor below.</div>`;
      if (mBox) {
        if (gs.needs_migration) {
          const allSups = (gs.all_supervisors || []).filter(u => u.is_active);
          mBox.innerHTML = `<form id="pa-gs-migrate-form" class="conn-banner" style="border-color:var(--warn);background:#fff9ec">
            <strong>Legacy Supervisor Migration Needed (${allSups.length} active supervisor(s) found)</strong>
            <p class="muted" style="font-size:.84rem;margin:.25rem 0">Select which account to keep as the single Global Supervisor. Others are deactivated safely (no users or complaint history deleted).</p>
            <div class="row" style="align-items:end;gap:.5rem">
              <label style="flex:1;margin:0">Keep as Global Supervisor<select name="keep_user_id">${allSups.map(s => `<option value="${esc(s.user_id)}">${esc(s.name)} (${esc(s.email)} · legacy dept: ${esc(s.department_id || "none")})</option>`).join("")}</select></label>
              <button type="submit">Consolidate to 1 Global Supervisor</button>
            </div>
          </form>`;
          const mf = $("#pa-gs-migrate-form", mBox);
          if (mf) onSubmit(mf, async fd => {
            const res = await api.migrateGlobalSupervisor({ keep_user_id: Number(fd.keep_user_id), reason: "Admin UI consolidation to Global Supervisor" });
            toast(`Migrated! Kept #${res.kept_supervisor_user_id}, deactivated ${res.deactivated_supervisor_ids.length}, transferred ${res.transferred_complaints} ticket(s).`);
            refreshGlobalSup();
          });
        } else {
          mBox.innerHTML = "";
        }
      }
    } catch (err) {
      sBox.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  };
  const roleSel = $("#adminCreateRole");
  const deptWrap = $("#adminDeptWrap");
  const deptSel = $("#adminCreateDept");
  const gsBadge = $("#adminGlobalSupBadge");
  const syncRoleFields = () => {
    const r = roleSel?.value || "SUPERVISOR";
    const needDept = r === "DUTY_OFFICER";
    if (deptWrap) deptWrap.hidden = !needDept;
    if (gsBadge) gsBadge.hidden = r !== "SUPERVISOR";
    if (deptSel) {
      deptSel.required = needDept;
      deptSel.disabled = !needDept;
      if (!needDept) deptSel.value = "";
    }
  };
  if (roleSel) { roleSel.addEventListener("change", syncRoleFields); syncRoleFields(); }
  const cuForm = $("#adminCreateUserForm");
  if (cuForm) onSubmit(cuForm, async fd => {
    const out = $("#adminCreateUserResult");
    const roleVal = fd.role;
    const payload = {
      role: roleVal,
      name: String(fd.name || "").trim(),
      email: String(fd.email || "").trim().toLowerCase(),
      password: fd.password
    };
    if (roleVal === "DUTY_OFFICER") {
      payload.department_id = String(deptSel?.value || "").trim().toUpperCase();
    }
    try {
      const res = await api.adminCreateUser(payload);
      if (out) out.innerHTML = `<div class="conn-banner ok">Created <b>${esc(res.role)}</b>: ${esc(res.name)} (<code>${esc(res.email)}</code>${res.department_id ? ` · ${esc(res.department_id)}` : " · GLOBAL"}).</div>`;
      cuForm.reset();
      syncRoleFields();
      toast(`Created ${res.role} account.`);
      refreshGlobalSup();
    } catch (err) {
      if (out) out.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14">${esc(err.message)}</div>`;
      throw err;
    }
  });
  const repForm = $("#replaceGlobalSupForm");
  if (repForm) onSubmit(repForm, async fd => {
    const out = $("#replaceGlobalSupResult");
    try {
      const res = await api.replaceGlobalSupervisor({
        name: String(fd.name || "").trim(),
        email: String(fd.email || "").trim().toLowerCase(),
        password: fd.password,
        reason: String(fd.reason || "").trim()
      });
      if (out) out.innerHTML = `<div class="conn-banner ok">Replaced Global Supervisor! New ID #${esc(res.new_supervisor_user_id)} · Transferred <b>${esc(res.transferred_complaints)}</b> pending complaint(s).</div>`;
      repForm.reset();
      toast("Global Supervisor replaced safely.");
      refreshGlobalSup();
    } catch (err) {
      if (out) out.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14">${esc(err.message)}</div>`;
      throw err;
    }
  });
  refreshGlobalSup();
  refresh();
  const lpForm = $("#pa-live-patch");
  if (lpForm) {
    const gidEl = $("#lpGrievanceId");
    const fetchBtn = $("#lpFetchBtn");
    const clearBtn = $("#lpClearBtn");
    const catEl = $("#lpCategoryId");
    const talEl = $("#lpTaluka");
    const slaEl = $("#lpSlaDays");
    const dlEl = $("#lpNewDeadline");
    const scopeBanner = $("#lpScopeBanner");
    const cardBox = $("#lpGrievanceCard");
    const prevBox = $("#pa-live-patch-preview");
    const out = $("#pa-live-patch-result");
    let selectedGrv = null;

    const syncScopeText = () => {
      if (selectedGrv) {
        scopeBanner.innerHTML = `Scope: <span class="pa-chip pa-chip-prot">INDIVIDUAL GRIEVANCE</span> <b>${esc(selectedGrv.grievance_id)}</b> — global policy &amp; other complaints will NOT change.`;
      } else if (String(talEl?.value || "").trim()) {
        scopeBanner.innerHTML = `Scope: <span class="pa-chip pa-chip-chg">CATEGORY + TALUKA</span> — updates matching open complaints in <b>${esc(talEl.value.trim())}</b>.`;
      } else {
        scopeBanner.innerHTML = `Scope: <span class="pa-chip">CATEGORY</span> — updates global category policy for <b>${esc(catEl?.value || "")}</b>.`;
      }
    };

    const clearSelection = () => {
      selectedGrv = null;
      if (gidEl) gidEl.value = "";
      if (catEl) { catEl.readOnly = false; catEl.required = true; }
      if (talEl) { talEl.readOnly = false; }
      if (clearBtn) clearBtn.hidden = true;
      if (cardBox) { cardBox.hidden = true; cardBox.innerHTML = ""; }
      if (prevBox) prevBox.innerHTML = "";
      syncScopeText();
    };

    const renderGrvSummary = (g) => {
      const remTxt = g.remaining_hours === null || g.remaining_hours === undefined
        ? "—"
        : (g.remaining_hours < 0 ? `${Math.abs(g.remaining_hours)}h overdue` : `${g.remaining_hours}h left`);
      cardBox.hidden = false;
      cardBox.innerHTML = `<div class="conn-banner ${g.is_closed ? "" : "ok"}" style="margin:0;${g.is_closed ? "border-color:var(--bad);background:#fef6f5;color:#7a1c14" : ""}">
        <div class="row" style="justify-content:space-between;align-items:baseline">
          <strong>${esc(g.grievance_id)} — ${esc(g.summary)}</strong>
          <span class="pa-chip">${esc(g.status)}${g.individual_override_active ? " · OVERRIDDEN" : ""}</span>
        </div>
        <div class="muted" style="font-size:.84rem;margin-top:.35rem">
          <b>Category:</b> ${esc(g.category_id)} (${esc(g.category_name)}) ·
          <b>Taluka:</b> ${esc(g.taluka)} ·
          <b>Department:</b> ${esc(g.department)} (${esc(g.department_id)}) ·
          <b>Duty Officer:</b> ${esc(g.assigned_officer || "Unassigned")}<br>
          <b>Filed:</b> ${esc(date(g.created_at))} ·
          <b>Current SLA:</b> ${esc(g.current_sla_days ?? "—")} days ·
          <b>Deadline:</b> ${esc(date(g.sla_deadline))} ·
          <b>Remaining:</b> <b>${esc(remTxt)}</b>
          ${g.is_closed ? `<br><strong>Note:</strong> This grievance is already closed/resolved and cannot be modified.` : ""}
        </div>
      </div>`;
    };

    if (fetchBtn) fetchBtn.onclick = () => busy(fetchBtn, async () => {
      const gid = String(gidEl?.value || "").trim();
      if (!gid) { clearSelection(); throw new Error("Please enter a Grievance ID to fetch."); }
      if (prevBox) prevBox.innerHTML = "";
      if (out) out.innerHTML = "";
      try {
        const g = await api.adminGrievanceSummary(gid);
        selectedGrv = g;
        catEl.value = g.category_id;
        catEl.readOnly = true;
        talEl.value = g.taluka;
        talEl.readOnly = true;
        clearBtn.hidden = false;
        renderGrvSummary(g);
        syncScopeText();
      } catch (err) {
        selectedGrv = null;
        catEl.readOnly = false;
        talEl.readOnly = false;
        clearBtn.hidden = true;
        cardBox.hidden = false;
        cardBox.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14"><strong>Not found:</strong> ${esc(err.message)} (Will NOT fall back to bulk update.)</div>`;
        syncScopeText();
        throw err;
      }
    });
    if (clearBtn) clearBtn.onclick = clearSelection;
    if (catEl) catEl.addEventListener("input", syncScopeText);
    if (talEl) talEl.addEventListener("input", syncScopeText);
    if (slaEl) slaEl.addEventListener("input", () => { if (slaEl.value && dlEl) dlEl.value = ""; });
    if (dlEl) dlEl.addEventListener("input", () => { if (dlEl.value && slaEl) slaEl.value = ""; });

    onSubmit(lpForm, async fd => {
      if (out) out.innerHTML = "";
      if (prevBox) prevBox.innerHTML = "";
      const typedGid = String(fd.grievance_id || "").trim();
      if (typedGid && (!selectedGrv || selectedGrv.grievance_id !== typedGid)) {
        // Never allow stale/unfetched invalid Grievance ID to fall back to bulk!
        throw new Error(`Please click "Search / Fetch Grievance" to load ${typedGid} first (no bulk fallback).`);
      }
      const hasSla = String(fd.sla_days || "").trim() !== "";
      const hasDl = String(fd.new_deadline || "").trim() !== "";
      if (hasSla && hasDl) {
        throw new Error("Conflicting deadline inputs: provide either New SLA Days or New Deadline, not both.");
      }
      const payload = {
        reason: String(fd.reason || "").trim()
      };
      if (typedGid) {
        payload.grievance_id = typedGid;
        payload.expected_rev = selectedGrv?.rev ?? null;
      } else {
        payload.category_id = String(fd.category_id || "").trim().toUpperCase();
        if (String(fd.taluka || "").trim()) payload.taluka = String(fd.taluka).trim();
      }
      if (String(fd.department_id || "").trim()) payload.department_id = String(fd.department_id).trim().toUpperCase();
      if (hasSla) payload.sla_days = parseInt(fd.sla_days, 10);
      if (hasDl) payload.new_deadline = String(fd.new_deadline).trim();
      if (String(fd.field_id || "").trim()) {
        payload.add_required_fields = [{
          field_id: String(fd.field_id).trim(),
          prompt: String(fd.field_prompt || fd.field_id).trim(),
          kind: fd.field_kind || "text",
          rule: String(fd.field_rule || "").trim()
        }];
      }

      try {
        const pv = await api.policyLivePatchPreview(payload);
        const cur = pv.current || {};
        const prop = pv.proposed || {};
        const scopeLabel = pv.scope === "GRIEVANCE"
          ? `Individual Grievance (${pv.grievance_id})`
          : pv.scope === "CATEGORY_TALUKA"
            ? `Category + Taluka (${pv.category_id} / ${pv.taluka})`
            : `Category-Wide (${pv.category_id})`;
        const idemKey = `ov-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
        prevBox.innerHTML = `<div class="ev-card" id="lpConfirmCard" style="border:2px solid var(--brand)">
          <h3 style="margin-top:0">Confirm Update Preview</h3>
          <dl>
            <dt>Update Scope</dt><dd><b>${esc(scopeLabel)}</b></dd>
            <dt>Affected Complaints</dt><dd><b>${esc(pv.affected_count)}</b>${pv.skipped_individual_overrides ? ` <span class="muted">(${esc(pv.skipped_individual_overrides)} individually overridden skipped)</span>` : ""}</dd>
            <dt>Department</dt><dd>${esc(cur.department || cur.department_id || "—")} → <b>${esc(prop.department || prop.department_id || "—")}</b></dd>
            <dt>SLA Days</dt><dd>${esc(cur.sla_days ?? "—")} Days → <b>${esc(prop.sla_days ?? "—")} Days</b></dd>
            ${pv.scope === "GRIEVANCE" ? `<dt>Deadline</dt><dd>${esc(date(cur.sla_deadline))} → <b>${esc(date(prop.sla_deadline))}</b>${pv.past_due ? ` <span class="pa-chip pa-chip-rem">PAST DUE</span>` : ""}</dd>` : ""}
            ${(prop.add_required_fields || []).length ? `<dt>Required Field(s)</dt><dd>${esc(prop.add_required_fields.join(", "))}</dd>` : ""}
            <dt>Reason</dt><dd>${esc(pv.reason)}</dd>
          </dl>
          <div class="row" style="gap:.5rem;margin-top:.75rem">
            <button type="button" class="ghost" id="lpCancelBtn">Cancel</button>
            <button type="button" id="lpConfirmApplyBtn">Confirm and Apply Update</button>
          </div>
        </div>`;
        $("#lpCancelBtn", prevBox).onclick = () => { prevBox.innerHTML = ""; };
        $("#lpConfirmApplyBtn", prevBox).onclick = e => busy(e.target, async () => {
          const finalPayload = { ...payload, idempotency_key: idemKey };
          try {
            const res = await api.policyLivePatch(finalPayload);
            prevBox.innerHTML = "";
            if (out) {
              out.innerHTML = res.noop
                ? `<div class="conn-banner ok"><strong>Idempotent no-op:</strong> This update was already applied (0 duplicate updates).</div>`
                : `<div class="conn-banner ok"><strong>${pv.scope === "GRIEVANCE" ? "Individual Override Applied!" : "Live Policy Patch Applied!"}</strong> Scope: <code>${esc(res.scope)}</code> · Affected: <b>${esc(res.affected_count)}</b>${(res.affected_cases || []).length ? `<br><span class="muted" style="font-size:.84rem">${res.affected_cases.map(c => `${esc(c.grievance_id)} → ${esc(c.department)}${c.sla_days ? ` (${esc(c.sla_days)}d)` : ""} (missing: ${esc((c.missing_fields || []).join(", ") || "none")}${c.past_due ? ", PAST DUE" : ""})`).join(" · ")}</span>` : ""}</div>`;
            }
            toast(res.noop ? "Duplicate update ignored." : `Update applied (${res.affected_count} complaint(s)).`);
            if (pv.scope === "GRIEVANCE" && selectedGrv) {
              const refreshed = await api.adminGrievanceSummary(selectedGrv.grievance_id);
              selectedGrv = refreshed;
              renderGrvSummary(refreshed);
            }
            refresh();
          } catch (err2) {
            if (out) out.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14"><strong>Rejected:</strong> ${esc(err2.message)}</div>`;
            throw err2;
          }
        });
      } catch (err) {
        if (out) out.innerHTML = `<div class="conn-banner" style="border-color:var(--bad);background:#fef6f5;color:#7a1c14"><strong>Rejected:</strong> ${esc(err.message)}</div>`;
        throw err;
      }
    });
  }
  const secBtn = $("#pa-sec-demo");
  if (secBtn) secBtn.onclick = () => busy(secBtn, async () => {
    const res = await api.runSecurityDemo();
    $("#pa-sec-demo-out").innerHTML = `<div class="box"><strong>${esc(res.summary_message)}</strong><br><span class="muted">Detected: ${esc((res.detected_categories || []).join(", "))} · Synthetic demo only (no production data modified).</span></div>`;
  });
}

function generateBase32Secret(bytesLen = 20) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bytes = new Uint8Array(bytesLen);
  crypto.getRandomValues(bytes);
  let bits = 0, value = 0, out = "";
  for (let i = 0; i < bytes.length; i++) {
    value = (value << 8) | bytes[i];
    bits += 8;
    while (bits >= 5) {
      out += alphabet[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) out += alphabet[(value << (5 - bits)) & 31];
  return out;
}

function acceptInviteView(token) {
  if (!token) {
    app.innerHTML = `<section class="panel" style="max-width:560px;margin:2rem auto"><h1>Invalid invite link</h1><p class="error">No invitation token was found in this link. Ask your Policy Admin to send a fresh invite.</p><a class="pa-btn-link" href="#">Back to Sign in</a></section>`;
    return;
  }
  const mfaSecret = generateBase32Secret(20);
  app.innerHTML = `<section class="panel" style="max-width:600px;margin:1.5rem auto">
    <h1>Activate Staff Account</h1>
    <p class="muted">Complete your one-time onboarding by setting a strong password and linking a 6-digit authenticator app (Google Authenticator, Authy, or Microsoft Authenticator).</p>
    <div class="box" style="margin:1rem 0">
      <strong>Step 1 — Add this MFA Setup Key to your Authenticator App:</strong>
      <div class="row" style="margin-top:.5rem;align-items:center">
        <code id="inv-mfa-key" style="font-size:1.05rem;letter-spacing:.08em;word-break:break-all">${esc(mfaSecret)}</code>
        <button type="button" class="ghost" id="inv-copy-key" style="min-height:36px;padding:.35rem .8rem">Copy Key</button>
      </div>
    </div>
    <form id="inv-accept">
      <label>Full name<input name="name" required autocomplete="name"></label>
      <label>Password (min 10 characters)<input name="password" type="password" minlength="10" required autocomplete="new-password"></label>
      <label>Confirm password<input name="confirm_password" type="password" minlength="10" required autocomplete="new-password"></label>
      <label>6-digit MFA code from your app<input name="totp_code" inputmode="numeric" pattern="\\d{6}" maxlength="6" required autocomplete="one-time-code"></label>
      <button type="submit">Activate Account</button>
    </form>
    <div id="inv-result" style="margin-top:1rem"></div>
  </section>`;
  $("#inv-copy-key").onclick = () => navigator.clipboard?.writeText(mfaSecret).then(() => toast("MFA setup key copied!")).catch(() => toast("Select and copy the key manually."));
  onSubmit($("#inv-accept"), async data => {
    if (data.password !== data.confirm_password) throw new Error("Passwords do not match.");
    await api.acceptInvitation({
      token,
      name: data.name.trim(),
      password: data.password,
      mfa_secret: mfaSecret,
      totp_code: data.totp_code.trim()
    });
    $("#inv-accept").hidden = true;
    $("#inv-result").innerHTML = `<div class="conn-banner ok"><strong>Account activated!</strong> You can now sign in on the Officer tab using your email, password, and 6-digit MFA code.<div style="margin-top:.75rem"><a class="pa-btn-link" href="#">Go to Sign in</a></div></div>`;
    toast("Account activated successfully!");
  });
}

/* Password / PIN visibility toggle (auto-applied to every password input) */
const EYE_OPEN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>`;
const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c6.5 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68M6.61 6.61A13.53 13.53 0 0 0 2 12s3.5 7 10 7a9.74 9.74 0 0 0 5.39-1.61M2 2l20 20"/><path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/></svg>`;

function attachPasswordToggles(root = document) {
  root.querySelectorAll('input[type="password"]').forEach(input => {
    if (input.dataset.pwReady === "1") return;
    input.dataset.pwReady = "1";
    const wrap = document.createElement("div");
    wrap.className = "pw-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pw-toggle";
    btn.setAttribute("aria-label", "Show password");
    btn.setAttribute("title", "Show password");
    btn.setAttribute("aria-pressed", "false");
    btn.innerHTML = EYE_OPEN_SVG;
    btn.addEventListener("click", () => {
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.setAttribute("aria-pressed", String(!showing));
      btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
      btn.setAttribute("title", showing ? "Show password" : "Hide password");
      btn.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
      input.focus();
    });
    wrap.appendChild(btn);
  });
}

if (typeof MutationObserver !== "undefined") {
  new MutationObserver(() => attachPasswordToggles(document)).observe(document.documentElement, { childList: true, subtree: true });
}

/* Forgot & Reset Password / PIN */
function forgotPasswordView(prefillToken = "") {
  app.innerHTML = `<div class="off-accept-wrap">
    <section class="panel">
      <div class="row" style="justify-content:space-between;align-items:baseline">
        <h1 style="font-size:1.75rem;margin-bottom:.25rem">Forgot / Reset Password or PIN</h1>
        <a href="#" class="muted" style="font-size:.88rem">← Back to Sign in</a>
      </div>
      <p class="muted">Enter your <b>10-digit mobile number</b> (Citizen) or <b>official email</b> (Officer) to get a single-use reset token (valid for 15 minutes).</p>

      <form id="forgotForm" ${prefillToken ? "hidden" : ""}>
        <label>Mobile number (Citizen) or Official email (Officer)
          <input name="identifier" required placeholder="e.g. 9876543210 or officer@nanded.gov.in" autocomplete="username">
        </label>
        <button type="submit">Generate Reset Token</button>
      </form>
      <div id="forgotResult" style="margin-top:1rem"></div>

      <hr style="border:0;border-top:1px solid var(--line);margin:1.25rem 0">
      <h2 style="font-size:1.15rem">Set New Password / PIN</h2>
      <form id="resetForm">
        <label>Reset token<input name="token" id="resetTokenInput" value="${esc(prefillToken)}" required minlength="16" placeholder="Auto-filled above, or paste reset token" autocomplete="off"></label>
        <label id="resetMfaWrap" ${prefillToken ? "" : "hidden"}>6-digit Authenticator Code (MFA${prefillToken ? ", if enabled on your account" : ", required for your account"})
          <input name="totp_code" id="resetTotpInput" inputmode="numeric" pattern="\\d{6}" maxlength="6" placeholder="Enter 6-digit code" autocomplete="one-time-code">
        </label>
        <div class="row">
          <label>New Password / 4-digit PIN<input name="new_secret" id="resetNewSecret" type="password" required minlength="4" maxlength="128" autocomplete="new-password" placeholder="4-digit PIN (Citizen) or 10+ chars (Officer)"></label>
          <label>Confirm New Password / PIN<input name="confirm_secret" type="password" required minlength="4" maxlength="128" autocomplete="new-password"></label>
        </div>
        <p class="muted" id="resetHint" style="font-size:.84rem;margin:-.3rem 0 .85rem">Citizens: exactly 4 digits. Officers / Admins: minimum 10 characters.</p>
        <button type="submit">Reset Password / PIN</button>
      </form>
      <div id="resetResult" style="margin-top:1rem"></div>
    </section>
  </div>`;

  const tokInput = $("#resetTokenInput");
  const mfaWrap = $("#resetMfaWrap");
  const totpInput = $("#resetTotpInput");

  onSubmit($("#forgotForm"), async data => {
    const frontendOrigin = location.origin && location.origin.startsWith("http")
      ? `${location.origin}${location.pathname.replace(/\/index\.html$/i, "").replace(/\/$/, "")}`
      : "";
    const res = await api.forgotPassword({
      identifier: String(data.identifier || "").trim(),
      frontend_origin: frontendOrigin || undefined
    });
    if (res.reset_token) {
      tokInput.value = res.reset_token;
    }
    const needsMfa = Boolean(res.mfa_required);
    mfaWrap.hidden = !needsMfa;
    totpInput.required = needsMfa;
    $("#resetHint").textContent = res.account_type === "CITIZEN"
      ? "Citizen account detected — enter a new 4-digit PIN."
      : res.account_type === "OFFICER"
        ? "Officer account detected — enter a new password (minimum 10 characters)."
        : "Citizens: exactly 4 digits. Officers / Admins: minimum 10 characters.";
    $("#forgotResult").innerHTML = `<div class="conn-banner ok">
      <strong>${esc(res.message)}</strong>
      ${res.email_note ? `<div class="muted" style="font-size:.84rem;margin-top:.25rem">${esc(res.email_note)}</div>` : ""}
      ${res.reset_token ? `<div style="font-size:.84rem;margin-top:.4rem">The reset token has been auto-filled in the form below. Expires: ${esc(date(res.expires_at))}.</div>` : ""}
    </div>`;
    toast("Reset request processed.");
  });

  onSubmit($("#resetForm"), async data => {
    if (data.new_secret !== data.confirm_secret) {
      throw new Error("New password / PIN and confirmation do not match.");
    }
    const payload = {
      token: String(data.token || "").trim(),
      new_secret: String(data.new_secret || "").trim()
    };
    if (data.totp_code) payload.totp_code = String(data.totp_code).trim();
    const res = await api.resetPassword(payload);
    $("#resetForm").hidden = true;
    $("#forgotForm").hidden = true;
    $("#resetResult").innerHTML = `<div class="conn-banner ok">
      <strong>${esc(res.message)}</strong>
      <div style="margin-top:.65rem"><a class="off-btn-link off-sm-btn" href="#">Go to Sign in</a></div>
    </div>`;
    toast("Password / PIN reset successfully!");
  });

  // Also ensure the MFA field appears if backend asks for MFA during token-link reset
  const resetFormEl = $("#resetForm");
  resetFormEl.addEventListener("submit", () => {
    setTimeout(() => {
      const msg = ($("#toast")?.textContent || "").toLowerCase();
      if (msg.includes("mfa") && mfaWrap.hidden) {
        mfaWrap.hidden = false;
        totpInput.required = true;
        totpInput.focus();
      }
    }, 350);
  });

  attachPasswordToggles(app);
}

/* Authenticated Change Password / PIN */
function changePasswordView() {
  const u = session.user || {};
  const isCitizen = (u.role || "") === "CITIZEN";
  app.innerHTML = `<div class="off-accept-wrap">
    <section class="panel">
      <div class="row" style="justify-content:space-between;align-items:baseline">
        <h1 style="font-size:1.75rem;margin-bottom:.25rem">Change ${isCitizen ? "4-digit PIN" : "Password"}</h1>
        <a href="#${isCitizen ? "home" : (u.role === "POLICY_ADMIN" ? "policy-admin" : "officer-profile")}" class="muted" style="font-size:.88rem">← Back</a>
      </div>
      <p class="muted">Account: <b>${esc(u.name || "—")}</b> (<code>${esc(u.identifier || "—")}</code>). Changing your ${isCitizen ? "PIN" : "password"} signs out other devices and keeps this session active.</p>
      <form id="changePwForm">
        <label>Current ${isCitizen ? "4-digit PIN" : "Password"}
          <input name="current_secret" type="password" required ${isCitizen ? 'inputmode="numeric" pattern="\\d{4}" maxlength="4" title="4 digits"' : ""} autocomplete="current-password">
        </label>
        <div class="row">
          <label>New ${isCitizen ? "4-digit PIN" : "Password (min 10 characters)"}
            <input name="new_secret" type="password" required ${isCitizen ? 'inputmode="numeric" pattern="\\d{4}" maxlength="4" title="4 digits"' : 'minlength="10"'} autocomplete="new-password">
          </label>
          <label>Confirm New ${isCitizen ? "4-digit PIN" : "Password"}
            <input name="confirm_secret" type="password" required ${isCitizen ? 'inputmode="numeric" pattern="\\d{4}" maxlength="4" title="4 digits"' : 'minlength="10"'} autocomplete="new-password">
          </label>
        </div>
        <button type="submit">Update ${isCitizen ? "PIN" : "Password"}</button>
      </form>
      <div id="changePwResult" style="margin-top:1rem"></div>
    </section>
  </div>`;

  onSubmit($("#changePwForm"), async data => {
    if (data.new_secret !== data.confirm_secret) {
      throw new Error(`New ${isCitizen ? "PIN" : "password"} and confirmation do not match.`);
    }
    const res = await api.changePassword({
      current_secret: String(data.current_secret || "").trim(),
      new_secret: String(data.new_secret || "").trim()
    });
    // Keep any frontend role metadata while rotating the access token
    session.user = { ...session.user, ...res };
    $("#changePwForm").reset();
    $("#changePwResult").innerHTML = `<div class="conn-banner ok">
      <strong>${isCitizen ? "PIN" : "Password"} updated successfully!</strong>
      Your session has been refreshed and other devices have been signed out.
    </div>`;
    toast(`${isCitizen ? "PIN" : "Password"} changed successfully.`);
  });

  attachPasswordToggles(app);
}

/* Routing */
function render() {
  const user = session.user, rawHash = location.hash.slice(1);
  const [page, queryStr = ""] = rawHash.split("?");
  if (dialog.open) dialog.close();
  if (page === "forgot-password" || page === "reset-password") {
    $("#nav").innerHTML = user
      ? `<a href="#">Portal Home</a><button class="ghost" id="out">Sign out</button>`
      : `<a href="#">Sign in</a>`;
    const outBtn = $("#out");
    if (outBtn) outBtn.onclick = () => {
      session.user = null;
      if (window.syncChatbotAuth) window.syncChatbotAuth();
      location.hash = "";
      render();
    };
    if (window.syncChatbotAuth) window.syncChatbotAuth();
    const params = new URLSearchParams(queryStr);
    forgotPasswordView(params.get("token") || "");
    if (window.SukrutI18n) window.SukrutI18n.syncForRole();
    return;
  }
  if (page === "accept-invite") {
    $("#nav").innerHTML = user
      ? `<a href="#">Portal Home</a><button class="ghost" id="out">Sign out</button>`
      : `<a href="#">Sign in</a>`;
    const outBtn = $("#out");
    if (outBtn) outBtn.onclick = () => {
      session.user = null;
      if (window.syncChatbotAuth) window.syncChatbotAuth();
      location.hash = "";
      render();
    };
    if (window.syncChatbotAuth) window.syncChatbotAuth();
    const params = new URLSearchParams(queryStr);
    if (window.renderAcceptInviteView) window.renderAcceptInviteView();
    else acceptInviteView(params.get("token") || "");
    if (window.SukrutI18n) window.SukrutI18n.syncForRole();
    return;
  }
  if (!user || !user.access_token) {
    if (user) session.user = null;
    $("#nav").innerHTML = "";
    if (window.syncChatbotAuth) window.syncChatbotAuth();
    home();
    if (window.SukrutI18n) window.SukrutI18n.syncForRole();
    return;
  }
  const roleKey = user.role === "OFFICER" ? "DUTY_OFFICER" : user.role;
  const links = roleKey === "POLICY_ADMIN"
    ? [["policy-admin", "Policy Versions"], ["change-password", "Change Password"]]
    : roleKey === "SENIOR_OFFICER"
      ? [
        ["senior-overview", "Overview"],
        ["senior-complaints", "All Complaints"],
        ["senior-supervisors", "Manage Supervisors"],
        ["senior-tasks", "Tasks & Loops"],
        ["senior-hotspots", "Hotspots"],
        ["officer-profile", "Profile"]
      ]
      : roleKey === "SUPERVISOR"
        ? [
          ["supervisor-overview", "Overview"],
          ["supervisor-complaints", "Complaints"],
          ["supervisor-officers", "Manage Duty Officers"],
          ["supervisor-tasks", "Tasks & Loops"],
          ["supervisor-hotspots", "Hotspots"],
          ["officer-profile", "Profile"]
        ]
        : roleKey === "DUTY_OFFICER"
          ? [
            ["duty-overview", "Workbench"],
            ["duty-complaints", "My Queue"],
            ["duty-tasks", "Tasks"],
            ["officer-profile", "Profile"]
          ]
          : [["home", "Home"], ["file", "File a complaint"], ["mine", "My complaints"], ["change-password", "Change PIN"]];
  const current = page === "change-password"
    ? "change-password"
    : (links.some(([k]) => k === page) ? page : links[0][0]);
  $("#nav").innerHTML = links.map(([k, v]) => `<a href="#${k}" ${k === current ? 'aria-current="page"' : ""}>${v}</a>`).join("") +
    `<button class="ghost" id="out">Sign out</button>`;
  $("#out").onclick = () => {
    session.user = null;
    const tEl = $("#toast");
    if (tEl) tEl.classList.remove("show");
    if (window.syncChatbotAuth) window.syncChatbotAuth();
    location.hash = "";
    render();
  };
  if (window.syncChatbotAuth) window.syncChatbotAuth();
  const routes = {
    home: dashView,
    file: fileView,
    mine: mineView,
    queue: queueView,
    "policy-admin": policyAdminView,
    "senior-overview": () => window.seniorOverviewView ? window.seniorOverviewView() : queueView(),
    "senior-complaints": () => window.seniorComplaintsView ? window.seniorComplaintsView() : queueView(),
    "senior-supervisors": () => window.seniorSupervisorsView ? window.seniorSupervisorsView() : queueView(),
    "senior-tasks": () => window.seniorTasksView ? window.seniorTasksView() : queueView(),
    "senior-hotspots": () => window.seniorHotspotsView ? window.seniorHotspotsView() : queueView(),
    "supervisor-overview": () => window.supervisorOverviewView ? window.supervisorOverviewView() : queueView(),
    "supervisor-complaints": () => window.supervisorComplaintsView ? window.supervisorComplaintsView() : queueView(),
    "supervisor-officers": () => window.supervisorOfficersView ? window.supervisorOfficersView() : queueView(),
    "supervisor-tasks": () => window.supervisorTasksView ? window.supervisorTasksView() : queueView(),
    "supervisor-hotspots": () => window.supervisorHotspotsView ? window.supervisorHotspotsView() : queueView(),
    "duty-overview": () => window.dutyOverviewView ? window.dutyOverviewView() : queueView(),
    "duty-complaints": () => window.dutyComplaintsView ? window.dutyComplaintsView() : queueView(),
    "duty-tasks": () => window.dutyTasksView ? window.dutyTasksView() : queueView(),
    "officer-profile": () => window.officerProfileView ? window.officerProfileView() : queueView(),
    "change-password": changePasswordView
  };
  (routes[current] || dashView)();
  attachPasswordToggles(app);
  if (window.SukrutI18n) window.SukrutI18n.syncForRole();
}
addEventListener("online", async () => {
  if (window.SukrutOffline && session.user?.role === "CITIZEN") {
    const res = await SukrutOffline.retryPendingSubmissions(session.user.identifier);
    if (res.some(r => r.ok)) {
      toast("Internet restored — pending grievance(s) submitted successfully!");
      render();
    }
  }
});
addEventListener("hashchange", () => { if (location.hash !== "#app") render(); });
if (document.readyState === "loading") addEventListener("DOMContentLoaded", render);
else render();
