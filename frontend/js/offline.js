/* Extension 05: Offline Queue (IndexedDB), Draft Persistence & Connectivity Sync */
(() => {
  "use strict";

  const DB_NAME = "sukrut_offline_db";
  const DB_VERSION = 1;
  const STORE_PENDING = "pending_submissions";
  const LS_DRAFTS = "sukrut_saved_drafts_v1";
  const LS_GUEST_TOKEN = "sukrut_guest_client_token_v1";
  const LS_LAST_SYNC = "sukrut_last_synced_at_v1";

  function generateKey(prefix = "idem") {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return `${prefix}-${crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }

  function getGuestToken() {
    let tok = localStorage.getItem(LS_GUEST_TOKEN);
    if (!tok || tok.length < 12) {
      tok = generateKey("guest");
      localStorage.setItem(LS_GUEST_TOKEN, tok);
    }
    return tok;
  }

  function getLastSyncedAt() {
    return localStorage.getItem(LS_LAST_SYNC) || null;
  }

  function setLastSyncedAt(iso = new Date().toISOString()) {
    localStorage.setItem(LS_LAST_SYNC, iso);
    return iso;
  }

  // --- IndexedDB for Pending Offline Submissions ---
  function openDb() {
    return new Promise((resolve, reject) => {
      if (typeof indexedDB === "undefined") {
        return reject(new Error("IndexedDB unavailable"));
      }
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_PENDING)) {
          db.createObjectStore(STORE_PENDING, { keyPath: "idempotency_key" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error("Failed to open IndexedDB"));
    });
  }

  async function addPendingSubmission(item) {
    const record = {
      ...item,
      idempotency_key: item.idempotency_key || generateKey("idem"),
      status: item.status || (navigator.onLine ? "SUBMISSION_PENDING" : "WAITING_FOR_INTERNET"),
      created_at: item.created_at || new Date().toISOString(),
      last_attempt_at: item.last_attempt_at || null,
      attempts: item.attempts || 0,
      last_error: item.last_error || ""
    };
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_PENDING, "readwrite");
        tx.objectStore(STORE_PENDING).put(record);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      db.close();
    } catch {
      const fallback = JSON.parse(localStorage.getItem(STORE_PENDING) || "[]").filter(
        x => x.idempotency_key !== record.idempotency_key
      );
      fallback.push(record);
      localStorage.setItem(STORE_PENDING, JSON.stringify(fallback));
    }
    notifyChange();
    return record;
  }

  async function listPendingSubmissions(userId = null) {
    let rows = [];
    try {
      const db = await openDb();
      rows = await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_PENDING, "readonly");
        const req = tx.objectStore(STORE_PENDING).getAll();
        req.onsuccess = () => resolve(req.result || []);
        req.onerror = () => reject(req.error);
      });
      db.close();
    } catch {
      try {
        rows = JSON.parse(localStorage.getItem(STORE_PENDING) || "[]");
      } catch {
        rows = [];
      }
    }
    const filtered = userId ? rows.filter(r => !r.user_id || r.user_id === userId) : rows;
    return filtered.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  }

  async function removePendingSubmission(idempotencyKey) {
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_PENDING, "readwrite");
        tx.objectStore(STORE_PENDING).delete(idempotencyKey);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      db.close();
    } catch {
      const fallback = JSON.parse(localStorage.getItem(STORE_PENDING) || "[]").filter(
        x => x.idempotency_key !== idempotencyKey
      );
      localStorage.setItem(STORE_PENDING, JSON.stringify(fallback));
    }
    notifyChange();
  }

  // --- Draft Persistence (LocalStorage + Optional Backend Sync) ---
  function readLocalDrafts() {
    try {
      return JSON.parse(localStorage.getItem(LS_DRAFTS) || "[]");
    } catch {
      return [];
    }
  }

  function writeLocalDrafts(list) {
    localStorage.setItem(LS_DRAFTS, JSON.stringify(list.slice(0, 20)));
  }

  function saveLocalDraft(draft) {
    const now = new Date().toISOString();
    const id = draft.draft_id || generateKey("DRF").toUpperCase();
    const record = {
      draft_id: id,
      user_id: draft.user_id || null,
      language: draft.language || "en",
      taluka: draft.taluka || "Nanded",
      category_id: draft.category_id || "",
      custom_category: draft.custom_category || "",
      area_type: draft.area_type || "",
      locality: draft.locality || "",
      raw_text: draft.raw_text || "",
      attachment_meta: draft.attachment_meta || {},
      status: "SAVED",
      last_saved_at: now,
      created_at: draft.created_at || now,
      synced: false
    };
    const all = readLocalDrafts().filter(d => d.draft_id !== id);
    all.unshift(record);
    writeLocalDrafts(all);
    return record;
  }

  function listLocalDrafts(userId = null) {
    return readLocalDrafts()
      .filter(d => d.status !== "SUBMITTED" && (!userId || !d.user_id || d.user_id === userId))
      .sort((a, b) => String(b.last_saved_at).localeCompare(String(a.last_saved_at)));
  }

  function deleteLocalDraft(draftId) {
    writeLocalDrafts(readLocalDrafts().filter(d => d.draft_id !== draftId));
  }

  async function saveDraftEverywhere(draft, isAuthenticated) {
    const local = saveLocalDraft(draft);
    if (!navigator.onLine) return local;
    try {
      const payload = {
        draft_id: local.draft_id.startsWith("DRF-") ? local.draft_id : undefined,
        client_token: isAuthenticated ? undefined : getGuestToken(),
        language: local.language,
        taluka: local.taluka,
        category_id: local.category_id,
        custom_category: local.custom_category,
        area_type: local.area_type,
        locality: local.locality,
        raw_text: local.raw_text,
        attachment_meta: local.attachment_meta
      };
      const remote = isAuthenticated
        ? await api.saveDraft(payload)
        : await api.saveGuestDraft(payload);
      if (remote && remote.draft_id) {
        const merged = { ...local, ...remote, synced: true };
        const all = readLocalDrafts().filter(d => d.draft_id !== local.draft_id && d.draft_id !== remote.draft_id);
        all.unshift(merged);
        writeLocalDrafts(all);
        return merged;
      }
    } catch {
      // Keep local draft safely when backend is unreachable
    }
    return local;
  }

  async function listAllDrafts(isAuthenticated, userId = null) {
    const local = listLocalDrafts(userId);
    if (!navigator.onLine) return local;
    try {
      const remote = isAuthenticated
        ? await api.listDrafts()
        : await api.listGuestDrafts(getGuestToken());
      if (Array.isArray(remote)) {
        const map = new Map();
        remote.forEach(r => map.set(r.draft_id, { ...r, synced: true }));
        local.forEach(l => {
          if (!map.has(l.draft_id)) map.set(l.draft_id, l);
        });
        return [...map.values()].sort((a, b) =>
          String(b.last_saved_at).localeCompare(String(a.last_saved_at))
        );
      }
    } catch {
      // Offline or unauthenticated fallback
    }
    return local;
  }

  async function deleteDraftEverywhere(draftId, isAuthenticated) {
    deleteLocalDraft(draftId);
    if (!navigator.onLine) return;
    try {
      if (isAuthenticated) await api.deleteDraft(draftId);
      else await api.deleteGuestDraft(getGuestToken(), draftId);
    } catch {
      // Ignore if draft was local-only
    }
  }

  // --- Retry Pending Submissions Safely with Original Idempotency Key ---
  let syncing = false;
  async function retryPendingSubmissions(userId = null) {
    if (syncing || !navigator.onLine) return [];
    const pending = await listPendingSubmissions(userId);
    if (!pending.length) return [];

    syncing = true;
    const results = [];
    try {
      for (const item of pending) {
        await addPendingSubmission({
          ...item,
          status: "SUBMITTING",
          last_attempt_at: new Date().toISOString(),
          attempts: (item.attempts || 0) + 1
        });
        try {
          let payload = { ...item.payload, idempotency_key: item.idempotency_key };
          // If drafted offline without AI review, run draft classification now if needed
          if (!payload.category_id || payload.needs_offline_draft) {
            try {
              const drafted = await api.draft({
                raw_text: payload.raw_text,
                language: payload.language || "en",
                taluka: payload.taluka || "Nanded"
              });
              payload = {
                ...drafted,
                ...payload,
                category_id: payload.category_id || drafted.category_id,
                department: payload.department || drafted.department,
                summary: payload.summary || drafted.summary,
                masked_text: payload.masked_text || drafted.masked_text,
                priority: payload.priority || drafted.priority,
                estimated_sla_hours: payload.estimated_sla_hours || drafted.estimated_sla_hours,
                idempotency_key: item.idempotency_key
              };
            } catch {
              payload.category_id = payload.category_id || "C028";
              payload.department = payload.department || "District Grievance Coordination Cell";
              payload.summary = payload.summary || String(payload.raw_text || "").slice(0, 140);
            }
          }

          const res = await api.submit(payload, item.idempotency_key);
          if (res && res.grievance_id) {
            await removePendingSubmission(item.idempotency_key);
            if (payload.draft_id) deleteLocalDraft(payload.draft_id);
            setLastSyncedAt(res.last_synced_at || new Date().toISOString());
            results.push({ ok: true, idempotency_key: item.idempotency_key, response: res });
          }
        } catch (err) {
          await addPendingSubmission({
            ...item,
            status: navigator.onLine ? "SUBMISSION_PENDING" : "WAITING_FOR_INTERNET",
            last_attempt_at: new Date().toISOString(),
            attempts: (item.attempts || 0) + 1,
            last_error: err?.message || "Server unreachable"
          });
          results.push({ ok: false, idempotency_key: item.idempotency_key, error: err?.message || "Retry failed" });
        }
      }
    } finally {
      syncing = false;
      notifyChange();
    }
    return results;
  }

  const listeners = new Set();
  function onChange(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }
  function notifyChange() {
    listeners.forEach(fn => {
      try { fn(); } catch {}
    });
  }

  // Register Service Worker for offline shell support
  if ("serviceWorker" in navigator && (location.protocol === "https:" || ["localhost", "127.0.0.1"].includes(location.hostname))) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("./sw.js").catch(() => undefined);
    });
  }

  window.SukrutOffline = {
    generateKey,
    getGuestToken,
    getLastSyncedAt,
    setLastSyncedAt,
    addPendingSubmission,
    listPendingSubmissions,
    removePendingSubmission,
    saveDraftEverywhere,
    listAllDrafts,
    deleteDraftEverywhere,
    deleteLocalDraft,
    retryPendingSubmissions,
    onChange
  };
})();
