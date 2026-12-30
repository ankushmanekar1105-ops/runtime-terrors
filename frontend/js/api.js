const session = {
  get user() { try { return JSON.parse(sessionStorage.getItem("user")); } catch { return null; } },
  set user(u) { u ? sessionStorage.setItem("user", JSON.stringify(u)) : sessionStorage.removeItem("user"); }
};

async function request(path, { method = "GET", body } = {}) {
  const file = body instanceof FormData;
  const headers = file ? {} : { "Content-Type": "application/json" };
  const token = session.user?.access_token;
  if (token) headers.Authorization = `Bearer ${token}`;
  let res;
  try {
    res = await fetch(API_BASE + path, { method, headers, body: file ? body : body && JSON.stringify(body) });
  } catch {
    throw new Error("Cannot reach the server. It may be waking up or have hit an error. Wait a minute, then try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (method === "DELETE" && (res.status === 405 || data.detail === "Not Found"))
      throw new Error("Delete is not on the server yet. Redeploy the backend with the new main.py.");
    if (res.status === 401 && token) { session.user = null; location.hash = ""; dispatchEvent(new Event("hashchange")); }
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : d?.[0]?.msg || `Request failed (${res.status}).`);
  }
  return data;
}

function route(name, id = "") {
  if (!API_BASE || !ROUTES[name]) throw new Error(`Add API_BASE and the "${name}" route in js/config.js.`);
  return ROUTES[name].replace("{id}", encodeURIComponent(id));
}
const post = async (name, body, id) => request(route(name, id), { method: "POST", body });
const api = {
  stats: async () => request(route("stats")),
  stats: async () => request(route("stats")),
  similar: async () => request(route("similar")),
  remove: async g => request(route("remove", g), { method: "DELETE" }),
  voice: body => post("voice", body),
  login: body => post("login", body),
  signup: body => post("signup", body),
  categories: async () => request(route("categories")),
  draft: body => post("draft", body),
  submit: body => post("submit", body),
  mine: async () => request(route("mine")),
  queue: async () => request(route("queue")),
  detail: async g => request(route("detail", g)),
  update: async (g, body) => request(route("update", g), { method: "PATCH", body }),
  dispute: (g, reason) => post("dispute", { reason }, g),
  evidenceList: async g => request(route("evidenceList", g)),
  evidenceBefore: (g, formData) => post("evidenceBefore", formData, g),
  evidenceAfter: (g, formData) => post("evidenceAfter", formData, g),
  evidenceReview: async (evId, body) => request(route("evidenceReview", evId), { method: "PATCH", body }),
  evidenceImageBlob: async urlPath => {
    const headers = {};
    const token = session.user?.access_token;
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(API_BASE + urlPath, { headers });
    if (!res.ok) throw new Error(`Photo load failed (${res.status})`);
    return res.blob();
  }
};
