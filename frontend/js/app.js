const $ = (s, root = document) => root.querySelector(s);
const app = $("#app"), dialog = $("#detail");
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const label = v => esc(String(v || "").replace(/_/g, " ").toLowerCase().replace(/^./, c => c.toUpperCase()));
const date = v => v ? new Date(/Z|[+-]\d\d:\d\d$/.test(v) ? v : v + "Z").toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "Not set";
const values = form => Object.fromEntries(new FormData(form));
let toastTimer;
function toast(msg) {
  $("#toast").textContent = msg;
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
        form.append("audio", new Blob(chunks, { type }), "speech." + (type.includes("mp4") ? "mp4" : "webm"));
        form.append("language", language.value);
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
  app.innerHTML = `<div class="split"><section><h1>Your complaint should not have to wait in a queue.</h1>
      <p class="lead">Type or speak your problem. AI agents sort it, send it to the right department and set a deadline. Officers stay in charge of decisions.</p>
      <ol class="route">
        <li><b>You describe the problem</b><span>Text or voice, in English, Hindi or Marathi.</span></li>
        <li><b>Personal details are masked</b><span>Then the complaint is classified and prioritised.</span></li>
        <li><b>Past and duplicate cases are checked</b><span>So repeat problems are handled together.</span></li>
        <li><b>The department gets it with a deadline</b><span>You can follow every step and dispute the outcome.</span></li>
      </ol></section>
    <section class="panel" id="account"></section></div>
    <section class="band"><h2>What you can report</h2>${gallery()}</section>
    <section class="band"><h2>Waste less, keep your area clean</h2>
      <div class="rs">${rs.map(([f, h, p]) => `<article><img src="img/${f}.svg" alt=""><h3>${h}</h3><p>${p}</p></article>`).join("")}</div></section>
    <section class="band"><h2>Complaints on Sukrut so far</h2><div id="public"></div></section>
    <section class="band"><h2>Public grievances across India</h2>
      <p class="muted">Government of India’s CPGRAMS portal, 2016 to 28 February 2026. These are not Sukrut’s figures.</p>
      ${chart(20419829, 293915, 0, [["Registered, 2016 to Feb 2026", 20264118], ["Carried over from before 2016", 449626]], "2.07 Cr")}
      <p class="muted">“Closed” means disposed of by a department, which may not mean the citizen was satisfied. <a href="https://www.pib.gov.in/PressReleasePage.aspx?PRID=2247914" target="_blank" rel="noopener">Source: Press Information Bureau</a></p></section>`;
  const box = $("#public");
  load(box, async () => {
    const n = await api.stats();
    box.innerHTML = chart(n.solved, n.in_progress, n.waiting, [["Citizens registered", n.citizens ?? "–"], ["From urban areas", n.urban ?? "–"], ["From rural areas", n.rural ?? "–"], ["Area not recorded", n.unknown ?? "–"]]) + `<p class="muted">Live totals from this website. ${esc(n.sample ?? 0)} of these are sample records from the project data.</p>`;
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
        ? `<label>Official email<input name="identifier" type="email" required autocomplete="username"></label>
           <label>Password<input name="secret" type="password" required autocomplete="current-password"></label>
           <label>MFA Code (6-digit, if enabled)<input name="totp_code" inputmode="numeric" pattern="\\d{6}" maxlength="6" autocomplete="one-time-code"></label>`
        : `<label>Mobile number<input name="${signup ? "mobile_number" : "identifier"}" inputmode="numeric" pattern="\\d{10}" maxlength="10" title="10 digits" required></label>
           <label>4-digit PIN<input name="secret" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" title="4 digits" required></label>`}
      <button>${signup ? "Create account" : "Sign in"}</button>
    </form>
    ${officer ? "" : `<p class="muted" style="margin:1rem 0 0">${signup ? "Already registered?" : "New here?"} <button type="button" class="link" id="swap">${signup ? "Sign in" : "Create an account"}</button></p>`}`;
  app.querySelectorAll("[data-role]").forEach(b => (b.onclick = () => home(b.dataset.role)));
  if (!officer) $("#swap").onclick = () => home(role, !signup);
  onSubmit($("#auth"), async data => {
    const payload = signup ? data : { ...data, ...(officer ? {} : { role }) };
    if (!payload.totp_code) delete payload.totp_code;
    session.user = await (signup ? api.signup(payload) : api.login(payload));
    const r = session.user.role;
    location.hash = r === "POLICY_ADMIN" ? "policy-admin" : (["OFFICER", "DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"].includes(r) ? "queue" : "home");
  });
}

/* Dashboard */
const TALUKAS = "Nanded Ardhapur Mudkhed Bhokar Biloli Degloor Kandhar Loha Naigaon Hadgaon Kinwat Mahur Dharmabad Umri Himayatnagar Mukhed".split(" ");
function donut(tickets) {
  const solved = tickets.filter(done).length, progress = tickets.filter(t => t.status === "IN_PROGRESS").length;
  return chart(solved, progress, tickets.length - solved - progress);
}
function chart(solved, progress, waiting, extra = [], national = "") {
  const total = solved + progress + waiting;
  const parts = [["Solved", solved, "#5fdda8"], ["In progress", progress, "#5b8ff9"], ["Waiting", waiting, "#f6bd16"]];
  // Ring segments with rounded corners. Very small values keep a visible minimum.
  const shown = parts.filter(p => p[1]);
  const sweeps = shown.map(p => Math.max(18, (p[1] / total) * 360));
  const scale = 360 / sweeps.reduce((a, b) => a + b, 0);
  const point = (r, deg) => `${110 + r * Math.sin((deg * Math.PI) / 180)} ${110 - r * Math.cos((deg * Math.PI) / 180)}`;
  let at = 0;
  const ring = shown.map(([, , c], i) => {
    const a = at + 5, b = (at += sweeps[i] * scale) - 5, big = b - a > 180 ? 1 : 0;
    return `<path fill="${c}" stroke="${c}" stroke-width="10" stroke-linejoin="round" d="M${point(100, a)}A100 100 0 ${big} 1 ${point(100, b)}L${point(72, b)}A72 72 0 ${big} 0 ${point(72, a)}Z"/>`;
  }).join("");
  return `<div class="chart"><svg viewBox="0 0 220 220" role="img" aria-label="${total} complaints">${ring}<text x="110" y="112" class="big" style="${national ? "font-size:30px" : ""}">${national || total}</text><text x="110" y="134">${national ? "complaints" : "registered"}</text></svg>
    <ul>${[...extra, ...(national ? [["Closed", solved, parts[0][2]], ["Pending", progress, parts[1][2]]] : parts)].map(([k, n, c]) => `<li><i style="background:${c || "transparent"}"></i>${k}<b>${esc(typeof n === "number" ? n.toLocaleString("en-IN") : n)}</b></li>`).join("")}</ul></div>`;
}
const SERVICES = [["water", "Water supply"], ["garbage", "Cleanliness and garbage"], ["road", "Roads and potholes"], ["light", "Street lights"]];
// Photos before login, names only after login.
const gallery = () => `<div class="gallery">${SERVICES.map(([f, t]) => `<figure><img src="img/${f}.jpg" alt="${t}" loading="lazy"><figcaption>${t}</figcaption></figure>`).join("")}</div>`;
const serviceList = () => `<ul class="tickets">${SERVICES.map(([, t]) => `<li><a class="service" href="#file">${t}</a></li>`).join("")}</ul>`;
let mode = "type";
function dashView() {
  app.innerHTML = `<h1>Namaste, ${esc(session.user.name)}</h1><p class="lead">How would you like to file your complaint?</p>
    <div class="modes"><a href="#file" data-mode="speak" class="mode talk"><span aria-hidden="true">🎙️</span><b>Talk</b>Speak and get a letter written for you</a>
    <a href="#file" data-mode="type" class="mode"><span aria-hidden="true">✍️</span><b>Type</b>Write it in your own words</a></div>
    <h2>Your complaints</h2><div id="chart"></div><h2>What you can report</h2>${serviceList()}`;
  app.querySelectorAll("[data-mode]").forEach(a => (a.onclick = () => (mode = a.dataset.mode)));
  const box = $("#chart");
  load(box, async () => (box.innerHTML = donut((await api.mine()).tickets)));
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
      <label>Area type<select name="area" required><option value="">Choose one</option><option>Urban</option><option>Rural</option></select></label>
      <label>Area or ward<input name="locality" placeholder="For example, Ward 4, near the bus stand"></label>
      <label>Your complaint<textarea name="raw_text" required></textarea></label>
      <div class="row"><button>Review complaint</button></div>
    </form></section>
    <section id="review" class="panel" aria-live="polite"><h2>Review</h2><p class="muted">The department, priority and deadline will appear here before anything is submitted.</p></section></div>`;
  const form = $("#draft");
  const choose = mode => {
    app.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", b.dataset.mode === mode));
    $("#voice").hidden = mode !== "speak";
    form.hidden = mode !== "type" && !form.raw_text.value;
  };
  app.querySelectorAll("[data-mode]").forEach(b => (b.onclick = () => choose(b.dataset.mode)));
  recorder($("#voice"), (r, language) => {
    form.hidden = false;
    form.raw_text.value = r.letter;
    $("#voice").scrollIntoView();
    form.language.value = language;
    $("#summary").textContent = "Summary: " + r.summary;
    clearReview();
  });
  choose(mode);
  // An edited complaint needs a new review, so the old one is removed.
  let version = 0;
  const clearReview = () => { version++; $("#review").innerHTML = `<h2>Review</h2><p class="muted">Select “Review complaint” to see the result.</p>`; };
  form.addEventListener("input", clearReview);
  onSubmit(form, async data => {
    const asked = version;
    const d = await api.draft({ raw_text: data.raw_text, language: data.language, taluka: data.taluka });
    if (asked !== version || !form.isConnected) return;
    $("#review").innerHTML = `<h2>Review</h2><div class="routed">Will be sent to<b>${esc(d.department)}</b>${esc(data.locality || "Area not given")}, ${esc(d.taluka)} taluka</div><p>${esc(d.summary)}</p>
      ${d.duplicate_count ? `<p class="same">${esc(d.duplicate_count)} earlier report(s) of this type in your taluka.</p>` : ""}
      <dl><dt>Priority</dt><dd class="${esc(d.priority)}">${label(d.priority)}</dd>
      <dt>Target time</dt><dd>${esc(d.estimated_sla_hours)} hours</dd></dl>
      <h3>Text with personal details masked</h3><div class="box">${esc(d.masked_text)}</div>
      ${d.similar_cases.length ? `<h3>How similar cases were resolved</h3>${d.similar_cases.slice(0, 3).map(c => `<div class="box">${esc(c.resolution_text)}<br><span class="muted">${esc(c.resolution_days)} days</span></div>`).join("")}` : ""}
      <button id="send">Submit complaint</button>`;
    $("#send").onclick = e => busy(e.target, async () => {
      const { duplicate_count, similar_cases, ...fields } = d;
      const r = await api.submit({ ...fields, raw_text: data.raw_text, language: data.language, locality: `${data.area}: ${data.locality || "Not given"}` });
      toast(`Complaint ${r.grievance_id} submitted.`);
      location.hash = "mine";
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
const row = t => `<li><button class="ticket" data-id="${esc(t.grievance_id)}">
  <strong>${esc(t.summary)}</strong><span class="tag ${esc(t.status)}">${label(t.status)}</span>
  <span class="muted">${esc(t.grievance_id)}, ${esc(t.department)}, ${esc(t.taluka)}. <span class="${esc(t.priority)}">${label(t.priority)} priority</span></span>
  ${t.others ? `<span class="same">${t.others} other report(s) of this type in your taluka</span>` : ""}
  ${deadline(t)}</button>${session.user.role === "CITIZEN" && ["OPEN", "HUMAN_REVIEW"].includes(t.status) ? `<button type="button" class="del" data-del="${esc(t.grievance_id)}">Delete</button>` : ""}</li>`;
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
  app.innerHTML = `<h1>My complaints</h1><div id="list"></div>`;
  const box = $("#list");
  load(box, async () => {
    const [mine, others] = await Promise.all([api.mine(), api.similar().catch(() => ({}))]);
    drawList(box, mine.tickets.map(t => ({ ...t, others: others[t.grievance_id] })), `You have no complaints yet. <a href="#file">File your first one</a>.`);
  });
}

function queueView() {
  const options = list => list.map(v => `<option value="${v}">${label(v)}</option>`).join("");
  app.innerHTML = `<h1>Complaint queue</h1><div id="counts"></div>
    <div class="row"><label>Search<input id="search" type="search" placeholder="ID, summary or department"></label>
    <label>Status<select id="status"><option value="">All</option>${options(["OPEN", "IN_PROGRESS", "HUMAN_REVIEW", "RESOLVED", "CLOSED"])}</select></label>
    <label>Priority<select id="priority"><option value="">All</option>${options(["CRITICAL", "HIGH", "MEDIUM", "LOW"])}</select></label></div><div id="list"></div>`;
  const box = $("#list");
  let tickets = [];
  const filter = () => {
    const q = $("#search").value.toLowerCase(), s = $("#status").value, p = $("#priority").value;
    drawList(box, tickets.filter(t => (!s || t.status === s) && (!p || t.priority === p) &&
      `${t.grievance_id} ${t.summary} ${t.department}`.toLowerCase().includes(q)), "No complaints match these filters.");
  };
  load(box, async () => {
    tickets = (await api.queue({})).tickets;
    const late = tickets.filter(t => !done(t) && Date.parse(t.sla_deadline) < Date.now()).length;
    $("#counts").innerHTML = donut(tickets) + `<p class="muted">${late} overdue</p>`;
    filter();
  });
  ["#search", "#status", "#priority"].forEach(s => ($(s).oninput = filter));
}

/* Detail, history, officer update and citizen dispute */
async function showDetail(t) {
  const officer = session.user.role === "OFFICER";
  dialog.innerHTML = `<div class="row" style="justify-content:space-between"><h2>${esc(t.grievance_id)}</h2><button class="ghost" id="close">Close</button></div>
    <p>${esc(t.summary)}</p><div class="box">${esc(t.masked_text)}</div>
    <dl><dt>Status</dt><dd>${label(t.status)}</dd><dt>Department</dt><dd>${esc(t.department)}</dd>
    <dt>Filed</dt><dd>${date(t.created_at)}</dd><dt>Deadline</dt><dd>${date(t.sla_deadline)}</dd>
    ${officer ? `<dt>Citizen</dt><dd>${esc(t.citizen_name)}, ${esc(t.citizen_mobile)}</dd>` : ""}
    ${t.resolution_notes ? `<dt>Resolution</dt><dd>${esc(t.resolution_notes)}</dd>` : ""}</dl>
    ${officer ? `<h3>Suggested procedure</h3><div class="box">${esc(t.suggested_sop || "None")}</div>
    <form id="update"><label>New status<select name="status">${["OPEN", "IN_PROGRESS", "HUMAN_REVIEW", "RESOLVED", "CLOSED"].map(s => `<option value="${s}" ${s === t.status ? "selected" : ""}>${label(s)}</option>`).join("")}</select></label>
    <label>Resolution notes<textarea name="resolution_notes">${esc(t.resolution_notes)}</textarea></label><button>Save update</button></form>`
    : done(t) ? `<form id="dispute"><label>Not solved? Tell us why<textarea name="reason" required></textarea></label><button>Reopen complaint</button></form>` : ""}
    <h3 style="margin-top:1.5rem">History</h3><div id="history"></div>`;
  $("#close").onclick = () => dialog.close();
  if (!dialog.open) dialog.showModal();
  const saved = msg => { dialog.close(); render(); toast(msg); };
  const update = $("#update"), dispute = $("#dispute");
  if (update) onSubmit(update, async data => { await api.update(t.grievance_id, data); saved("Update saved."); });
  if (dispute) onSubmit(dispute, async data => { await api.dispute(t.grievance_id, data.reason); saved("Complaint reopened."); });
  const history = $("#history");
  load(history, async () => {
    const d = await api.detail(t.grievance_id);
    history.innerHTML = `<p class="muted">Reports in this cluster: ${esc(d.cluster_count)}</p>` + (d.audit_logs.length
      ? `<ol class="route">${d.audit_logs.map(a => `<li><b>${label(a.action_type)}</b><span>${date(a.timestamp)}</span><span>${esc(a.reasoning)}</span></li>`).join("")}</ol>`
      : "<p>No activity recorded yet.</p>");
  });
}

/* Policy Admin Version Management Dashboard (V1-V4) */
function policyAdminView() {
  app.innerHTML = `<h1>Policy Version Management</h1>
    <p class="muted">Single database schema · immutable version-scoped snapshots · atomic sequential activation (V1 → V4). No citizen PII or raw complaint text is exposed here.</p>
    <div id="pa-overview" class="panel"><p class="muted">Loading active policy…</p></div>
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
    </section>`;

  const renderErrors = (errs) => Array.isArray(errs)
    ? `<table style="width:100%;border-collapse:collapse"><thead><tr><th>File</th><th>Row</th><th>Cause</th></tr></thead><tbody>${errs.map(e => `<tr><td>${esc(e.file)}</td><td>${esc(e.row)}</td><td>${esc(e.cause)}</td></tr>`).join("")}</tbody></table>`
    : `<p class="error">${esc(errs)}</p>`;

  const showPreview = async (vid) => {
    const pBox = $("#pa-preview"), iBox = $("#pa-impact");
    pBox.innerHTML = `<p class="muted">Loading ${esc(vid)} snapshot…</p>`;
    try {
      const [pv, imp] = await Promise.all([api.policyPreview(vid), api.policyImpact(vid)]);
      const s = pv.snapshot || {};
      const fieldRows = Object.entries(s.fields || {}).map(([k, f]) => `<tr><td><code>${esc(k)}</code></td><td>${esc(f.kind)}</td><td><code>${esc(f.rule || "—")}</code></td><td>${esc(f.prompt)}</td></tr>`).join("");
      const catRows = Object.entries(s.categories || {}).slice(0, 15).map(([k, c]) => `<tr><td><code>${esc(k)}</code></td><td>${esc(c.dept)}</td><td>${esc(c.days)}d</td><td>${esc(c.mode)}</td><td>${esc(c.sup)}|${esc(c.sen)}h</td><td>${c.sensitive || c.hidden ? "Protected" : "Standard"}</td></tr>`).join("");
      pBox.innerHTML = `<h3>${esc(pv.version_id)} (${pv.is_active ? "ACTIVE" : "READ-ONLY HISTORY"})</h3>
        <p class="muted">Digest: <code>${esc((pv.content_digest || "").slice(0, 16))}…</code> · Activated: ${date(pv.activated_at)}</p>
        <p><strong>${Object.keys(s.departments || {}).length}</strong> departments · <strong>${Object.keys(s.fields || {}).length}</strong> dynamic fields · <strong>${Object.keys(s.categories || {}).length}</strong> categories · <strong>${Object.keys(s.local_rules || {}).length}</strong> local rules</p>
        ${fieldRows ? `<h4>Dynamic Fields</h4><table style="width:100%;border-collapse:collapse"><thead><tr><th>Field</th><th>Type</th><th>Constraint</th><th>Prompt</th></tr></thead><tbody>${fieldRows}</tbody></table>` : ""}
        <h4>Categories (first 15 shown)</h4><table style="width:100%;border-collapse:collapse"><thead><tr><th>ID</th><th>Dept</th><th>SLA</th><th>Evidence</th><th>Escalation</th><th>Policy</th></tr></thead><tbody>${catRows}</tbody></table>`;

      iBox.innerHTML = `<h4>Affected Grievances (${esc(imp.total_affected)})</h4>` + (imp.cases.length
        ? `<table style="width:100%;border-collapse:collapse"><thead><tr><th>ID</th><th>Submitted</th><th>Dept</th><th>SLA Due</th><th>Missing</th><th>Evidence</th><th>Audit</th></tr></thead><tbody>${imp.cases.map(c => `<tr><td><code>${esc(c.grievance_id)}</code></td><td>${date(c.original_submitted_at)}</td><td>${esc(c.old_department)} → ${esc(c.new_department)}</td><td>${date(c.new_sla_deadline)}</td><td>${esc((c.missing_fields || []).join(", ") || "—")}</td><td>${esc(c.evidence_count)}</td><td>${esc(c.audit_count)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No grievances re-evaluated on ${esc(vid)}.</p>`);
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
      const d = await api.policyCompare(fromV, toV);
      const section = (title, obj) => `<h4>${esc(title)}</h4><p class="muted">+${obj.added.length} added · -${obj.removed.length} removed · ${obj.changed.length} changed</p>` +
        (obj.added.length ? `<p><strong>Added:</strong> ${esc(obj.added.join(", "))}</p>` : "") +
        (obj.changed.length ? `<table style="width:100%;border-collapse:collapse"><thead><tr><th>Key</th><th>${esc(fromV)}</th><th>${esc(toV)}</th></tr></thead><tbody>${obj.changed.slice(0, 20).map(ch => `<tr><td><code>${esc(ch.key)}</code></td><td><code>${esc(JSON.stringify(ch.from))}</code></td><td><code>${esc(JSON.stringify(ch.to))}</code></td></tr>`).join("")}</tbody></table>` : "");
      box.innerHTML = section("Departments", d.departments) + section("Dynamic Fields", d.fields) + section("Categories", d.categories) + section("Local Rules", d.local_rules);
    } catch (err) {
      box.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    }
  });

  refresh();
}

/* Routing */
function render() {
  const user = session.user, page = location.hash.slice(1);
  if (dialog.open) dialog.close();
  if (!user) { $("#nav").innerHTML = ""; return home(); }
  const links = user.role === "POLICY_ADMIN"
    ? [["policy-admin", "Policy Versions"]]
    : ["OFFICER", "DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"].includes(user.role)
      ? [["queue", "Queue"]]
      : [["home", "Home"], ["file", "File a complaint"], ["mine", "My complaints"]];
  const current = links.some(([k]) => k === page) ? page : links[0][0];
  $("#nav").innerHTML = links.map(([k, v]) => `<a href="#${k}" ${k === current ? 'aria-current="page"' : ""}>${v}</a>`).join("") +
    `<button class="ghost" id="out">Sign out</button>`;
  $("#out").onclick = () => { session.user = null; location.hash = ""; render(); };
  ({ home: dashView, file: fileView, mine: mineView, queue: queueView, "policy-admin": policyAdminView })[current]();
}
addEventListener("hashchange", () => { if (location.hash !== "#app") render(); });
render();
