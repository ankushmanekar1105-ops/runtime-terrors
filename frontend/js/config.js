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
  seniorOfficers: "/api/admin/senior-officers",
  seniorOfficerInvite: "/api/admin/senior-officers/invite",
  inviteRevoke: "/api/staff/invitations/{id}/revoke",
  inviteAccept: "/api/auth/invitations/accept",
  chat: "/api/chat",
  evidenceList: "/api/grievances/{id}/evidence",
  evidenceBefore: "/api/grievances/{id}/evidence/before",
  evidenceAfter: "/api/officer/tickets/{id}/evidence/after",
  evidenceReview: "/api/officer/evidence/{id}/review",
  drafts: "/api/grievances/drafts",
  draftDelete: "/api/grievances/drafts/{id}",
  guestDrafts: "/api/grievances/drafts/guest",
  guestDraftList: "/api/grievances/drafts/guest/{id}",
  guestDraftDelete: "/api/grievances/drafts/guest/{id}",
  followup: "/api/officer/tickets/{id}/followup",
  reply: "/api/grievances/{id}/reply",
  notifications: "/api/notifications/my",
  notifRead: "/api/notifications/{id}/read",
  remind: "/api/officer/tickets/{id}/remind",
  escalate: "/api/officer/tickets/{id}/escalate",
  checkFollowups: "/api/system/check-followups",
  connectivityOverview: "/api/officer/connectivity-overview",
  hotspots: "/api/officer/hotspots",
  hotspotsAnalyze: "/api/officer/hotspots/analyze",
  hotspotsDemo: "/api/officer/hotspots/demo",
  hotspotReview: "/api/officer/hotspots/{id}/review",
  securityEvents: "/api/admin/security-events",
  securityDemo: "/api/admin/security-events/demo"
};
