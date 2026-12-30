/* Extension 06: Recurring Hotspots & Possible Root Cause Analysis UI
 * Zero external map libraries: renders an interactive SVG coordinate map of Nanded District
 * with clickable hotspot pins scaled by distinct incident count and colored by evidence strength.
 */
(() => {
  "use strict";

  const MAP_BOUNDS = { minLat: 18.45, maxLat: 19.95, minLon: 76.95, maxLon: 78.35 };
  const TALUKA_REF_POINTS = [
    ["Nanded", 19.1383, 77.3210],
    ["Bhokar", 19.2165, 77.6694],
    ["Kandhar", 18.8828, 77.2043],
    ["Degloor", 18.5494, 77.5753],
    ["Kinwat", 19.6227, 78.2036],
    ["Hadgaon", 19.4932, 77.6660],
    ["Mukhed", 18.7037, 77.3679],
    ["Mahur", 19.8323, 77.9173],
    ["Biloli", 18.7746, 77.7289]
  ];

  function project(lat, lon, w = 520, h = 250) {
    const x = ((lon - MAP_BOUNDS.minLon) / (MAP_BOUNDS.maxLon - MAP_BOUNDS.minLon)) * (w - 60) + 30;
    const y = h - (((lat - MAP_BOUNDS.minLat) / (MAP_BOUNDS.maxLat - MAP_BOUNDS.minLat)) * (h - 48) + 24);
    return [Math.max(18, Math.min(w - 18, x)), Math.max(18, Math.min(h - 18, y))];
  }

  function strengthColor(strength, pattern) {
    if (pattern === "SINGLE_INCIDENT") return "#1f4fd1";
    if (strength === "STRONG") return "#b42318";
    if (strength === "POSSIBLE") return "#995c00";
    return "#5b6578";
  }

  function buildSvgMap(hotspots) {
    const w = 520, h = 250;
    const grid = [];
    for (let x = 60; x < w; x += 80) grid.push(`<line x1="${x}" y1="0" x2="${x}" y2="${h}" stroke="#e3e9f3" stroke-width="1"/>`);
    for (let y = 50; y < h; y += 50) grid.push(`<line x1="0" y1="${y}" x2="${w}" y2="${y}" stroke="#e3e9f3" stroke-width="1"/>`);

    const refs = TALUKA_REF_POINTS.map(([name, lat, lon]) => {
      const [x, y] = project(lat, lon, w, h);
      return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.5" fill="#9aa5b5"/>
        <text x="${(x + 5).toFixed(1)}" y="${(y + 3).toFixed(1)}" font-size="9.5" fill="#6d7788">${esc(name)}</text>`;
    }).join("");

    const pins = hotspots
      .filter(p => p.center_lat != null && p.center_lon != null)
      .map(p => {
        const [x, y] = project(Number(p.center_lat), Number(p.center_lon), w, h);
        const r = Math.min(20, 7 + Number(p.distinct_incident_count || 1) * 3);
        const col = strengthColor(p.evidence_strength, p.pattern_type);
        return `<g class="hs-pin" data-hotspot-id="${esc(p.hotspot_id)}" style="cursor:pointer">
          <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(r + 6).toFixed(1)}" fill="${col}" opacity="0.16"/>
          <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r.toFixed(1)}" fill="${col}" stroke="#fff" stroke-width="2"/>
          <text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" font-size="10" font-weight="700" fill="#fff" text-anchor="middle">${esc(p.distinct_incident_count)}</text>
          <title>${esc(p.locality)} (${esc(p.distinct_incident_count)} distinct incident(s) / ${esc(p.report_count)} report(s))</title>
        </g>`;
      }).join("");

    return `<div class="hs-map-wrap">
      <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Interactive Nanded District hotspot map">
        <rect width="${w}" height="${h}" rx="12" fill="#f8faff" stroke="#dde2ea"/>
        ${grid.join("")}
        ${refs}
        ${pins || `<text x="${w / 2}" y="${h / 2}" text-anchor="middle" fill="#5b6578" font-size="12">No plotted hotspots in this view. Click "Run Demo A &amp; B" or "Analyze Production".</text>`}
      </svg>
      <div class="hs-legend">
        <span><i style="background:#b42318"></i>Strong evidence</span>
        <span><i style="background:#995c00"></i>Possible recurrence</span>
        <span><i style="background:#1f4fd1"></i>Single incident burst</span>
        <span class="muted">Pin number = distinct incidents (click pin to inspect)</span>
      </div>
    </div>`;
  }

  function showHotspotDetail(h, onUpdated) {
    const causes = (h.ai_possible_causes || []).map(c =>
      `<li><b>${esc(c.cause || "")}</b>${c.reasoning ? ` — ${esc(c.reasoning)}` : ""}</li>`
    ).join("");
    const incs = (h.incidents || []).map(i => `<li>
      <b>${esc(i.incident_id)}</b> · ${esc(String(i.start_date || "").slice(0, 10))}
      ${i.resolved_date ? ` · <span class="LOW">Resolved ${esc(String(i.resolved_date).slice(0, 10))}</span>` : ` · <span class="MEDIUM">${label(i.status)}</span>`}
      <span>${esc(i.report_count)} report(s): ${esc((i.report_ids || []).join(", "))}</span>
      <span>${esc(i.description || "")}</span>
      ${i.resolution_text ? `<span class="muted">Repair recorded: ${esc(i.resolution_text)}</span>` : ""}
    </li>`).join("");

    dialog.innerHTML = `<div class="row" style="justify-content:space-between">
        <h2>${esc(h.hotspot_id)}</h2>
        <button class="ghost" id="close">Close</button>
      </div>
      <div class="row" style="margin:.25rem 0 .75rem">
        <span class="ev-badge ${h.pattern_type === "SINGLE_INCIDENT" ? "badge-info" : (h.evidence_strength === "STRONG" ? "ev-SUSPICIOUS" : "ev-NEEDS_MORE_EVIDENCE")}">${esc(h.evidence_strength_label)}</span>
        <span class="tag">${esc(h.data_scope)}</span>
        <span class="tag">${label(h.inspection_status)}</span>
      </div>
      <dl>
        <dt>Location</dt><dd>${esc(h.locality)}, ${esc(h.taluka)}</dd>
        <dt>Category</dt><dd>${esc(h.category_id)} — ${esc(h.category_name)}</dd>
        <dt>Counts</dt><dd><b>${esc(h.distinct_incident_count)}</b> distinct incident(s) from <b>${esc(h.report_count)}</b> report(s) · ${esc(h.repair_cycles)} repair-then-recurrence cycle(s)</dd>
        <dt>Span</dt><dd>${esc(String(h.first_incident_date || "").slice(0, 10))} → ${esc(String(h.last_incident_date || "").slice(0, 10))} (${esc(h.span_days)} days)</dd>
        <dt>Grievance IDs</dt><dd>${esc((h.case_ids || []).join(", "))}</dd>
        <dt>AI Source</dt><dd>${esc(h.ai_source)}</dd>
      </dl>
      <h3>Analysis</h3>
      <div class="box">${esc(h.ai_explanation)}</div>
      <p class="ev-disclaimer">${esc(h.ai_disclaimer)}</p>
      <h3>Possible Causes (Not Confirmed)</h3>
      <ul class="hs-list">${causes || "<li>No root-cause hypothesis generated yet.</li>"}</ul>
      <h3>Traceable Incidents &amp; Repair History</h3>
      <ol class="route">${incs}</ol>
      ${h.uncertainty_notes?.length ? `<h3>Limitations &amp; Uncertainty</h3><ul class="hs-list">${h.uncertainty_notes.map(u => `<li>${esc(u)}</li>`).join("")}</ul>` : ""}
      ${h.grouping_reasons?.length ? `<h3>Why These Reports Were Grouped</h3><ul class="hs-list">${h.grouping_reasons.map(g => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
      <form id="hsReviewForm" class="ev-card">
        <strong>Preventive Inspection Review (Human Approval Required)</strong>
        <label>Decision<select name="inspection_status">${["PENDING_REVIEW", "APPROVED", "MODIFIED", "ASSIGNED", "COMPLETED", "REJECTED"].map(st => `<option value="${st}" ${st === h.inspection_status ? "selected" : ""}>${label(st)}</option>`).join("")}</select></label>
        <label>Recommendation<textarea name="recommendation_text" style="min-height:68px">${esc(h.recommendation_text)}</textarea></label>
        <label>Suggested inspection area<input value="${esc(h.suggested_inspection_area)}" readonly></label>
        <label>Assigned inspector<input name="assigned_inspector" value="${esc(h.assigned_inspector || "")}" placeholder="e.g. PWD Junior Engineer"></label>
        <label>Inspection findings / Officer notes<textarea name="inspection_findings" style="min-height:64px" placeholder="Record field findings after inspection">${esc(h.inspection_findings || "")}</textarea></label>
        <button>Save review decision</button>
      </form>`;
    $("#close").onclick = () => dialog.close();
    if (!dialog.open) dialog.showModal();
    onSubmit($("#hsReviewForm"), async fd => {
      await api.reviewHotspot(h.hotspot_id, fd);
      dialog.close();
      toast("Hotspot review saved.");
      if (onUpdated) onUpdated();
    });
  }

  window.renderHotspotsPanel = async function renderHotspotsPanel(container) {
    if (!container) return;
    let activeScope = "BOTH_DEMO_PROMPT";
    let scopeValue = "ALL";
    let filterStrength = "";
    let filterStatus = "";
    let filterText = "";

    const loadPanel = async () => {
      const params = new URLSearchParams({ scope: scopeValue });
      if (filterStrength) params.set("evidence_strength", filterStrength);
      if (filterStatus) params.set("inspection_status", filterStatus);
      if (filterText) params.set("locality", filterText);

      let data;
      try {
        data = await api.hotspots(params.toString());
      } catch (e) {
        container.innerHTML = `<p class="error">${esc(e.message)}</p>`;
        return;
      }
      if (!container.isConnected) return;
      const s = data.summary || {};
      const items = data.hotspots || [];

      container.innerHTML = `
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:.6rem">
          <h3 style="margin:0">Recurring Hotspots &amp; Root Cause Analysis</h3>
          <div class="row">
            <select id="hsScope" style="width:auto;margin:0;min-height:36px;padding:.3rem .6rem">
              <option value="ALL" ${scopeValue === "ALL" ? "selected" : ""}>All (Prod + Demo)</option>
              <option value="PRODUCTION" ${scopeValue === "PRODUCTION" ? "selected" : ""}>Production only</option>
              <option value="DEMO_A" ${scopeValue === "DEMO_A" ? "selected" : ""}>Demo A (1 Incident)</option>
              <option value="DEMO_B" ${scopeValue === "DEMO_B" ? "selected" : ""}>Demo B (Recurring)</option>
            </select>
            <button type="button" class="ghost" id="hsAnalyzeProd" style="padding:.35rem .85rem;min-height:36px">Analyze Production</button>
            <button type="button" class="ghost" id="hsRunDemo" style="padding:.35rem .85rem;min-height:36px">Run Demo A &amp; B</button>
          </div>
        </div>
        <div class="conn-grid">
          <div class="conn-stat"><b class="HIGH">${esc(s.potential_hotspots ?? 0)}</b><span>Potential hotspots</span></div>
          <div class="conn-stat"><b class="badge-info" style="background:none;color:var(--brand)">${esc(s.single_incident_bursts ?? 0)}</b><span>Single-incident bursts</span></div>
          <div class="conn-stat"><b class="CRITICAL">${esc(s.strong_evidence ?? 0)}</b><span>Strong evidence</span></div>
          <div class="conn-stat"><b>${esc(s.with_repair_failures ?? 0)}</b><span>Repeated repair failures</span></div>
          <div class="conn-stat"><b>${esc(s.pending_inspections ?? 0)}</b><span>Pending inspections</span></div>
        </div>
        <div class="row" style="margin:.5rem 0">
          <label>Locality search<input id="hsSearch" type="search" value="${esc(filterText)}" placeholder="e.g. Sample Nagar"></label>
          <label>Evidence strength<select id="hsStrength"><option value="">All</option><option value="STRONG" ${filterStrength === "STRONG" ? "selected" : ""}>Strong evidence</option><option value="POSSIBLE" ${filterStrength === "POSSIBLE" ? "selected" : ""}>Possible recurrence</option><option value="INSUFFICIENT" ${filterStrength === "INSUFFICIENT" ? "selected" : ""}>Insufficient / Single</option></select></label>
          <label>Inspection status<select id="hsStatus"><option value="">All</option>${["PENDING_REVIEW", "APPROVED", "MODIFIED", "ASSIGNED", "COMPLETED", "REJECTED"].map(st => `<option value="${st}" ${filterStatus === st ? "selected" : ""}>${label(st)}</option>`).join("")}</select></label>
        </div>
        ${buildSvgMap(items)}
        <div class="hs-cards">
          ${items.length ? items.map(h => `
            <article class="ev-card hs-card" data-hotspot-id="${esc(h.hotspot_id)}">
              <div class="row" style="justify-content:space-between;align-items:baseline">
                <strong>${esc(h.locality)}, ${esc(h.taluka)} — ${esc(h.category_name)}</strong>
                <span class="ev-badge ${h.pattern_type === "SINGLE_INCIDENT" ? "badge-info" : (h.evidence_strength === "STRONG" ? "ev-SUSPICIOUS" : "ev-NEEDS_MORE_EVIDENCE")}">${esc(h.evidence_strength_label)}</span>
              </div>
              <div class="muted" style="font-size:.86rem;margin:.3rem 0">
                <b>${esc(h.distinct_incident_count)}</b> distinct incident(s) · <b>${esc(h.report_count)}</b> report(s) · ${esc(h.repair_cycles)} repair cycle(s) · Scope: ${esc(h.data_scope)} · Status: ${label(h.inspection_status)}
              </div>
              <p style="margin:.4rem 0;font-size:.9rem">${esc(h.ai_explanation)}</p>
              <div class="row" style="justify-content:space-between;align-items:center">
                <span class="muted" style="font-size:.8rem">Cases: ${esc((h.case_ids || []).join(", "))}</span>
                <button type="button" class="ghost" data-inspect-hs="${esc(h.hotspot_id)}" style="padding:.3rem .8rem;min-height:0">Inspect &amp; Review</button>
              </div>
            </article>`).join("") : `<p class="muted">No hotspot records match this view. Use <b>Run Demo A &amp; B</b> to load the isolated synthetic demonstration cases.</p>`}
        </div>
      `;

      $("#hsScope", container).onchange = e => { scopeValue = e.target.value; loadPanel(); };
      $("#hsStrength", container).onchange = e => { filterStrength = e.target.value; loadPanel(); };
      $("#hsStatus", container).onchange = e => { filterStatus = e.target.value; loadPanel(); };
      $("#hsSearch", container).onchange = e => { filterText = e.target.value.trim(); loadPanel(); };

      $("#hsAnalyzeProd", container).onclick = e => busy(e.target, async () => {
        const res = await api.analyzeHotspots(true);
        scopeValue = "PRODUCTION";
        toast(`Analyzed production grievances: ${res.analyzed_count} cluster(s).`);
        loadPanel();
      });

      $("#hsRunDemo", container).onclick = e => busy(e.target, async () => {
        await api.runHotspotDemo("BOTH", true);
        scopeValue = "ALL";
        toast("Demo A (1 incident) & Demo B (recurring hotspot) generated cleanly.");
        loadPanel();
      });

      container.querySelectorAll("[data-inspect-hs], .hs-pin").forEach(el => {
        el.onclick = () => {
          const id = el.dataset.inspectHs || el.dataset.hotspotId;
          const match = items.find(x => x.hotspot_id === id);
          if (match) showHotspotDetail(match, loadPanel);
        };
      });
    };

    loadPanel();
  };
})();
