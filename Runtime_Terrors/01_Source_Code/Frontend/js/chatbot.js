/* Sukrut AI Assistant — Floating Chatbot Widget
 * Connects strictly to the backend endpoint (POST /api/chat).
 * Never stores or accesses any Gemini API key in the browser.
 * Renders AI responses safely via DOM APIs (zero raw innerHTML injection).
 */
(() => {
  "use strict";

  const WELCOME_TEXT = "Hello! 👋 Welcome! I'm your AI assistant. How can I help you today?";
  const SUGGESTED_QUESTIONS = [
    "How do I file a complaint?",
    "Which languages are supported?",
    "What happens to sensitive complaints?",
    "How can I track or reopen a ticket?"
  ];
  const MAX_CHARS = 4000;
  const MAX_HISTORY_SEND = 20;

  // Inline SVG icons (static trusted strings only)
  const ICONS = {
    chat: `<svg class="sk-icon-chat" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/><path d="M12 8v.01"/><path d="M8.5 11.5h.01"/><path d="M15.5 11.5h.01"/></svg>`,
    sparkle: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.3L19 10.2l-5.1 1.9L12 17.4l-1.9-5.3L5 10.2l5.1-1.9L12 3z"/><path d="M19 15l.9 2.4 2.4.9-2.4.9-.9 2.4-.9-2.4-2.4-.9 2.4-.9.9-2.4z"/></svg>`,
    close: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>`,
    closeLauncher: `<svg class="sk-icon-close" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>`,
    minimize: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M5 12h14"/></svg>`,
    trash: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>`,
    send: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg>`,
    copy: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`,
    check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6L9 17l-5-5"/></svg>`
  };

  function safeUrl(raw) {
    try {
      const parsed = new URL(raw);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch {
      return null;
    }
    return null;
  }

  function appendInlineMarkdown(parent, text) {
    // Tokenize inline code, markdown links, bare URLs, bold, and italic safely via DOM nodes.
    const pattern = /(`[^`\n]+`)|(\[([^\]]+)\]\((https?:\/\/[^\s)]+)\))|(https?:\/\/[^\s<>"')\]]+)|(\*\*([^*]+)\*\*)|(\*([^*\n]+)\*)/g;
    let lastIndex = 0;
    let match;

    while ((match = pattern.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }

      if (match[1]) {
        const code = document.createElement("code");
        code.textContent = match[1].slice(1, -1);
        parent.appendChild(code);
      } else if (match[2]) {
        const href = safeUrl(match[4]);
        if (href) {
          const a = document.createElement("a");
          a.href = href;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = match[3];
          parent.appendChild(a);
        } else {
          parent.appendChild(document.createTextNode(match[0]));
        }
      } else if (match[5]) {
        let rawUrl = match[5];
        let trailing = "";
        while (/[.,;:!?]$/.test(rawUrl)) {
          trailing = rawUrl.slice(-1) + trailing;
          rawUrl = rawUrl.slice(0, -1);
        }
        const href = safeUrl(rawUrl);
        if (href) {
          const a = document.createElement("a");
          a.href = href;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = rawUrl;
          parent.appendChild(a);
          if (trailing) parent.appendChild(document.createTextNode(trailing));
        } else {
          parent.appendChild(document.createTextNode(match[0]));
        }
      } else if (match[6]) {
        const strong = document.createElement("strong");
        strong.textContent = match[7];
        parent.appendChild(strong);
      } else if (match[8]) {
        const em = document.createElement("em");
        em.textContent = match[9];
        parent.appendChild(em);
      }

      lastIndex = pattern.lastIndex;
    }

    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function renderTextBlock(container, block) {
    const lines = block.replace(/\r\n/g, "\n").split("\n");
    let listEl = null;
    let listTag = null;
    let paraLines = [];

    const flushPara = () => {
      if (!paraLines.length) return;
      const p = document.createElement("p");
      paraLines.forEach((line, idx) => {
        if (idx > 0) p.appendChild(document.createElement("br"));
        appendInlineMarkdown(p, line);
      });
      container.appendChild(p);
      paraLines = [];
    };

    const flushList = () => {
      if (listEl) {
        container.appendChild(listEl);
        listEl = null;
        listTag = null;
      }
    };

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) {
        flushPara();
        flushList();
        continue;
      }

      const headingMatch = trimmed.match(/^#{1,4}\s+(.+)$/);
      if (headingMatch) {
        flushPara();
        flushList();
        const h = document.createElement("div");
        h.className = "sk-md-heading";
        appendInlineMarkdown(h, headingMatch[1]);
        container.appendChild(h);
        continue;
      }

      const ulMatch = line.match(/^\s*[-*•]\s+(.+)$/);
      if (ulMatch) {
        flushPara();
        if (listTag !== "ul") {
          flushList();
          listEl = document.createElement("ul");
          listTag = "ul";
        }
        const li = document.createElement("li");
        appendInlineMarkdown(li, ulMatch[1]);
        listEl.appendChild(li);
        continue;
      }

      const olMatch = line.match(/^\s*\d+[.)]\s+(.+)$/);
      if (olMatch) {
        flushPara();
        if (listTag !== "ol") {
          flushList();
          listEl = document.createElement("ol");
          listTag = "ol";
        }
        const li = document.createElement("li");
        appendInlineMarkdown(li, olMatch[1]);
        listEl.appendChild(li);
        continue;
      }

      flushList();
      paraLines.push(line);
    }

    flushPara();
    flushList();
  }

  function renderSafeMarkdown(text) {
    const fragment = document.createDocumentFragment();
    const fencePattern = /```([a-zA-Z0-9_+#.-]*)\n?([\s\S]*?)```/g;
    let lastIndex = 0;
    let match;

    while ((match = fencePattern.exec(text)) !== null) {
      if (match.index > lastIndex) {
        renderTextBlock(fragment, text.slice(lastIndex, match.index));
      }

      const wrapper = document.createElement("div");
      wrapper.className = "sk-chat-codeblock";
      const lang = (match[1] || "").trim();
      if (lang) {
        const label = document.createElement("span");
        label.className = "sk-chat-code-lang";
        label.textContent = lang;
        wrapper.appendChild(label);
      }
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = (match[2] || "").replace(/\n$/, "");
      pre.appendChild(code);
      wrapper.appendChild(pre);
      fragment.appendChild(wrapper);

      lastIndex = fencePattern.lastIndex;
    }

    if (lastIndex < text.length) {
      renderTextBlock(fragment, text.slice(lastIndex));
    }

    return fragment;
  }

  function formatTime(date = new Date()) {
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function getChatEndpoint() {
    if (typeof API_BASE === "string" && API_BASE.trim()) {
      const path = (typeof ROUTES === "object" && ROUTES && ROUTES.chat) ? ROUTES.chat : "/api/chat";
      return API_BASE.replace(/\/+$/, "") + path;
    }
    return "/api/chat";
  }

  let activeUserKey = null;
  let destroyActiveChatbot = null;
  let expiryTimer = null;

  function clearExpiryTimer() {
    if (expiryTimer !== null) {
      clearTimeout(expiryTimer);
      expiryTimer = null;
    }
  }

  function decodeTokenExpMs(token) {
    if (!token || typeof token !== "string") return null;
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    try {
      const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
      const pad = "=".repeat((4 - (b64.length % 4)) % 4);
      const payload = JSON.parse(atob(b64 + pad));
      return typeof payload.exp === "number" ? payload.exp * 1000 : null;
    } catch {
      return null;
    }
  }

  function getAuthenticatedSession() {
    let u = null;
    try {
      u = (typeof session !== "undefined" && session) ? session.user : JSON.parse(sessionStorage.getItem("user"));
    } catch {
      u = null;
    }
    const token = u && typeof u.access_token === "string" ? u.access_token.trim() : "";
    if (!token) return null;
    const expMs = decodeTokenExpMs(token);
    if (expMs !== null && Date.now() >= expMs) {
      // Session expired: clear it immediately so chatbot & protected pages lock down.
      try {
        if (typeof session !== "undefined" && session) session.user = null;
        else sessionStorage.removeItem("user");
      } catch {}
      return null;
    }
    return { user: u, token, expMs, key: `${u.user_id || u.id || u.identifier || u.role || "u"}:${token.slice(-16)}` };
  }

  function handleSessionExpired() {
    clearExpiryTimer();
    try {
      if (typeof session !== "undefined" && session) session.user = null;
      else sessionStorage.removeItem("user");
    } catch {}
    destroyChatbot();
    if (typeof toast === "function") {
      toast("Your session has expired. Please sign in again.");
    }
    location.hash = "";
    dispatchEvent(new Event("hashchange"));
  }

  function destroyChatbot() {
    clearExpiryTimer();
    if (destroyActiveChatbot) {
      destroyActiveChatbot();
      destroyActiveChatbot = null;
    }
    const existing = document.getElementById("sk-chat-root");
    if (existing) existing.remove();
    activeUserKey = null;
  }

  function initChatbot(sessionInfo) {
    if (document.getElementById("sk-chat-root")) return;
    activeUserKey = sessionInfo.key;

    const root = document.createElement("div");
    root.id = "sk-chat-root";
    root.className = "sk-chat-root";

    root.innerHTML = `
      <section class="sk-chat-window" id="sk-chat-window" role="dialog" aria-label="AI Assistant chat window" aria-hidden="true">
        <header class="sk-chat-header">
          <div class="sk-chat-identity">
            <div class="sk-chat-avatar">${ICONS.sparkle}</div>
            <div class="sk-chat-title-wrap">
              <h2 class="sk-chat-title">AI Assistant</h2>
              <div class="sk-chat-status"><span class="sk-chat-dot" aria-hidden="true"></span><span>Online</span></div>
            </div>
          </div>
          <div class="sk-chat-actions">
            <button type="button" class="sk-chat-icon-btn" id="sk-chat-clear" title="Clear chat" aria-label="Clear chat">${ICONS.trash}</button>
            <button type="button" class="sk-chat-icon-btn" id="sk-chat-minimize" title="Minimize" aria-label="Minimize chat">${ICONS.minimize}</button>
            <button type="button" class="sk-chat-icon-btn" id="sk-chat-close" title="Close" aria-label="Close chat">${ICONS.close}</button>
          </div>
        </header>
        <div class="sk-chat-messages" id="sk-chat-messages" role="log" aria-live="polite" aria-relevant="additions"></div>
        <div class="sk-chat-composer">
          <form class="sk-chat-form" id="sk-chat-form">
            <textarea class="sk-chat-input" id="sk-chat-input" rows="1" maxlength="${MAX_CHARS}" placeholder="Type your message..." aria-label="Type your message"></textarea>
            <button type="submit" class="sk-chat-send" id="sk-chat-send" aria-label="Send message" title="Send message" disabled>${ICONS.send}</button>
          </form>
          <div class="sk-chat-hint">
            <span>Enter to send · Shift + Enter for new line</span>
            <span id="sk-chat-counter" hidden></span>
          </div>
        </div>
      </section>
      <button type="button" class="sk-chat-launcher" id="sk-chat-launcher" aria-label="Open AI Assistant chat" aria-expanded="false" aria-controls="sk-chat-window">
        ${ICONS.chat}
        ${ICONS.closeLauncher}
        <span class="sk-chat-badge" id="sk-chat-badge" aria-hidden="true"></span>
      </button>
    `;

    document.body.appendChild(root);

    const win = root.querySelector("#sk-chat-window");
    const launcher = root.querySelector("#sk-chat-launcher");
    const badge = root.querySelector("#sk-chat-badge");
    const clearBtn = root.querySelector("#sk-chat-clear");
    const minBtn = root.querySelector("#sk-chat-minimize");
    const closeBtn = root.querySelector("#sk-chat-close");
    const messagesEl = root.querySelector("#sk-chat-messages");
    const form = root.querySelector("#sk-chat-form");
    const input = root.querySelector("#sk-chat-input");
    const sendBtn = root.querySelector("#sk-chat-send");
    const counter = root.querySelector("#sk-chat-counter");

    let isOpen = false;
    let isBusy = false;
    let history = []; // [{ role: "user"|"assistant", content: "..." }]
    let typingEl = null;

    function scrollToBottom() {
      requestAnimationFrame(() => {
        messagesEl.scrollTop = messagesEl.scrollHeight;
      });
    }

    function autoResizeInput() {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 112) + "px";
      const len = input.value.length;
      if (len > MAX_CHARS - 400) {
        counter.hidden = false;
        counter.textContent = `${len}/${MAX_CHARS}`;
      } else {
        counter.hidden = true;
      }
      updateSendState();
    }

    function updateSendState() {
      sendBtn.disabled = isBusy || !input.value.trim();
      messagesEl.querySelectorAll(".sk-chat-chip").forEach((chip) => {
        chip.disabled = isBusy;
      });
    }

    function setOpen(nextOpen) {
      isOpen = nextOpen;
      root.classList.toggle("is-open", isOpen);
      win.classList.toggle("is-open", isOpen);
      win.setAttribute("aria-hidden", String(!isOpen));
      launcher.classList.toggle("is-open", isOpen);
      launcher.setAttribute("aria-expanded", String(isOpen));
      launcher.setAttribute("aria-label", isOpen ? "Close AI Assistant chat" : "Open AI Assistant chat");
      if (isOpen) {
        badge.classList.add("is-hidden");
        scrollToBottom();
        setTimeout(() => {
          if (isOpen) input.focus({ preventScroll: true });
        }, 120);
      } else {
        launcher.focus({ preventScroll: true });
      }
    }

    function appendMessage(role, text, { isError = false, showCopy = false } = {}) {
      const msg = document.createElement("div");
      msg.className = `sk-chat-msg ${role === "user" ? "is-user" : "is-bot"}${isError ? " is-error" : ""}`;

      const bubble = document.createElement("div");
      bubble.className = "sk-chat-bubble";
      if (role === "user" || isError) {
        bubble.textContent = text;
      } else {
        bubble.appendChild(renderSafeMarkdown(text));
      }
      msg.appendChild(bubble);

      const meta = document.createElement("div");
      meta.className = "sk-chat-meta";
      const time = document.createElement("span");
      time.textContent = formatTime();
      meta.appendChild(time);

      if (showCopy && !isError && role === "assistant") {
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "sk-chat-copy-btn";
        copyBtn.setAttribute("aria-label", "Copy response");
        copyBtn.innerHTML = `${ICONS.copy}<span>Copy</span>`;
        copyBtn.addEventListener("click", async () => {
          let copied = false;
          try {
            await navigator.clipboard.writeText(text);
            copied = true;
          } catch {
            // Fallback for non-HTTPS or older clipboard restrictions
            const tmp = document.createElement("textarea");
            tmp.value = text;
            tmp.setAttribute("readonly", "");
            tmp.style.position = "fixed";
            tmp.style.opacity = "0";
            document.body.appendChild(tmp);
            tmp.select();
            try {
              copied = document.execCommand("copy");
            } catch {
              copied = false;
            }
            document.body.removeChild(tmp);
          }
          if (copied) {
            copyBtn.classList.add("is-copied");
            copyBtn.innerHTML = `${ICONS.check}<span>Copied</span>`;
            setTimeout(() => {
              copyBtn.classList.remove("is-copied");
              copyBtn.innerHTML = `${ICONS.copy}<span>Copy</span>`;
            }, 1800);
          }
        });
        meta.appendChild(copyBtn);
      }

      msg.appendChild(meta);
      messagesEl.appendChild(msg);
      scrollToBottom();
      return msg;
    }

    function showWelcome() {
      messagesEl.textContent = "";
      appendMessage("assistant", WELCOME_TEXT, { showCopy: false });

      const suggestions = document.createElement("div");
      suggestions.className = "sk-chat-suggestions";
      SUGGESTED_QUESTIONS.forEach((question) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "sk-chat-chip";
        btn.textContent = question;
        btn.addEventListener("click", () => {
          if (!isBusy) sendMessage(question);
        });
        suggestions.appendChild(btn);
      });
      messagesEl.appendChild(suggestions);
      scrollToBottom();
    }

    function showTyping() {
      if (typingEl) return;
      const msg = document.createElement("div");
      msg.className = "sk-chat-msg is-bot";
      msg.setAttribute("aria-label", "AI Assistant is typing");
      const bubble = document.createElement("div");
      bubble.className = "sk-chat-bubble sk-chat-typing";
      bubble.appendChild(document.createElement("span"));
      bubble.appendChild(document.createElement("span"));
      bubble.appendChild(document.createElement("span"));
      msg.appendChild(bubble);
      typingEl = msg;
      messagesEl.appendChild(msg);
      scrollToBottom();
    }

    function hideTyping() {
      if (typingEl) {
        typingEl.remove();
        typingEl = null;
      }
    }

    async function sendMessage(rawText) {
      const message = String(rawText || "").trim();
      if (!message || isBusy) return;
      if (message.length > MAX_CHARS) {
        appendMessage("assistant", `Please keep your message under ${MAX_CHARS} characters.`, { isError: true });
        return;
      }

      // Remove suggestion chips once conversation begins
      const chips = messagesEl.querySelector(".sk-chat-suggestions");
      if (chips) chips.remove();

      isBusy = true;
      input.value = "";
      autoResizeInput();
      appendMessage("user", message);
      showTyping();

      const historyPayload = history.slice(-MAX_HISTORY_SEND);
      const auth = getAuthenticatedSession();
      if (!auth) {
        hideTyping();
        isBusy = false;
        handleSessionExpired();
        return;
      }

      try {
        const res = await fetch(getChatEndpoint(), {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Authorization": `Bearer ${auth.token}`
          },
          body: JSON.stringify({ message, history: historyPayload })
        });
        const data = await res.json().catch(() => ({}));
        hideTyping();

        if (res.status === 401) {
          isBusy = false;
          handleSessionExpired();
          return;
        }

        if (!res.ok) {
          const detail = typeof data.detail === "string"
            ? data.detail
            : "Sorry, I couldn't get a response right now. Please try again.";
          appendMessage("assistant", detail, { isError: true });
          return;
        }

        const reply = typeof data.reply === "string" ? data.reply.trim() : "";
        if (!reply) {
          appendMessage("assistant", "I received an empty response. Please try asking again.", { isError: true });
          return;
        }

        history.push({ role: "user", content: message });
        history.push({ role: "assistant", content: reply });
        if (history.length > MAX_HISTORY_SEND * 2) {
          history = history.slice(-MAX_HISTORY_SEND * 2);
        }

        appendMessage("assistant", reply, { showCopy: true });
      } catch {
        hideTyping();
        appendMessage(
          "assistant",
          "Unable to reach the assistant right now. Please check that the backend server is running and try again.",
          { isError: true }
        );
      } finally {
        isBusy = false;
        updateSendState();
        if (isOpen) input.focus({ preventScroll: true });
      }
    }

    // Event bindings
    launcher.addEventListener("click", () => setOpen(!isOpen));
    minBtn.addEventListener("click", () => setOpen(false));
    closeBtn.addEventListener("click", () => setOpen(false));

    clearBtn.addEventListener("click", () => {
      if (isBusy) return;
      history = [];
      showWelcome();
      input.focus({ preventScroll: true });
    });

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      sendMessage(input.value);
    });

    input.addEventListener("input", autoResizeInput);

    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (!isBusy && input.value.trim()) {
          sendMessage(input.value);
        }
      }
    });

    const onDocKeydown = (e) => {
      if (e.key === "Escape" && isOpen) {
        setOpen(false);
      }
    };
    document.addEventListener("keydown", onDocKeydown);

    destroyActiveChatbot = () => {
      document.removeEventListener("keydown", onDocKeydown);
      hideTyping();
      history = [];
      isOpen = false;
      isBusy = false;
      messagesEl.textContent = "";
      input.value = "";
      root.remove();
    };

    clearExpiryTimer();
    if (sessionInfo.expMs !== null) {
      const remaining = Math.max(0, sessionInfo.expMs - Date.now());
      expiryTimer = setTimeout(() => {
        if (!getAuthenticatedSession()) {
          handleSessionExpired();
        }
      }, Math.min(remaining + 250, 2147483647));
    }

    showWelcome();
  }

  function syncChatbotAuth() {
    const auth = getAuthenticatedSession();
    if (!auth) {
      destroyChatbot();
      return;
    }
    if (activeUserKey && activeUserKey !== auth.key) {
      destroyChatbot();
    }
    if (!document.getElementById("sk-chat-root")) {
      initChatbot(auth);
    }
  }

  window.syncChatbotAuth = syncChatbotAuth;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", syncChatbotAuth);
  } else {
    syncChatbotAuth();
  }
})();
