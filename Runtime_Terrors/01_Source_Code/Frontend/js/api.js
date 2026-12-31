const session = {
  get user() { try { return JSON.parse(sessionStorage.getItem("user")); } catch { return null; } },
  set user(u) { u ? sessionStorage.setItem("user", JSON.stringify(u)) : sessionStorage.removeItem("user"); }
};

async function request(path, { method = "GET", body, extraHeaders = {}, timeoutMs, retries } = {}) {
  const file = body instanceof FormData;
  const headers = file ? { ...extraHeaders } : { "Content-Type": "application/json", ...extraHeaders };
  const token = session.user?.access_token;
  if (token) headers.Authorization = `Bearer ${token}`;

  const effectiveTimeout = timeoutMs ?? (file ? 60000 : 25000);
  const maxRetries = retries ?? (method === "GET" ? 2 : 0);
  const isLocalApi = API_BASE.includes("127.0.0.1") || API_BASE.includes("localhost");

  let res;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), effectiveTimeout);
    try {
      res = await fetch(API_BASE + path, {
        method,
        headers,
        body: file ? body : body && JSON.stringify(body),
        signal: controller.signal
      });
      clearTimeout(timer);
      if (attempt < maxRetries && [502, 503, 504].includes(res.status)) {
        await new Promise(r => setTimeout(r, 600 * (attempt + 1)));
        continue;
      }
      break;
    } catch (err) {
      clearTimeout(timer);
      if (attempt < maxRetries) {
        await new Promise(r => setTimeout(r, 500 * (attempt + 1)));
        continue;
      }
      if (err?.name === "AbortError") {
        throw new Error(isLocalApi
          ? "Local backend took too long to respond. Please check the backend terminal and try again."
          : "Server took too long to respond (it may be waking up). Please retry in a few seconds.");
      }
      throw new Error(isLocalApi
        ? `Cannot reach the local backend (${API_BASE}). Make sure the backend server is running.`
        : "Cannot reach the server. It may be waking up or have hit an error. Wait a moment, then try again.");
    }
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (method === "DELETE" && (res.status === 405 || data.detail === "Not Found"))
      throw new Error("Delete is not on the server yet. Redeploy the backend with the new main.py.");
    if (res.status === 401 && session.user) { session.user = null; location.hash = ""; dispatchEvent(new Event("hashchange")); }
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : d?.[0]?.msg || `Request failed (${res.status}).`);
  }
  return data;
}

function route(name, id = "") {
  if (!API_BASE || !ROUTES[name]) throw new Error(`Add API_BASE and the "${name}" route in js/config.js.`);
  return ROUTES[name].replace("{id}", encodeURIComponent(id));
}
const post = async (name, body, id, extraHeaders = {}) => request(route(name, id), { method: "POST", body, extraHeaders });
const api = {
  stats: async () => request(route("stats")),
  similar: async () => request(route("similar")),
  remove: async g => request(route("remove", g), { method: "DELETE" }),
  voice: body => post("voice", body),
  login: body => post("login", body),
  signup: body => post("signup", body),
  changePassword: body => post("changePassword", body),
  forgotPassword: body => post("forgotPassword", body),
  resetPassword: body => post("resetPassword", body),
  verify: token => post("verify", { token }),
  categories: async () => request(route("categories")),
  draft: body => post("draft", body),
  submit: (body, idempotencyKey = "") => post("submit", body, "", idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
  saveDraft: body => post("drafts", body),
  listDrafts: async () => request(route("drafts")),
  deleteDraft: async id => request(route("draftDelete", id), { method: "DELETE" }),
  saveGuestDraft: body => post("guestDrafts", body),
  listGuestDrafts: async tok => request(route("guestDraftList", tok)),
  deleteGuestDraft: async (tok, id) => request(`${route("guestDrafts")}/${encodeURIComponent(tok)}/${encodeURIComponent(id)}`, { method: "DELETE" }),
  followup: (g, body) => post("followup", body, g),
  reply: (g, message_text) => post("reply", { message_text }, g),
  notifications: async () => request(route("notifications")),
  markNotifRead: async id => post("notifRead", {}, id),
  remind: (g, message = null) => post("remind", { message }, g),
  escalate: (g, reason, reason_code = "MANUAL") => post("escalate", { reason, reason_code }, g),
  checkFollowups: (simulate_hours_forward = 0) => post("checkFollowups", { simulate_hours_forward }),
  connectivityOverview: async () => request(route("connectivityOverview")),
  hotspots: async (query = "") => request(route("hotspots") + (query ? `?${query}` : "")),
  analyzeHotspots: (use_ai = true) => post("hotspotsAnalyze", { use_ai }),
  runHotspotDemo: (scope = "BOTH", use_ai = true) => post("hotspotsDemo", { scope, use_ai }),
  reviewHotspot: async (id, body) => request(route("hotspotReview", id), { method: "PATCH", body }),
  evidenceList: async id => request(route("evidenceList", id)),
  uploadCaseImage: async (id, formData, idemKey) => request(route("evidenceUpload", id), { method: "POST", body: formData, extraHeaders: { "Idempotency-Key": idemKey } }),
  scanAttachment: async id => request(route("attachmentScan", id), { method: "POST" }),
  linkEvidence: (id, body) => post("evidenceLink", body, id),
  reviewEvidence: async (id, body) => request(route("evidenceReview", id), { method: "PATCH", body }),
  pendingEvidence: async () => request(route("evidencePending")),
  fetchAttachmentBlobUrl: async id => {
    const token = session.user?.access_token;
    const headers = token ? { Authorization: `Bearer ${token}` } : {};
    const res = await fetch(API_BASE + route("attachmentContent", id), { headers });
    if (!res.ok) throw new Error(`Preview unavailable (${res.status})`);
    return URL.createObjectURL(await res.blob());
  },
  tasks: async (query = "") => request(route("tasks") + (query ? `?${query}` : "")),
  taskHistory: async id => request(route("taskHistory", id)),
  verifyTask: (id, body) => post("taskVerify", body, id),
  completeTask: (id, body) => post("taskComplete", body, id),
  confirmTaskReadiness: (id, body) => post("taskConfirmReadiness", body, id),
  reopenTask: (id, body) => post("taskReopen", body, id),
  assignTask: (id, body) => post("taskAssign", body, id),
  updateTask: async (id, body) => request(route("taskDetail", id), { method: "PATCH", body }),
  transferTask: (id, body) => post("taskTransfer", body, id),
  resolveTaskLoop: (id, body) => post("taskResolveLoop", body, id),
  runTaskDemo: (scope = "BOTH") => post("tasksDemo", { scope }),
  runTaskDemo0006: () => post("tasksDemo0006", {}),
  escalations: async () => request(route("escalations")),
  securityEvents: async () => request(route("securityEvents")),
  runSecurityDemo: () => post("securityDemo", {}),
  translateBatch: (target_lang, texts) => post("translate", { target_lang, texts }),
  listStaffInvitations: async () => request(route("staffInvitations")),
  inviteStaff: (body, idempotencyKey) => post("staffInvite", body, "", { "Idempotency-Key": idempotencyKey }),
  staffInviteInfo: async token => request(`${route("staffInviteInfo")}?token=${encodeURIComponent(token)}`),
  acceptStaffInvite: body => post("staffInviteAccept", body),
  revokeStaffInvite: (id, reason) => post("staffInviteRevoke", { reason }, id),
  resendStaffInvite: id => post("staffInviteResend", {}, id),
  disableStaff: (userId, body) => post("staffDisable", body, userId),
  mine: async () => request(route("mine")),
  queue: async (query = "") => request(route("queue") + (query ? (query.startsWith("?") ? query : `?${query}`) : "")),
  departments: async (includeInactive = true) => request(route("departments") + `?include_inactive=${includeInactive ? "true" : "false"}`),
  supervisorOverview: async () => request(route("supervisorOverview")),
  supervisorHistory: async (query = "") => request(route("supervisorHistory") + (query ? (query.startsWith("?") ? query : `?${query}`) : "")),
  supervisorDutyOfficers: async (departmentId = "", grievanceId = "") => {
    const qs = new URLSearchParams();
    if (departmentId) qs.set("department_id", departmentId);
    if (grievanceId) qs.set("grievance_id", grievanceId);
    const s = qs.toString();
    return request(route("supervisorDutyOfficers") + (s ? `?${s}` : ""));
  },
  assignTicketToDutyOfficer: (g, duty_officer_user_id, note = "", department_id = "", expected_rev = null) => {
    const body = { duty_officer_user_id: Number(duty_officer_user_id), note: note || "" };
    if (department_id) body.department_id = department_id;
    if (expected_rev !== null && expected_rev !== undefined) body.expected_rev = Number(expected_rev);
    return post("supervisorAssign", body, g);
  },
  reportIncorrectAssignment: (g, reason) => post("reportIncorrectAssignment", { reason }, g),
  globalSupervisorStatus: async () => request(route("globalSupervisorStatus")),
  adminCreateUser: body => post("adminCreateUser", body),
  replaceGlobalSupervisor: body => post("replaceGlobalSupervisor", body),
  migrateGlobalSupervisor: body => post("migrateGlobalSupervisor", body),
  setDepartmentStatus: async (deptId, is_active, reason = "") => request(route("setDepartmentStatus", deptId), { method: "PATCH", body: { is_active: Boolean(is_active), reason } }),
  detail: async g => request(route("detail", g)),
  update: async (g, body) => request(route("update", g), { method: "PATCH", body }),
  dispute: (g, reason) => post("dispute", { reason }, g),
  submitAnswers: (g, answers) => request(route("answers", g), { method: "PATCH", body: { answers } }),
  runEscalations: (simulate_hours_forward = 0) => post("escalationsRun", { simulate_hours_forward }),
  policyVersions: async () => request(route("policyVersions")),
  policyValidate: body => post("policyValidate", body),
  policyActivate: body => post("policyActivate", body),
  policyLivePatch: body => post("policyLivePatch", body),
  policyLivePatchPreview: body => post("policyLivePatchPreview", body),
  adminGrievanceSummary: async gid => request(route("adminGrievanceSummary", gid)),
  policyPreview: async v => request(route("policyPreview", v)),
  policyCompare: async (fromV, toV) => request(`${route("policyCompare")}?from_v=${encodeURIComponent(fromV)}&to_v=${encodeURIComponent(toV)}`),
  policyImpact: async v => request(route("policyImpact", v)),
  policyDemoReset: () => post("policyDemoReset", { confirm: "RESET_DEMO_POLICY" }),
  seniorOfficers: async () => request(route("seniorOfficers")),
  inviteSeniorOfficer: body => post("seniorOfficerInvite", body),
  revokeInvitation: (id, reason = "Revoked by Policy Admin") => post("inviteRevoke", { reason }, id),
  acceptInvitation: body => post("inviteAccept", body)
};
