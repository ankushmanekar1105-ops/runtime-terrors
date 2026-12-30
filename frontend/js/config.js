// Backend address: auto-detect local development vs deployed API
const API_BASE = (
  location.protocol === "file:" ||
  ["localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"].includes(location.hostname)
)
  ? "http://127.0.0.1:8000"
  : "https://hackfusion04.onrender.com";

const ROUTES = {
  stats: "/api/stats",
  stats: "/api/stats", // public totals
  similar: "/api/grievances/similar",
  remove: "/api/grievances/{id}",
  voice: "/api/voice/letter",
  login: "/api/auth/login",
  signup: "/api/auth/signup",
  categories: "/api/categories",
  draft: "/api/grievances/draft",
  submit: "/api/grievances/submit",
  mine: "/api/grievances/my",
  queue: "/api/officer/tickets",
  detail: "/api/grievances/{id}",
  update: "/api/officer/tickets/{id}",
  dispute: "/api/grievances/{id}/dispute",
  policyVersions: "/api/admin/policy-versions",
  policyValidate: "/api/admin/policy-versions/validate",
  policyActivate: "/api/admin/policy-versions/activate",
  policyPreview: "/api/admin/policy-versions/{id}",
  policyCompare: "/api/admin/policy-versions/compare",
  policyImpact: "/api/admin/policy-versions/{id}/impact",
  policyDemoReset: "/api/admin/policy-versions/demo-reset",
  chat: "/api/chat"
};
