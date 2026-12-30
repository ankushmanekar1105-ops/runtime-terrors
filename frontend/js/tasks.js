/* Extension 03: Department Dependencies, Task Ownership & Hand-off Loop Escalation UI */
(() => {
  "use strict";

  const DEPTS = [
    ["D001", "Road Maintenance / PWD"],
    ["D002", "Water Supply Department"],
    ["D003", "Sanitation Department"],
    ["D005", "Electricity Department"]
  ];

  function statusBadgeClass(st) {
    if (st === "COMPLETED") return "badge-ok";
    if (st === "ESCALATED" || st === "REJECTED") return "ev-SUSPICIOUS";
    if (st === "BLOCKED" || st === "ON_HOLD") return "ev-NEEDS_MORE_EVIDENCE";
    if (st === "READY" || st === "IN_PROGRESS") return "badge-info";
    return "";
  }

  function currentRole() {
    try {
      const r = (typeof session !== "undefined" && session.user && session.user.role)
        ? session.user.role
        : ((typeof user !== "undefined" && user && user.role) ? user.role : "");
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
      const transfers = data.transfer_history || [];
      const statuses = data.status_history || [];
      const escs = data.escalations || [];
      const blockers = t.blocked_by || [];

      body.innerHTML = `
        <div class="row" style="margin:.4rem 0 .75rem">
          <span class="ev-badge ${statusBadgeClass(t.status)}">${label(t.status)}</span>
          <span class="tag">${esc(t.grievance_id)}</span>
          <span class="tag">${esc(t.data_scope)}</span>
          ${t.loop_flagged ? `<span class="ev-badge ev-SUSPICIOUS">HAND-OFF LOOP DETECTED</span>` : ""}
        </div>
        <h3 style="margin-top:.2rem">${esc(t.title)}</h3>
        <p class="muted">${esc(t.description)}</p>
        <dl>
          <dt>Owner</dt><dd>${esc(t.department_name)} (${esc(t.department_id)}) — ${esc(t.assigned_officer_name || "Unassigned")}</dd>
          ${t.escalation_owner_name ? `<dt>Escalation Owner</dt><dd class="HIGH"><b>${esc(t.escalation_owner_name)}</b> (transfers locked until resolved)</dd>` : ""}
          <dt>Priority</dt><dd class="${esc(t.priority)}">${label(t.priority)} · ${t.is_mandatory ? "Mandatory for closure" : "Optional"}</dd>
          <dt>Deadline</dt><dd>${esc(date(t.deadline))}${t.overdue ? ' <span class="HIGH">(Overdue)</span>' : ""}</dd>
          <dt>Prerequisites</dt><dd>${t.dependencies?.length ? t.dependencies.map(d => `${esc(d.task_id)} (${esc(d.department_name)}: ${label(d.status)})`).join(", ") : "None — can run immediately"}</dd>
        </dl>
        ${blockers.length ? `<div class="conn-banner"><strong>BLOCKED:</strong> Waiting for ${blockers.map(b => `${esc(b.task_id)} — ${esc(b.title)} (${esc(b.department_name)}, currently ${label(b.status)})`).join("; ")}.</div>` : ""}

        <div class="row" style="margin:.75rem 0">
          ${t.status !== "COMPLETED" && t.status !== "IN_PROGRESS" && !blockers.length && !t.transfer_blocked ? `<button type="button" id="tkStart">Start task</button>` : ""}
          ${t.status !== "COMPLETED" && !blockers.length && !t.transfer_blocked ? `<button type="button" id="tkComplete">Mark COMPLETED</button>` : ""}
        </div>

        ${!t.transfer_blocked && t.status !== "COMPLETED" ? `<form id="tkAssignForm" class="ev-card">
          <strong>Assign / Reassign Responsible Owner</strong>
          <div class="row">
            <label>Department<select name="department_id">${DEPTS.map(([id, n]) => `<option value="${id}" ${id === t.department_id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
            <label>Officer Name<input name="assigned_officer_name" required value="${esc(t.assigned_officer_name || "")}" placeholder="Responsible Officer name"></label>
          </div>
          <label>Reason<input name="reason" value="Ownership assignment" placeholder="Why owner is assigned/updated"></label>
          <button type="submit" class="ghost">Save owner assignment</button>
        </form>` : ""}

        ${!t.transfer_blocked && t.status !== "COMPLETED" ? `<form id="tkTransferForm" class="ev-card">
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
          <p class="muted" style="margin:.25rem 0 .6rem">Assign an accountable department &amp; officer to stop the loop and resume work.</p>
          <div class="row">
            <label>Responsible Dept<select name="assigned_department_id">${DEPTS.map(([id, n]) => `<option value="${id}" ${id === t.department_id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
            <label>Responsible Officer<input name="assigned_officer_name" required placeholder="e.g. Executive Engineer PWD"></label>
          </div>
          <label>Resolution Decision<input name="decision" required placeholder="Final ownership ruling"></label>
          <label>Override Reason<input name="override_reason" required placeholder="Document why transfer lock is lifted"></label>
          <button>Resolve loop &amp; resume</button>
        </form>` : `<div class="conn-banner"><strong>Transfers Locked:</strong> Senior Officer intervention is required to override this hand-off loop and assign final ownership.</div>`) : ""}

        <h3 style="margin-top:1.25rem">Immutable Transfer History (${transfers.length})</h3>
        ${transfers.length ? `<ol class="route">${transfers.map(tr => `<li>
          <b>${esc(tr.from_department_id)} → ${esc(tr.to_department_id)}</b> ${tr.contributed_to_loop ? `<span class="ev-badge ev-SUSPICIOUS">Loop</span>` : tr.meaningful_progress ? `<span class="ev-badge badge-ok">Progress</span>` : `<span class="ev-badge ev-NEEDS_MORE_EVIDENCE">Unchanged</span>`}
          <span>${esc(date(tr.created_at))} · By ${esc(tr.transferred_by_name)}</span>
          <span>Reason: ${esc(tr.reason)}${tr.progress_notes ? ` · Notes: ${esc(tr.progress_notes)}` : ""}</span>
          ${tr.senior_decision ? `<span class="LOW">Senior decision: ${esc(tr.senior_decision)}</span>` : ""}
        </li>`).join("")}</ol>` : `<p class="muted">No transfers recorded.</p>`}

        <h3 style="margin-top:1.25rem">Status History (${statuses.length})</h3>
        ${statuses.length ? `<ol class="route">${statuses.map(sh => `<li><b>${esc(sh.from_status ? `${sh.from_status} → ` : "")}${esc(sh.to_status)}</b><span>${esc(date(sh.created_at))} · ${esc(sh.changed_by_name)}</span><span>${esc(sh.reason)}</span></li>`).join("")}</ol>` : `<p class="muted">No status changes yet.</p>`}
        ${escs.length ? `<h3>Escalations (${escs.length})</h3>${escs.map(e => `<div class="box"><b>${esc(e.reason_code)}</b> (${label(e.status)}) — ${esc(e.reason_detail)}<br><span class="muted">Owner: ${esc(e.escalation_owner_name || "Senior Officer")} · Depts: ${esc((e.departments_involved || []).join(" ↔ "))}</span></div>`).join("")}` : ""}
      `;

      const startBtn = $("#tkStart", body);
      if (startBtn) startBtn.onclick = () => busy(startBtn, async () => {
        await api.updateTask(taskId, { status: "IN_PROGRESS", meaningful_progress: true, reason: "Started work." });
        toast(`${taskId} marked IN_PROGRESS.`);
        dialog.close();
        if (onDone) onDone();
      });

      const doneBtn = $("#tkComplete", body);
      if (doneBtn) doneBtn.onclick = () => busy(doneBtn, async () => {
        const res = await api.updateTask(taskId, { status: "COMPLETED", completion_remarks: "Work verified and completed." });
        const msg = res.unlocked_tasks?.length
          ? `${taskId} completed! Unlocked: ${res.unlocked_tasks.join(", ")}`
          : `${taskId} completed.`;
        toast(msg);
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
        toast(res.loop_detected ? `Hand-off loop detected! ${taskId} ESCALATED to Senior Officer.` : `${taskId} transferred.`);
        dialog.close();
        if (onDone) onDone();
      });

      const resForm = $("#tkResolveForm", body);
      if (resForm) onSubmit(resForm, async fd => {
        await api.resolveTaskLoop(taskId, fd);
        toast(`Loop resolved for ${taskId}. Normal processing resumed.`);
        dialog.close();
        if (onDone) onDone();
      });
    }).catch(err => {
      body.innerHTML = `<p class="error">${esc(err.message)}</p>`;
    });
  }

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
      let openEscalations = [];
      if (["SUPERVISOR", "SENIOR_OFFICER"].includes(currentRole())) {
        try {
          const er = await api.escalations();
          openEscalations = (er.escalations || []).filter(e => e.status === "OPEN");
        } catch (_) {}
      }

      const byGrievance = new Map();
      items.forEach(t => {
        if (!byGrievance.has(t.grievance_id)) byGrievance.set(t.grievance_id, []);
        byGrievance.get(t.grievance_id).push(t);
      });

      container.innerHTML = `
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.6rem">
          <h3 style="margin:0">Department Coordination &amp; Task Dependencies</h3>
          <div class="row">
            <select id="tkScope" style="width:auto;margin:0;min-height:36px;padding:.3rem .6rem">
              <option value="ALL" ${scopeValue === "ALL" ? "selected" : ""}>All (Prod + Demo)</option>
              <option value="PRODUCTION" ${scopeValue === "PRODUCTION" ? "selected" : ""}>Production only</option>
              <option value="DEMO_A" ${scopeValue === "DEMO_A" ? "selected" : ""}>Demo A (Dependencies)</option>
              <option value="DEMO_B" ${scopeValue === "DEMO_B" ? "selected" : ""}>Demo B (Loop)</option>
            </select>
            <button type="button" class="ghost" id="tkRunDemo" style="padding:.35rem .85rem;min-height:36px">Run Demo A &amp; B</button>
          </div>
        </div>
        <div class="conn-grid">
          <div class="conn-stat"><b>${esc(s.total ?? 0)}</b><span>Total tasks</span></div>
          <div class="conn-stat"><b style="color:var(--brand)">${esc(s.ready ?? 0)}</b><span>Ready</span></div>
          <div class="conn-stat"><b>${esc(s.in_progress ?? 0)}</b><span>In progress</span></div>
          <div class="conn-stat"><b class="MEDIUM">${esc(s.blocked ?? 0)}</b><span>Blocked</span></div>
          <div class="conn-stat"><b class="${s.escalated_loops ? "CRITICAL" : ""}">${esc(s.escalated_loops ?? 0)}</b><span>Escalated loops</span></div>
          <div class="conn-stat"><b class="LOW">${esc(s.completed ?? 0)}</b><span>Completed</span></div>
          <div class="conn-stat"><b>${esc(s.grievances_waiting ?? 0)}</b><span>Cases waiting</span></div>
        </div>
        ${openEscalations.length ? `<div class="ev-card" style="border-color:var(--bad);margin:.6rem 0">
          <strong class="HIGH">Open Hand-off Loop Escalations (${openEscalations.length})</strong>
          ${openEscalations.map(e => `<div class="row" style="justify-content:space-between;align-items:center;margin-top:.35rem">
            <span style="font-size:.86rem"><b>${esc(e.task_id)}</b> (${esc((e.departments_involved || []).join(" ↔ "))}) — Owner: ${esc(e.escalation_owner_name || "Senior Officer")}</span>
            <button type="button" class="ghost" data-open-task="${esc(e.task_id)}" style="padding:.2rem .65rem;min-height:0">Review</button>
          </div>`).join("")}
        </div>` : ""}
        <div class="row" style="margin:.5rem 0">
          <label>Grievance ID<input id="tkGid" value="${esc(gidFilter)}" placeholder="e.g. GRV-DEMO-EXT03-001"></label>
          <label>Department<select id="tkDept"><option value="">All</option>${DEPTS.map(([id, n]) => `<option value="${id}" ${deptFilter === id ? "selected" : ""}>${id} — ${n}</option>`).join("")}</select></label>
          <label>Status<select id="tkStatus"><option value="">All</option>${["PENDING", "READY", "IN_PROGRESS", "BLOCKED", "ON_HOLD", "COMPLETED", "REJECTED", "ESCALATED"].map(st => `<option value="${st}" ${statusFilter === st ? "selected" : ""}>${label(st)}</option>`).join("")}</select></label>
        </div>
        <div class="hs-cards">
          ${byGrievance.size ? [...byGrievance.entries()].map(([gid, gTasks]) => {
            const doneCount = gTasks.filter(x => x.status === "COMPLETED").length;
            const mandatoryOpen = gTasks.filter(x => x.is_mandatory && x.status !== "COMPLETED").length;
            return `<div class="ev-card">
              <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:.5rem">
                <strong>${esc(gid)}</strong>
                <span class="muted" style="font-size:.82rem">${doneCount}/${gTasks.length} completed · ${mandatoryOpen ? `Grievance stays OPEN (${mandatoryOpen} mandatory remaining)` : `<span class="LOW">Eligible for closure</span>`}</span>
              </div>
              <div class="tk-flow">
                ${gTasks.map(t => `<article class="tk-node ${esc(t.status)}" data-task-id="${esc(t.task_id)}">
                  <div class="row" style="justify-content:space-between;align-items:baseline">
                    <b>${esc(t.task_id)}: ${esc(t.title)}</b>
                    <span class="ev-badge ${statusBadgeClass(t.status)}">${label(t.status)}</span>
                  </div>
                  <div class="muted" style="font-size:.82rem;margin:.25rem 0">${esc(t.department_name)} · Owner: ${esc(t.assigned_officer_name || t.escalation_owner_name || "Unassigned")}</div>
                  ${t.blocked_by?.length ? `<div class="tk-block">Blocked by ${t.blocked_by.map(b => `${esc(b.task_id)} (${esc(b.department_name)})`).join(", ")}</div>` : ""}
                  ${t.loop_flagged ? `<div class="tk-loop">A→B→A loop detected · Owner: ${esc(t.escalation_owner_name || "Senior Officer")}</div>` : ""}
                  <div class="row" style="margin-top:.35rem;justify-content:space-between;align-items:center">
                    <span class="muted" style="font-size:.78rem">${t.dependencies?.length ? `Depends on: ${t.dependencies.map(d => esc(d.task_id)).join(", ")}` : "Parallel / Ready"} · Transfers: ${esc(t.transfer_count)}</span>
                    <button type="button" class="ghost" data-open-task="${esc(t.task_id)}" style="padding:.25rem .7rem;min-height:0">Manage</button>
                  </div>
                </article>`).join("")}
              </div>
            </div>`;
          }).join("") : `<p class="muted">No linked department tasks yet. Click <b>Run Demo A &amp; B</b> to inspect dependency scheduling and hand-off loop escalation.</p>`}
        </div>
      `;

      $("#tkScope", container).onchange = e => { scopeValue = e.target.value; loadPanel(); };
      $("#tkDept", container).onchange = e => { deptFilter = e.target.value; loadPanel(); };
      $("#tkStatus", container).onchange = e => { statusFilter = e.target.value; loadPanel(); };
      $("#tkGid", container).onchange = e => { gidFilter = e.target.value.trim(); loadPanel(); };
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
