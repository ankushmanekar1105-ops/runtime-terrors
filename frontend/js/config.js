// Backend address. For local testing use "http://127.0.0.1:8000"
const API_BASE = "https://hackfusion04.onrender.com";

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
  dispute: "/api/grievances/{id}/dispute"
};
