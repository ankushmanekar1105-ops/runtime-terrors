/* Extension 03: Department Dependencies, Task Ownership, Verification & Hand-off Loop Escalation UI */
(() => {
  "use strict";

  const DEPTS = [
    ["D001", "Road Maintenance Department (PWD)"],
    ["D002", "Water Operations Cell (Water Supply)"],
    ["D003", "Sanitation Department"],
    ["D005", "Electricity Distribution Department"]
  ];

  // Exact 5 visual states required by Extension 03:
  // GREEN = Ready / In progress, YELLOW = Blocked, BLUE = Waiting for verification,
  // RED = Hand-off loop detected / escalation required, GREY = Completed.
  function stateVisual(st, loopFlagged, verStatus) {
    if (loopFlagged || st === "ESCALATED" || st === "HANDOFF_LOOP_DETECTED" || st === "REJECTED") {
      return { node: "tk-state-red", badge: "tk-badge-red", text: loopFlagged || st === "ESCALATED" ? "HANDOFF_LOOP_DETECTED" : label(st) };
    }
    if (st === "COMPLETED" && verStatus === "VERIFIED") {
      return { node: "tk-state-grey", badge: "tk-badge-grey", text: "Completed · Verified" };
    }
    if (st === "COMPLETED" || st === "PENDING_VERIFICATION") {
      return { node: "tk-state-blue", badge: "tk-badge-blue", text: st === "COMPLETED" ? "Completed · Unverified" : "Waiting for verification" };
    }
    if (st === "BLOCKED" || st === "PENDING" || st === "ON_HOLD") {
      return { node: "tk-state-yellow", badge: "tk-badge-yellow", text: st === "BLOCKED" ? "Blocked" : label(st) };
    }
    return { node: "tk-state-green", badge: "tk-badge-green", text: st === "IN_PROGRESS" ? "In progress" : "Ready" };
  }

  function verifyBadge(verStatus) {
    const v = verStatus || "UNVERIFIED";
    const cls = v === "VERIFIED" ? "tk-badge-grey" : v === "PENDING_VERIFICATION" ? "tk-badge-blue" : v === "REJECTED" ? "tk-badge-red" : "tk-badge-yellow";
    return `<span class="ev-badge ${cls}">Verification: ${esc(v)}</span>`;
  }

  function renderLegend() {
    return `<div class="tk-legend" aria-label="Task status legend">
      <span><i style="background:#2e7d32"></i>Green: Ready / In progress</span>
      <span><i style="background:#d97706"></i>Yellow: Blocked</span>
      <span><i style="background:#1d4ed8"></i>Blue: Waiting for verification</span>
      <span><i style="background:#c62828"></i>Red: Hand-off loop / Escalated</span>
      <span><i style="background:#6b7280"></i>Grey: Completed</span>
    </div>`;
  }

  function renderDependencySummary(tasks) {
    if (!tasks || !tasks.length) return "";
    const edges = [];
    const byId = new Map(tasks.map(t => [t.task_id, t]));
    tasks.forEach(t => {
      (t.dependencies || []).forEach(dep => {
        const src = byId.get(dep.task_id);
        edges.push(`<b>${esc(src ? src.department_name : dep.department_name)}</b> (${esc(dep.task_id)}) → <b>${esc(t.department_name)}</b> (${esc(t.task_id)})`);
      });
    });
    const parallel = tasks.filter(t => !(t.dependencies || []).length && !tasks.some(o => (o.dependencies || []).some(d => d.task_id === t.task_id)));
    return `<div class="tk-dep-graph">
      <strong>Dependency Flow:</strong> ${edges.length ? edges.join(" · ") : "No blocking dependencies"}
      ${parallel.length ? `<div class="muted" style="margin-top:.2rem">Parallel / Independent: ${parallel.map(p => `${esc(p.department_name)} (${esc(p.task_id)})`).join(", ")}</div>` : ""}
    </div>`;
  }

  function currentRole() {
    try {
      const r = (typeof session !== "undefined" && session.user?.role) ? session.user.role : "";
      return r === "OFFICER" ? "DUTY_OFFICER" : r;
    } catch (_) {
      return "";
    }
  }

  function showTaskModal(taskId, onDone) {
    dialog.innerHTML = `<div class="row" style="justify-content:space-between"><h2>Task ${esc(taskId)}</h2><button class="ghost" id="close">Close</button></div><div id="taskModalBody"><p class="muted">Loading task history…</p></div>`;
    $("#close").onclick = () => dialog.close();
    if (!dialog.open) dialog.showModal();

    const body = $("#taskModalBody");
    api.taskHistory(taskId).then(data => {
      if (!body.isConnected) return;
      const t = data.task;
      const vis = stateVisual(t.status, t.loop_flagged, t.verification_status);
      const isVerifiedDone = t.status === "COMPLETED" && t.verification_status === "VERIFIED";
      const transfers = data.transfer_history || [];
      const statuses = data.status_history || [];
      const escs = data.escalations || [];
      const blockers = t.blocked_by || [];
      const isReviewer = ["SUPERVISOR", "SENIOR_OFFICER"].includes(currentRole());

      body.innerHTML = `
        <div class="row" style="margin:.4rem 0 .75rem">
          <span class="ev-badge ${vis.badge}">${esc(vis.text)}</span>
          ${verifyBadge(t.verification_status)}
          <span class="tag">${esc(t.grievance_id)}</span>
          ${t.loop_flagged ? `<span class="ev-badge tk-badge-red">HAND-OFF LOOP DETECTED</span>` : ""}
        </div>
        <h3 style="margin-top:.2rem">${esc(t.title)}</h3>
        <p class="muted">${esc(t.description)}</p>
        <dl>
          <dt>Department</dt><dd>${esc(t.department_name)} (${esc(t.department_id)})</dd>
          <dt>Assigned Officer</dt><dd>${esc(t.assigned_officer_name || "Unassigned")}</dd>
          ${t.escalation_owner_name ? `<dt>Escalation Owner</dt><dd class="HIGH"><b>${esc(t.escalation_owner_name)}</b> (transfers locked until resolved)</dd>` : ""}
          <dt>Priority</dt><dd class="${esc(t.priority)}">${label(t.priority)} · ${t.is_mandatory ? "Mandatory for closure" : "Optional"}</dd>
          <dt>Deadline</dt><dd>${t.deadline ? esc(date(t.deadline)) : "Starts on dependency verification"}${t.relative_deadline_hours ? ` (${esc(t.relative_deadline_hours)}h SLA)` : ""}${t.overdue ? ' <span class="HIGH">(Overdue)</span>' : ""}</dd>
          <dt>Remaining time</dt><dd>${esc(t.remaining_time_label || "—")}</dd>
          <dt>Verification Status</dt><dd><b>${esc(t.verification_status || "UNVERIFIED")}</b>${t.verification_reason ? ` — ${esc(t.verification_reason)}` : ""}</dd>
          <dt>Dependencies</dt><dd>${t.dependencies?.length ? t.dependencies.map(d => `${esc(d.task_id)} (${esc(d.department_name)}: ${label(d.status)} / ${esc(d.verification_status || "UNVERIFIED")})`).join(", ") : "None — runs in parallel / ready"}</dd>
          ${t.verified_by_name ? `<dt>Verified / Reviewed By</dt><dd>${esc(t.verified_by_name)} at ${esc(date(t.verified_at))}</dd>` : ""}
        </dl>
        ${blockers.length ? `<div class="conn-banner"><strong>BLOCKED:</strong> Waiting for ${blockers.map(b => `${esc(b.task_id)} — ${esc(b.title)} (${esc(b.department_name)}, ${label(b.status)} / ${esc(b.verification_status || "UNVERIFIED")})`).join("; ")}.</div>` : ""}

        <div class="row" style="margin:.75rem 0;flex-wrap:wrap">
          ${t.status === "READY" && !blockers.length && !t.transfer_blocked ? `<button type="button" id="tkStart">Start task</button>` : ""}
          ${["READY", "IN_PROGRESS"].includes(t.status) && !blockers.length && !t.transfer_blocked ? `<button type="button" class="ghost" id="tkSubmitVerify">${t.verification_status === "REJECTED" ? "Resubmit for verification" : "Submit for verification"}</button>` : ""}
        </div>

        ${isReviewer && !isVerifiedDone && !blockers.length && !t.transfer_blocked ? `<form id="tkVerifyForm" class="ev-card">
          <strong>Authorized Verification Review (${esc(t.verification_status || "UNVERIFIED")})</strong>
          <label>Verification / Rejection Notes<input name="verification_notes" id="tkVerifyNotes" placeholder="Required if rejecting; optional confirmation note if approving"></label>
          <div class="row">
            <button type="button" id="tkVerifyOk">Approve verification</button>
            <button type="button" class="ghost" id="tkVerifyReject">Reject verification</button>
          </div>
        </form>` : ""}

        ${!t.transfer_blocked && !isVerifiedDone ? `<form id="tkNotesForm" class="ev-card">
          <strong>Update Progress / Resolution Notes</strong>
          <label>Notes<input name="progress_notes" value="${esc(t.progress_notes || "")}" placeholder="Field progress or repair details"></label>
          <button type="submit" class="ghost">Save notes</button>
        </form>
        <form id="tkAssignForm" class="ev-card">
          <strong>Assign / Reassign Responsible Officer</strong>
          <div class="row">
            <label>Department<select name="department_id">${DEPTS.map(([id, n]) => `<option value="${id}" ${id === t.department_id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
            <label>Officer Name<input name="assigned_officer_name" required value="${esc(t.assigned_officer_name || "")}" placeholder="Responsible Officer name"></label>
          </div>
          <label>Reason<input name="reason" value="Ownership assignment"></label>
          <button type="submit" class="ghost">Save owner assignment</button>
        </form>
        <form id="tkTransferForm" class="ev-card">
          <strong>Transfer Task to Another Department</strong>
          <div class="row">
            <label>Destination<select name="to_department_id">${DEPTS.filter(([id]) => id !== t.department_id).map(([id, n]) => `<option value="${id}">${id} — ${n}</option>`).join("")}</select></label>
            <label>New officer (optional)<input name="to_officer_name" placeholder="Duty Officer name"></label>
          </div>
          <label>Reason for transfer<input name="reason" required placeholder="Why this department should handle it"></label>
          <label>Progress notes (optional)<input name="progress_notes" placeholder="Describe any actual work completed"></label>
          <label style="display:flex;gap:.5rem;align-items:center;font-weight:500"><input type="checkbox" name="meaningful_progress" style="width:auto;margin:0">Meaningful progress was made before this transfer</label>
          <button>Transfer task</button>
        </form>` : ""}

        ${(t.loop_flagged || t.status === "ESCALATED") ? (currentRole() === "SENIOR_OFFICER" ? `<form id="tkResolveForm" class="ev-card" style="border-color:var(--bad)">
          <strong class="HIGH">Senior Officer Loop Resolution (Override Lock)</strong>
          <p class="muted" style="margin:.25rem 0 .6rem">Assign an accountable department &amp; officer to end the hand-off loop and resume work.</p>
          <div class="row">
            <label>Responsible Dept<select name="assigned_department_id">${DEPTS.map(([id, n]) => `<option value="${id}" ${id === t.department_id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
            <label>Responsible Officer<input name="assigned_officer_name" required placeholder="e.g. Executive Engineer PWD"></label>
          </div>
          <label>Resolution Decision<input name="decision" required placeholder="Final ownership ruling"></label>
          <label>Override Reason<input name="override_reason" required placeholder="Document why transfer lock is lifted"></label>
          <button>Resolve dispute &amp; assign department</button>
        </form>` : `<div class="conn-banner"><strong>Transfers Locked:</strong> Senior Officer intervention is required to resolve this hand-off loop.</div>`) : ""}

        <h3 style="margin-top:1.25rem">Chronological Transfer History (${transfers.length})</h3>
        ${transfers.length ? `<ol class="route">${transfers.map(tr => `<li>
          <b>${esc(tr.from_department_id)} → ${esc(tr.to_department_id)}</b> ${tr.contributed_to_loop ? `<span class="ev-badge tk-badge-red">HANDOFF_LOOP</span>` : tr.meaningful_progress ? `<span class="ev-badge tk-badge-green">Progress</span>` : `<span class="ev-badge tk-badge-yellow">Unchanged</span>`}
          <span>${esc(date(tr.created_at))} · Transferred by ${esc(tr.transferred_by_name)}</span>
          <span>Owners: ${esc(tr.from_officer_name || "Unassigned")} → ${esc(tr.to_officer_name || "Unassigned")}</span>
          <span>Reason: ${esc(tr.reason)}${tr.progress_notes ? ` · Notes: ${esc(tr.progress_notes)}` : ""}</span>
          ${tr.senior_decision ? `<span class="LOW">Senior decision: ${esc(tr.senior_decision)}</span>` : ""}
        </li>`).join("")}</ol>` : `<p class="muted">No transfers recorded.</p>`}

        <h3 style="margin-top:1.25rem">Status, Verification &amp; Deadline Audit Trail (${statuses.length})</h3>
        ${statuses.length ? `<ol class="route">${statuses.map(sh => `<li><b>${esc(sh.event_type || "STATUS_CHANGED")}: ${esc(sh.from_status ? `${sh.from_status} → ` : "")}${esc(sh.to_status)}</b><span>${esc(date(sh.created_at))} · ${esc(sh.changed_by_name)}</span><span>${esc(sh.reason)}</span></li>`).join("")}</ol>` : `<p class="muted">No status changes yet.</p>`}
        ${escs.length ? `<h3>Escalations (${escs.length})</h3>${escs.map(e => `<div class="box"><b>${esc(e.reason_code)}</b> (${label(e.status)}) — ${esc(e.reason_detail)}<br><span class="muted">Responsible Senior Officer: ${esc(e.escalation_owner_name || "Senior Officer")} · Depts: ${esc((e.departments_involved || []).join(" ↔ "))}</span></div>`).join("")}` : ""}
      `;

      const startBtn = $("#tkStart", body);
      if (startBtn) startBtn.onclick = () => busy(startBtn, async () => {
        await api.updateTask(taskId, { status: "IN_PROGRESS", meaningful_progress: true, reason: "Task accepted by department officer." });
        toast(`${taskId} accepted (IN_PROGRESS).`);
        dialog.close();
        if (onDone) onDone();
      });

      const subVerifyBtn = $("#tkSubmitVerify", body);
      if (subVerifyBtn) subVerifyBtn.onclick = () => busy(subVerifyBtn, async () => {
        await api.updateTask(taskId, { status: "PENDING_VERIFICATION", completion_remarks: "Work completed; awaiting verification." });
        toast(`${taskId} marked waiting for verification.`);
        dialog.close();
        if (onDone) onDone();
      });

      const verifyOkBtn = $("#tkVerifyOk", body);
      if (verifyOkBtn) verifyOkBtn.onclick = () => busy(verifyOkBtn, async () => {
        const notes = ($("#tkVerifyNotes", body)?.value || "").trim() || "Field repair verified and confirmed.";
        const res = await api.verifyTask(taskId, { verified: true, verification_notes: notes });
        const msg = res.unlocked_tasks?.length
          ? `${taskId} verified! Automatically unlocked: ${res.unlocked_tasks.join(", ")}`
          : `${taskId} verified and completed.`;
        toast(msg);
        dialog.close();
        if (onDone) onDone();
      });

      const verifyRejBtn = $("#tkVerifyReject", body);
      if (verifyRejBtn) verifyRejBtn.onclick = () => busy(verifyRejBtn, async () => {
        const notes = ($("#tkVerifyNotes", body)?.value || "").trim();
        if (!notes) {
          toast("Please enter a rejection reason before rejecting verification.");
          return;
        }
        await api.verifyTask(taskId, { verified: false, verification_notes: notes });
        toast(`${taskId} verification rejected and returned to department.`);
        dialog.close();
        if (onDone) onDone();
      });

      const notesForm = $("#tkNotesForm", body);
      if (notesForm) onSubmit(notesForm, async fd => {
        await api.updateTask(taskId, { progress_notes: fd.progress_notes, meaningful_progress: Boolean(fd.progress_notes?.trim()) });
        toast(`Notes updated for ${taskId}.`);
        dialog.close();
        if (onDone) onDone();
      });

      const assignForm = $("#tkAssignForm", body);
      if (assignForm) onSubmit(assignForm, async fd => {
        await api.assignTask(taskId, fd);
        toast(`Owner updated for ${taskId}.`);
        dialog.close();
        if (onDone) onDone();
      });

      const trForm = $("#tkTransferForm", body);
      if (trForm) onSubmit(trForm, async fd => {
        const res = await api.transferTask(taskId, {
          to_department_id: fd.to_department_id,
          to_officer_name: fd.to_officer_name || null,
          reason: fd.reason,
          progress_notes: fd.progress_notes || "",
          meaningful_progress: Boolean(trForm.meaningful_progress.checked)
        });
        toast(res.loop_detected ? `HANDOFF_LOOP_DETECTED! ${taskId} escalated to Senior Officer.` : `${taskId} transferred.`);
        dialog.close();
        if (onDone) onDone();
      });

      const resForm = $("#tkResolveForm", body);
      if (resForm) onSubmit(resForm, async fd => {
        await api.resolveTaskLoop(taskId, fd);
        toast(`Dispute resolved for ${taskId}. Normal processing resumed.`);
        dialog.close();
        if (onDone) onDone();
      });
    }).catch(err => {
      body.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    });
  }

  window.renderGrievanceTasks = function renderGrievanceTasks(container, detailData, isStaffFlag, onReload) {
    if (!container) return;
    const tasks = detailData?.department_tasks || [];
    if (!tasks.length) {
      container.innerHTML = `<p class="muted">Single-department complaint — no multi-department sub-tasks created.</p>`;
      return;
    }
    const rem = detailData.mandatory_tasks_remaining || [];
    container.innerHTML = `
      ${renderLegend()}
      ${renderDependencySummary(tasks)}
      <p class="muted" style="font-size:.84rem;margin:.35rem 0">${rem.length
        ? `Parent grievance remains <b>OPEN / IN PROGRESS</b> until all required tasks are completed and verified (${rem.length} remaining).`
        : `<b class="LOW">All required departmental tasks completed and verified — grievance eligible for closure.</b>`}</p>
      <div class="tk-flow">
        ${tasks.map(t => {
          const vis = stateVisual(t.status, t.loop_flagged, t.verification_status);
          const ownerDisplay = isStaffFlag ? (t.assigned_officer_name || "Unassigned") : (t.assigned_officer || t.department_name);
          return `<article class="tk-node ${vis.node}">
            <div class="row" style="justify-content:space-between;align-items:baseline">
              <b>${esc(t.task_id)}: ${esc(t.title)}</b>
              <div class="row">${verifyBadge(t.verification_status)}<span class="ev-badge ${vis.badge}">${esc(vis.text)}</span></div>
            </div>
            <div class="muted" style="font-size:.82rem;margin:.25rem 0">
              Department: <b>${esc(t.department_name)}</b> · Officer: ${esc(ownerDisplay)} · Deadline: ${t.deadline ? esc(date(t.deadline)) : "Starts on verification"} (${esc(t.remaining_time_label || "—")})
            </div>
            ${t.dependencies?.length ? `<div style="font-size:.82rem">Dependency: ${t.dependencies.map(d => `${esc(d.task_id)} (${esc(d.department_name)}: ${esc(label(d.status))})`).join(", ")}</div>` : `<div style="font-size:.82rem">Dependency: Parallel / Independent</div>`}
            <div style="font-size:.82rem;margin-top:.2rem">Progress: ${esc(t.progress || t.progress_notes || label(t.status))}</div>
            ${t.blocked_by?.length ? `<div class="tk-block">Waiting for ${t.blocked_by.map(b => `${esc(b.task_id)} (${esc(b.department_name)})`).join(", ")}</div>` : ""}
            ${isStaffFlag ? `<div class="row" style="margin-top:.4rem;justify-content:flex-end"><button type="button" class="ghost" data-manage-task="${esc(t.task_id)}" style="padding:.25rem .7rem;min-height:0">Manage task</button></div>` : ""}
          </article>`;
        }).join("")}
      </div>`;
    if (isStaffFlag) {
      container.querySelectorAll("[data-manage-task]").forEach(btn => {
        btn.onclick = () => showTaskModal(btn.dataset.manageTask, onReload);
      });
    }
  };

  window.renderTasksPanel = async function renderTasksPanel(container) {
    if (!container) return;
    let scopeValue = "ALL";
    let statusFilter = "";
    let deptFilter = "";
    let gidFilter = "";

    const loadPanel = async () => {
      const p = new URLSearchParams({ scope: scopeValue });
      if (statusFilter) p.set("status", statusFilter);
      if (deptFilter) p.set("department_id", deptFilter);
      if (gidFilter) p.set("grievance_id", gidFilter);

      let data;
      try {
        data = await api.tasks(p.toString());
      } catch (e) {
        container.innerHTML = `<p class="error">${esc(e.message)}</p>`;
        return;
      }
      if (!container.isConnected) return;
      const s = data.summary || {};
      const items = data.tasks || [];
      let allEscalations = [];
      if (["SUPERVISOR", "SENIOR_OFFICER"].includes(currentRole())) {
        try {
          const er = await api.escalations();
          allEscalations = er.escalations || [];
        } catch (_) {}
      }

      const byGrievance = new Map();
      items.forEach(t => {
        if (!byGrievance.has(t.grievance_id)) byGrievance.set(t.grievance_id, []);
        byGrievance.get(t.grievance_id).push(t);
      });

      container.innerHTML = `
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.6rem;flex-wrap:wrap">
          <h3 style="margin:0">Department Coordination &amp; Task Dependencies</h3>
          <div class="row">
            <select id="tkScope" style="width:auto;margin:0;min-height:36px;padding:.3rem .6rem">
              <option value="ALL" ${scopeValue === "ALL" ? "selected" : ""}>All (Prod + Demo)</option>
              <option value="PRODUCTION" ${scopeValue === "PRODUCTION" ? "selected" : ""}>Production only</option>
              <option value="DEMO_A" ${scopeValue === "DEMO_A" ? "selected" : ""}>Demo A (Dependencies)</option>
              <option value="DEMO_B" ${scopeValue === "DEMO_B" ? "selected" : ""}>Demo B (Loop)</option>
            </select>
            <button type="button" class="ghost" id="tkLoad0006" style="padding:.35rem .85rem;min-height:36px">Load GRV-2026-0006</button>
            <button type="button" class="ghost" id="tkRunDemo" style="padding:.35rem .85rem;min-height:36px">Run Demo A &amp; B</button>
          </div>
        </div>
        ${renderLegend()}
        <div class="conn-grid">
          <div class="conn-stat"><b>${esc(s.total ?? 0)}</b><span>Total tasks</span></div>
          <div class="conn-stat"><b style="color:#2e7d32">${esc(s.ready ?? 0)}</b><span>Ready</span></div>
          <div class="conn-stat"><b style="color:#2e7d32">${esc(s.in_progress ?? 0)}</b><span>In progress</span></div>
          <div class="conn-stat"><b style="color:#d97706">${esc(s.blocked ?? 0)}</b><span>Blocked</span></div>
          <div class="conn-stat"><b style="color:#c62828">${esc(s.escalated_loops ?? 0)}</b><span>Hand-off loops</span></div>
          <div class="conn-stat"><b style="color:#6b7280">${esc(s.completed ?? 0)}</b><span>Completed</span></div>
          <div class="conn-stat"><b>${esc(s.grievances_waiting ?? 0)}</b><span>Cases waiting</span></div>
        </div>
        ${allEscalations.length ? `<div class="ev-card" style="border-color:var(--bad);margin:.6rem 0">
          <strong class="HIGH">Hand-off Loop Escalations (${allEscalations.length})</strong>
          ${allEscalations.map(e => `<div class="box" style="margin-top:.45rem">
            <div class="row" style="justify-content:space-between;align-items:center">
              <span><b>${esc(e.grievance_id)}</b> · <b>${esc(e.task_id)}</b> · <span class="ev-badge ${e.status === "OPEN" ? "tk-badge-red" : "tk-badge-grey"}">${esc(e.status)}</span></span>
              <button type="button" class="ghost" data-open-task="${esc(e.task_id)}" style="padding:.25rem .7rem;min-height:0">${e.status === "OPEN" ? "Resolve Dispute" : "View"}</button>
            </div>
            <div class="muted" style="font-size:.82rem;margin-top:.25rem">
              Departments: ${esc((e.departments_involved || []).join(" ↔ "))} · Responsible Senior Officer: <b>${esc(e.escalation_owner_name || "Senior Officer")}</b> · Escalated: ${esc(date(e.created_at))}
            </div>
            <div style="font-size:.84rem;margin-top:.2rem">${esc(e.reason_detail)}</div>
            ${(e.transfer_history || []).length ? `<div class="muted" style="font-size:.8rem;margin-top:.2rem">Transfers: ${e.transfer_history.map(tr => `${esc(tr.from_department_id)}→${esc(tr.to_department_id)} (${tr.meaningful_progress ? "progress" : "unchanged"})`).join(" ; ")}</div>` : ""}
          </div>`).join("")}
        </div>` : ""}
        <div class="row" style="margin:.5rem 0">
          <label>Grievance ID<input id="tkGid" value="${esc(gidFilter)}" placeholder="e.g. GRV-2026-0006"></label>
          <label>Department<select id="tkDept"><option value="">All</option>${DEPTS.map(([id, n]) => `<option value="${id}" ${deptFilter === id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
          <label>Status<select id="tkStatus"><option value="">All</option>${["PENDING", "READY", "IN_PROGRESS", "BLOCKED", "PENDING_VERIFICATION", "ON_HOLD", "COMPLETED", "REJECTED", "ESCALATED"].map(st => `<option value="${st}" ${statusFilter === st ? "selected" : ""}>${label(st)}</option>`).join("")}</select></label>
        </div>
        <div class="hs-cards">
          ${byGrievance.size ? [...byGrievance.entries()].map(([gid, gTasks]) => {
            const doneCount = gTasks.filter(x => x.status === "COMPLETED").length;
            const mandatoryOpen = gTasks.filter(x => x.is_mandatory && x.status !== "COMPLETED").length;
            return `<div class="ev-card">
              <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.35rem">
                <strong>${esc(gid)}</strong>
                <span class="muted" style="font-size:.82rem">${doneCount}/${gTasks.length} completed · ${mandatoryOpen ? `Grievance stays OPEN (${mandatoryOpen} mandatory remaining)` : `<span class="LOW">Eligible for closure</span>`}</span>
              </div>
              ${renderDependencySummary(gTasks)}
              <div class="tk-flow">
                ${gTasks.map(t => {
                  const vis = stateVisual(t.status, t.loop_flagged, t.verification_status);
                  return `<article class="tk-node ${vis.node}" data-task-id="${esc(t.task_id)}">
                  <div class="row" style="justify-content:space-between;align-items:baseline">
                    <b>${esc(t.task_id)}: ${esc(t.title)}</b>
                    <div class="row">${verifyBadge(t.verification_status)}<span class="ev-badge ${vis.badge}">${esc(vis.text)}</span></div>
                  </div>
                  <div class="muted" style="font-size:.82rem;margin:.25rem 0">${esc(t.department_name)} · Officer: ${esc(t.assigned_officer_name || t.escalation_owner_name || "Unassigned")} · Remaining: ${esc(t.remaining_time_label || "—")}</div>
                  ${t.blocked_by?.length ? `<div class="tk-block">Blocked by ${t.blocked_by.map(b => `${esc(b.task_id)} (${esc(b.department_name)})`).join(", ")}</div>` : ""}
                  ${t.loop_flagged ? `<div class="tk-loop">HANDOFF_LOOP_DETECTED (A→B→A) · Owner: ${esc(t.escalation_owner_name || "Senior Officer")}</div>` : ""}
                  <div class="row" style="margin-top:.35rem;justify-content:space-between;align-items:center">
                    <span class="muted" style="font-size:.78rem">${t.dependencies?.length ? `Depends on: ${t.dependencies.map(d => esc(d.task_id)).join(", ")}` : "Parallel / Ready"} · Deadline: ${esc(date(t.deadline))} · Transfers: ${esc(t.transfer_count)}</span>
                    <button type="button" class="ghost" data-open-task="${esc(t.task_id)}" style="padding:.25rem .7rem;min-height:0">Manage</button>
                  </div>
                </article>`;
                }).join("")}
              </div>
            </div>`;
          }).join("") : `<p class="muted">No linked department tasks yet. Click <b>Load GRV-2026-0006</b> or <b>Run Demo A &amp; B</b>.</p>`}
        </div>
      `;

      $("#tkScope", container).onchange = e => { scopeValue = e.target.value; loadPanel(); };
      $("#tkDept", container).onchange = e => { deptFilter = e.target.value; loadPanel(); };
      $("#tkStatus", container).onchange = e => { statusFilter = e.target.value; loadPanel(); };
      $("#tkGid", container).onchange = e => { gidFilter = e.target.value.trim(); loadPanel(); };
      $("#tkLoad0006", container).onclick = e => busy(e.target, async () => {
        await api.runTaskDemo0006();
        scopeValue = "PRODUCTION";
        gidFilter = "GRV-2026-0006";
        toast("Loaded GRV-2026-0006 with 3 linked departmental tasks.");
        loadPanel();
      });
      $("#tkRunDemo", container).onclick = e => busy(e.target, async () => {
        await api.runTaskDemo("BOTH");
        scopeValue = "ALL";
        toast("Demo A (dependencies) & Demo B (hand-off loop) created cleanly.");
        loadPanel();
      });
      container.querySelectorAll("[data-open-task]").forEach(btn => {
        btn.onclick = () => showTaskModal(btn.dataset.openTask, loadPanel);
      });
    };

    loadPanel();
  };
})();
