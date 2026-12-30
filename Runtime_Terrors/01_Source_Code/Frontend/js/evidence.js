/* Extension 04: Field Verification, Photo Upload & Independent Human Review UI */
(() => {
  "use strict";

  const _blobUrls = new Set();

  function revokePreviews() {
    _blobUrls.forEach(u => { try { URL.revokeObjectURL(u); } catch {} });
    _blobUrls.clear();
  }

  function makeIdemKey(prefix) {
    if (window.crypto && crypto.randomUUID) return `${prefix}-${crypto.randomUUID()}`;
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }

  function roleKey() {
    try {
      const r = (typeof session !== "undefined" && session.user?.role) ? session.user.role : "";
      return r === "OFFICER" ? "DUTY_OFFICER" : r;
    } catch { return ""; }
  }

  function isStaff() {
    return ["DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"].includes(roleKey());
  }

  function isReviewer() {
    return ["SUPERVISOR", "SENIOR_OFFICER"].includes(roleKey());
  }

  async function hydratePreviews(container) {
    const imgs = container.querySelectorAll("img[data-att-id]");
    for (const img of imgs) {
      const attId = img.dataset.attId;
      try {
        const url = await api.fetchAttachmentBlobUrl(attId);
        if (!img.isConnected) { URL.revokeObjectURL(url); continue; }
        _blobUrls.add(url);
        img.src = url;
        img.hidden = false;
      } catch {
        const note = img.nextElementSibling;
        if (note && note.classList.contains("ev-img-fallback")) note.hidden = false;
      }
    }
  }

  function findingsGroup(title, items, cls) {
    if (!items.length) return "";
    return `<div style="margin:.45rem 0">
      <strong class="${cls}" style="font-size:.82rem">${esc(title)} (${items.length})</strong>
      <ul class="hs-list" style="margin:.2rem 0 0 1.1rem;font-size:.84rem">
        ${items.map(x => `<li><b>${esc(x.code)}</b>: ${esc(x.detail)}${x.related_grievance_id ? ` <span class="tag">${esc(x.related_grievance_id)}</span>` : ""}</li>`).join("")}
      </ul>
    </div>`;
  }

  window.renderEvidencePanel = async function renderEvidencePanel(container, grievanceId, onUpdated) {
    if (!container) return;
    revokePreviews();
    container.innerHTML = `<p class="muted">Loading field verification evidence…</p>`;

    let data;
    try {
      data = await api.evidenceList(grievanceId);
    } catch (e) {
      container.innerHTML = `<p class="error">${esc(e.message)}</p>`;
      return;
    }
    if (!container.isConnected) return;

    const atts = data.attachments || [];
    const evs = data.evidence_submissions || [];
    const revHist = data.review_history || [];
    const curRev = Number(data.rev || 1);
    const staff = isStaff();
    const reviewer = isReviewer();
    const attemptCount = Number(data.evidence_attempt_count || 0);
    const maxAttempts = Number(data.max_evidence_attempts || 5);
    const remainingAttempts = Math.max(0, Number(data.remaining_attempts ?? (maxAttempts - attemptCount)));
    const lockedForMe = Boolean(data.locked_for_current_user);
    const myId = session.user?.user_id || session.user?.id || null;

    const attemptBanner = staff ? `<div class="conn-banner ${lockedForMe ? "" : attemptCount > 0 ? "" : "ok"}" style="margin:.45rem 0;${lockedForMe ? "border-color:var(--bad);background:#fef6f5;color:#7a1c14" : ""}">
      <strong>E4 Verification Attempts: Attempt ${esc(attemptCount)} / ${esc(maxAttempts)} — ${esc(remainingAttempts)} remaining</strong>
      ${lockedForMe
        ? `<div style="font-size:.86rem;margin-top:.2rem">Your account is locked from submitting more proof on this ticket after exceeding ${esc(maxAttempts)} failed attempts. The case has been escalated to your department supervisor for reassignment.</div>`
        : attemptCount > 0
          ? `<div style="font-size:.84rem;margin-top:.2rem">Suspicious uploads count toward the ${esc(maxAttempts)}-attempt limit and escalate automatically at ${esc(maxAttempts)}/${esc(maxAttempts)}.</div>`
          : `<div style="font-size:.82rem;margin-top:.2rem">Missing EXIF or blurry photos are marked Uncertain (not suspicious) and do not consume attempts.</div>`}
    </div>` : "";

    const cleanBaselines = atts.filter(a => a.scan_status === "CLEAN" && (a.purpose === "ISSUE" || a.purpose === "BEFORE"));
    const cleanAfters = atts.filter(a => a.scan_status === "CLEAN" && a.purpose === "AFTER");

    const attGrid = atts.length ? `<div class="ev-grid">${atts.map(a => `
      <div class="ev-card" style="padding:.6rem">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.35rem">
          <span class="ev-badge badge-info">${esc(a.purpose)}</span>
          <span class="tag">${esc(a.scan_status)}</span>
        </div>
        ${a.scan_status === "CLEAN"
          ? `<img data-att-id="${esc(a.attachment_id)}" alt="${esc(a.purpose)} photo" hidden style="width:100%;max-height:170px;object-fit:cover;border-radius:6px;display:block">
             <span class="muted ev-img-fallback" hidden style="font-size:.8rem">Preview unavailable</span>`
          : `<div class="muted" style="font-size:.8rem;padding:.5rem 0">File is ${esc(a.scan_status.toLowerCase())}; preview blocked until scanned.</div>`}
        <div class="muted" style="font-size:.75rem;margin-top:.35rem">
          ${esc(a.attachment_id)} · ${esc(a.width)}×${esc(a.height)} ·
          ${a.metadata_status?.has_capture_time ? "Time metadata present (unverified EXIF)" : "No timestamp (EXIF absent)"} ·
          ${a.metadata_status?.has_gps ? "GPS hint present (unverified EXIF)" : "No GPS (EXIF absent)"}
        </div>
        ${(a.metadata_status?.missing_metadata_reasons?.length) ? `<div class="muted" style="font-size:.72rem;margin-top:.2rem">Policy: missing EXIF is treated as uncertain, never fabricated or treated as fraud.</div>` : ""}
        ${a.scan_status === "QUARANTINED" ? `<button type="button" class="ghost" data-scan-att="${esc(a.attachment_id)}" style="margin-top:.35rem;padding:.2rem .6rem;min-height:0">Scan &amp; sanitize</button>` : ""}
      </div>`).join("")}</div>` : `<p class="muted">No photographs uploaded yet for this grievance.</p>`;

    const uploadForm = !staff ? `
      <form id="evCitizenUpload" class="ev-card">
        <strong>Upload Issue Photograph</strong>
        <label>Photo (JPEG, PNG, or WebP, max 5 MB)<input type="file" name="file" accept="image/jpeg,image/png,image/webp" required></label>
        <button type="submit">Upload issue photo</button>
      </form>` : `
      <form id="evOfficerUpload" class="ev-card">
        <strong>Upload Officer Field Photograph</strong>
        <div class="row">
          <label>Photo type<select name="purpose" ${lockedForMe ? "disabled" : ""}><option value="BEFORE">BEFORE repair</option><option value="AFTER">AFTER repair</option></select></label>
          <label>Photo (JPEG, PNG, or WebP, max 5 MB)<input type="file" name="file" accept="image/jpeg,image/png,image/webp" required ${lockedForMe ? "disabled" : ""}></label>
        </div>
        <button type="submit" class="ghost" ${lockedForMe ? "disabled" : ""}>Upload &amp; scan photo</button>
      </form>
      <form id="evLinkForm" class="ev-card">
        <strong>Submit Evidence Pair for Verification &amp; Review</strong>
        <div class="row">
          <label>Baseline (ISSUE / BEFORE)<select name="baseline_attachment_id" required ${lockedForMe ? "disabled" : ""}>
            <option value="">Select baseline…</option>
            ${cleanBaselines.map(a => `<option value="${esc(a.attachment_id)}">${esc(a.purpose)} — ${esc(a.attachment_id)}</option>`).join("")}
          </select></label>
          <label>After repair (AFTER)<select name="after_attachment_id" required ${lockedForMe ? "disabled" : ""}>
            <option value="">Select after photo…</option>
            ${cleanAfters.map(a => `<option value="${esc(a.attachment_id)}">${esc(a.purpose)} — ${esc(a.attachment_id)}</option>`).join("")}
          </select></label>
        </div>
        <label>Repair notes<textarea name="work_note" style="min-height:60px" placeholder="Describe work completed" ${lockedForMe ? "disabled" : ""}></textarea></label>
        <label style="display:flex;gap:.5rem;align-items:center;font-weight:500"><input type="checkbox" name="landmark_confirmed" style="width:auto;margin:0" ${lockedForMe ? "disabled" : ""}>I confirm the same landmark appears in both photos</label>
        ${(!cleanBaselines.length || !cleanAfters.length) ? `<p class="muted" style="font-size:.82rem;margin:.35rem 0">${!cleanBaselines.length && !cleanAfters.length ? "Upload a baseline (ISSUE / BEFORE) photo and an AFTER repair photo to submit an evidence bundle." : !cleanAfters.length ? "Baseline photo ready — upload an AFTER repair photo above to verify the repair pair and submit for independent human review." : "AFTER photo ready — upload or select a baseline (ISSUE / BEFORE) photo to submit for review."}</p>` : ""}
        <button type="submit" ${(lockedForMe || !cleanBaselines.length || !cleanAfters.length) ? "disabled" : ""}>${lockedForMe ? "Locked — escalated to supervisor" : "Verify & submit for human review"}</button>
      </form>`;

    const evCards = evs.length ? evs.map(ev => {
      const fList = ev.ai_findings || [];
      const verdictItem = fList.find(x => x.code === "VERDICT");
      const diffItem = fList.find(x => x.code === "DIFFERENCE_SCORE");
      const explItem = fList.find(x => x.code === "AI_EXPLANATION");
      const matched = fList.filter(x => x.bucket === "matched");
      const suspicious = fList.filter(x => x.bucket === "suspicious");
      const uncertain = fList.filter(x => x.bucket === "uncertain");
      const verdict = ev.verdict || verdictItem?.detail || "PENDING_REVIEW";
      const diffScore = ev.difference_score ?? (diffItem ? Number(diffItem.detail) : null);
      const badgeCls = verdict === "PLAUSIBLE" ? "badge-ok" : verdict === "SUSPICIOUS" ? "ev-SUSPICIOUS" : "ev-NEEDS_MORE_EVIDENCE";

      return `<div class="ev-card" style="margin-top:.65rem">
        <div class="row" style="justify-content:space-between;align-items:center">
          <strong>${esc(ev.evidence_id)} (Cycle ${esc(ev.repair_cycle)})</strong>
          <div class="row">
            <span class="ev-badge ${badgeCls}">${esc(label(verdict))}</span>
            ${diffScore !== null && !Number.isNaN(diffScore) ? `<span class="tag">Diff: ${esc((Number(diffScore) * 100).toFixed(1))}%</span>` : ""}
            <span class="tag">Review: ${esc(label(ev.review_decision))}</span>
            <span class="tag">AI: ${esc(ev.ai_assessment_status)}${ev.ai_model_version ? ` (${esc(ev.ai_model_version)})` : ""}</span>
          </div>
        </div>
        <p style="margin:.45rem 0;font-size:.88rem">${esc(explItem?.detail || ev.ai_uncertainty || "")}</p>
        ${ev.uncertainty_flags?.length ? `<p class="muted" style="font-size:.78rem">Flags: ${ev.uncertainty_flags.map(f => `<span class="tag">${esc(f)}</span>`).join(" ")}</p>` : ""}
        ${findingsGroup("Matched observations", matched, "LOW")}
        ${findingsGroup("Suspicious observations", suspicious, "CRITICAL")}
        ${findingsGroup("Uncertain / missing evidence", uncertain, "MEDIUM")}
        <p class="muted" style="font-size:.78rem;margin:.5rem 0 0"><em>${esc(data.disclaimer || "An AI assessment alone cannot prove that a repair happened.")}</em></p>
        ${ev.review_reason ? `<div class="box" style="margin-top:.45rem"><b>Human review (${esc(label(ev.review_decision))}):</b> ${esc(ev.review_reason)}</div>` : ""}
        ${reviewer && ev.review_decision !== "APPROVED" ? `<form class="evReviewForm" data-ev-id="${esc(ev.evidence_id)}" style="margin-top:.5rem;border-top:1px solid var(--line);padding-top:.5rem">
          <div class="row">
            <label>Decision<select name="decision"><option value="APPROVED">Approve</option><option value="NEEDS_MORE_EVIDENCE">Request more evidence</option><option value="REJECTED">Reject</option></select></label>
            <label>Reviewer remarks<input name="reason" required minlength="3" placeholder="Explain decision"></label>
          </div>
          <button type="submit" class="ghost">Record review decision</button>
        </form>` : ""}
      </div>`;
    }).join("") : `<p class="muted">No evidence bundles submitted for review yet.</p>`;

    const histHtml = revHist.length ? `<h4 style="margin:.85rem 0 .25rem">Evidence Review Audit History</h4><ol class="route" style="margin-top:.3rem">${revHist.map(h => `<li><b>${esc(h.evidence_id)} → ${esc(label(h.decision))}</b><span>${esc(date(h.created_at))}</span><span>${esc(h.reason)}</span></li>`).join("")}</ol>` : "";

    container.innerHTML = `${attemptBanner}${attGrid}${uploadForm}${evCards}${histHtml}`;
    hydratePreviews(container);

    // Handlers
    container.querySelectorAll("[data-scan-att]").forEach(btn => {
      btn.onclick = () => busy(btn, async () => {
        await api.scanAttachment(btn.dataset.scanAtt);
        toast("Image scanned & sanitized.");
        renderEvidencePanel(container, grievanceId, onUpdated);
      });
    });

    const cUp = $("#evCitizenUpload", container);
    if (cUp) cUp.onsubmit = e => {
      e.preventDefault();
      const file = cUp.file.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      fd.append("purpose", "ISSUE");
      fd.append("rev", String(curRev));
      busy(cUp.querySelector("button"), async () => {
        const res = await api.uploadCaseImage(grievanceId, fd, makeIdemKey("issue"));
        await api.scanAttachment(res.attachment_id);
        toast("Issue photo uploaded & scanned.");
        renderEvidencePanel(container, grievanceId, onUpdated);
      });
    };

    const oUp = $("#evOfficerUpload", container);
    if (oUp) oUp.onsubmit = e => {
      e.preventDefault();
      const file = oUp.file.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      fd.append("purpose", oUp.purpose.value);
      fd.append("rev", String(curRev));
      busy(oUp.querySelector("button"), async () => {
        const res = await api.uploadCaseImage(grievanceId, fd, makeIdemKey("ev"));
        await api.scanAttachment(res.attachment_id);
        toast(`${oUp.purpose.value} photo uploaded & scanned.`);
        renderEvidencePanel(container, grievanceId, onUpdated);
      });
    };

    const lForm = $("#evLinkForm", container);
    if (lForm) onSubmit(lForm, async fd => {
      const evRes = await api.linkEvidence(grievanceId, {
        rev: curRev,
        baseline_attachment_id: fd.baseline_attachment_id,
        after_attachment_id: fd.after_attachment_id,
        work_note: fd.work_note || "",
        landmark_confirmed: Boolean(lForm.landmark_confirmed.checked)
      });
      if (evRes.escalated_to_supervisor) {
        toast(`Attempt ${evRes.attempt_count}/${evRes.max_attempts} failed — locked and escalated to supervisor.`);
      } else if (evRes.verdict === "SUSPICIOUS") {
        toast(`Suspicious evidence recorded. Attempt ${evRes.attempt_count}/${evRes.max_attempts} — ${evRes.remaining_attempts} remaining.`);
      } else {
        toast("Evidence verified & submitted for independent human review.");
      }
      renderEvidencePanel(container, grievanceId, onUpdated);
      if (onUpdated) onUpdated();
    });

    container.querySelectorAll(".evReviewForm").forEach(form => {
      onSubmit(form, async fd => {
        await api.reviewEvidence(form.dataset.evId, fd);
        toast(`Review recorded: ${fd.decision}`);
        renderEvidencePanel(container, grievanceId, onUpdated);
        if (onUpdated) onUpdated();
      });
    });
  };

  window.renderPendingEvidenceBanner = async function renderPendingEvidenceBanner(container) {
    if (!container || !isReviewer()) return;
    try {
      const data = await api.pendingEvidence();
      const items = data.items || [];
      if (!items.length || !container.isConnected) { container.innerHTML = ""; return; }
      container.innerHTML = `<div class="conn-banner" style="margin:.75rem 0">
        <strong>Pending Field Evidence Reviews (${items.length}):</strong>
        ${items.slice(0, 5).map(i => `<span class="tag">${esc(i.grievance_id)} (${esc(i.evidence_id)})</span>`).join(" ")}
      </div>`;
    } catch { container.innerHTML = ""; }
  };
})();
