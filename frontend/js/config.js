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
  chat: "/api/chat",
  evidenceList: "/api/grievances/{id}/evidence",
  evidenceBefore: "/api/grievances/{id}/evidence/before",
  evidenceAfter: "/api/officer/tickets/{id}/evidence/after",
  evidenceReview: "/api/officer/evidence/{id}/review"
};
