/* «Նամակներ ու բոտեր» page — «Նամակներ» tab (creatorly-namakner-boter.md §3, §9).
   State lives in the URL: ?tab=inbox|bots&c=<conversation>&f=<filter>&q=<search>. */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const esc = fmt.escape;
  const ib = $("#ib");
  const listEl = $("#cv-list");
  const chatEl = $("#chat");
  const POLL_MS = 10000;
  const AI = ib.dataset.ai === "1"; // AI suggestions are «Շուտով» until switched on
  const WARN_HOURS = 3;
  const PHONE = window.matchMedia("(max-width: 767px)");
  const CATS = { collab: "Համագործակցություն", question: "Հարց", feedback: "Կարծիք", other: "Այլ" };
  const MONTHS = ["Հունվ", "Փետր", "Մարտ", "Ապր", "Մայիս", "Հունիս", "Հուլիս", "Օգոստ", "Սեպտ", "Հոկտ", "Նոյ", "Դեկտ"];

  const ICON = {
    back: '<path d="M15 18l-6-6 6-6"/>',
    star: '<path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8L3.5 9.7l5.9-.9z"/>',
    wallet: '<rect x="2" y="6" width="20" height="13" rx="2"/><path d="M2 10h20M6 15h4"/>',
    send: '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>',
    spark: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    link: '<path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
    bot: '<rect x="4" y="8" width="16" height="11" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01"/>',
    flow: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
  };
  const svg = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;

  const url = new URL(location.href);
  const state = {
    tab: url.searchParams.get("tab") === "bots" ? "bots" : "inbox",
    filter: ["unread", "automation"].includes(url.searchParams.get("f")) ? url.searchParams.get("f") : "all",
    q: url.searchParams.get("q") || "",
    items: [], next: null, loadingList: false, listError: false,
    convId: Number(url.searchParams.get("c")) || null,
    detail: null, messages: [], olderCursor: null, offset: 0, // server clock − client clock
    pending: [], // optimistic messages {tmp, text, status}
    suggestions: [], hasConversations: true,
    pushed: false,
  };

  // ---------- helpers ----------
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      ...opts, body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 204) return null;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(typeof data.detail === "string" ? data.detail : "Չհաջողվեց․ փորձիր նորից");
      err.status = res.status; err.code = data.code;
      throw err;
    }
    return data;
  }

  let toastTimer;
  function toast(text) {
    const t = $("#toast");
    t.textContent = text; t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), 2600);
  }

  const initials = (name) => {
    const parts = String(name || "?").replace(/[^\p{L}\p{N}\s]/gu, "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    return (parts.length > 1 ? parts[0][0] + parts[1][0] : parts[0].slice(0, 2)).toUpperCase();
  };
  const avatar = (c) => `<span class="av av-${(c.id % 7) + 1}" aria-hidden="true">${esc(initials(c.name))}${
    c.avatar_url ? `<img onerror="this.remove()" src="${esc(c.avatar_url)}" alt="" loading="lazy">` : ""}</span>`;
  const tag = (cat) => `<span class="tag tag-${cat}">${CATS[cat] || CATS.other}</span>`;

  const parse = (iso) => new Date(iso); // naive server times are read as local time
  const pad = (n) => String(n).padStart(2, "0");
  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  function dayLabel(d) {
    const today = new Date();
    const y = new Date(); y.setDate(today.getDate() - 1);
    if (dayKey(d) === dayKey(today)) return "Այսօր";
    if (dayKey(d) === dayKey(y)) return "Երեկ";
    return `${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() !== today.getFullYear() ? " " + d.getFullYear() : ""}`;
  }
  function listTime(iso) {
    if (!iso) return "";
    const d = parse(iso);
    const label = dayLabel(d);
    return label === "Այսօր" ? hm(d) : label;
  }
  const fileSize = (b) => (b >= 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB");
  const isPhone = () => matchMedia("(max-width: 767px)").matches;

  function syncUrl(push) {
    const u = new URL(location.href);
    const set = (k, v) => (v ? u.searchParams.set(k, v) : u.searchParams.delete(k));
    set("tab", state.tab === "bots" ? "bots" : "");
    set("c", state.tab === "inbox" && state.convId ? state.convId : "");
    set("f", state.filter !== "all" ? state.filter : "");
    set("q", state.q);
    if (u.href === location.href) return;
    history[push ? "pushState" : "replaceState"](null, "", u);
  }

  // ---------- tabs ----------
  async function switchTab(tab, push) {
    if (tab === state.tab) return;
    if (state.tab === "bots" && window.Bots && !(await window.Bots.canLeave())) return;
    setTab(tab, push);
  }

  function setTab(tab, push) {
    state.tab = tab;
    if (tab === "bots" && window.Bots) window.Bots.show();
    ib.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
    $("#tab-inbox").hidden = tab !== "inbox";
    $("#tab-bots").hidden = tab !== "bots";
    ib.classList.toggle("is-chat", tab === "inbox" && !!state.convId && isPhone());
    syncUrl(push);
  }
  ib.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab, true)));
  // keyboard: ←/→ between the two tabs
  $(".ib-tabs").addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const next = state.tab === "inbox" ? "bots" : "inbox";
    switchTab(next, true).then(() => $(`[data-tab="${state.tab}"]`).focus());
  });

  // ---------- summary (subtitle, badge, unread filter) ----------
  async function loadSummary() {
    try {
      const s = await api("/api/inbox/summary");
      state.hasConversations = s.has_conversations;
      $("#ib-sub").textContent = `${s.unread} չկարդացած · բոտերը այսօր պատասխանել են ${s.auto_replies_today} նամակի`;
      $("#f-unread").textContent = s.unread ? String(s.unread) : "";
      window.setInboxBadge && window.setInboxBadge(s.unread);
    } catch { /* subtitle stays empty */ }
  }

  // ---------- conversation list ----------
  function listQuery(cursor) {
    const p = new URLSearchParams({ filter: state.filter });
    if (state.q) p.set("q", state.q);
    if (cursor) p.set("cursor", cursor);
    return "/api/inbox/conversations?" + p;
  }

  function itemHtml(it) {
    const note = it.replied_by
      ? `<span class="cv-note">${svg("bot")}${it.replied_by === "ai" ? "AI-ն պատասխանել է" : "Բոտը պատասխանել է"}</span>`
      : it.source_rule ? `<span class="cv-note">${svg("flow")}${esc(it.source_rule.name)}</span>` : "";
    return `<li><button type="button" class="cv${it.unread_count ? " is-unread" : ""}" data-id="${it.id}"
        aria-current="${it.id === state.convId}" aria-label="${esc(it.contact.name)}${it.unread_count ? `, ${it.unread_count} չկարդացած` : ""}">
      ${avatar(it.contact)}
      <span class="cv-main">
        <span class="cv-top"><span class="cv-name ell">${esc(it.contact.name)}</span>${it.is_important ? '<span class="cv-star" aria-label="Կարևոր">★</span>' : ""}
          <span class="cv-time">${listTime(it.last_message_at)}</span></span>
        <span class="cv-prev ell">${esc(it.preview)}</span>
        <span class="cv-tags">${it.category !== "other" ? tag(it.category) : ""}${note}
          ${it.unread_count ? `<span class="cv-badge" aria-hidden="true">${it.unread_count}</span>` : ""}</span>
      </span></button></li>`;
  }

  function renderList() {
    if (state.listError && !state.items.length) {
      listEl.innerHTML = `<li class="cv-empty"><p>Չհաջողվեց բեռնել զրույցները</p><button class="btn" type="button" data-retry>Կրկնել</button></li>`;
      return;
    }
    if (!state.items.length && !state.loadingList) {
      listEl.innerHTML = !state.hasConversations
        ? `<li class="cv-empty"><p>Դեռ նամակներ չկան։ Ստեղծիր ավտոմատացում, որ քոմենթներից դիրեքթ զրույցներ սկսվեն</p>
           <button class="btn btn-primary" type="button" data-goto-bots>Բոտեր</button></li>`
        : `<li class="cv-empty"><p>${state.q ? "Ոչինչ չի գտնվել" : "Այստեղ զրույցներ չկան"}</p></li>`;
      return;
    }
    listEl.innerHTML = state.items.map(itemHtml).join("") +
      (state.loadingList ? skeletonRows(state.items.length ? 2 : 7) : "");
  }
  const skeletonRows = (n) => Array.from({ length: n }, () =>
    `<li class="cv-sk" aria-hidden="true"><span class="skeleton av"></span><span><span class="skeleton" style="width:60%"></span><span class="skeleton" style="width:90%;margin-top:8px"></span></span></li>`).join("");

  let listSeq = 0;
  async function loadList(reset) {
    if (state.loadingList && !reset) return;
    if (!reset && !state.next) return;
    const seq = ++listSeq;
    state.loadingList = true;
    if (reset) { state.items = []; state.next = null; }
    renderList();
    try {
      const d = await api(listQuery(reset ? null : state.next));
      if (seq !== listSeq) return;
      state.items = reset ? d.items : state.items.concat(d.items);
      state.next = d.next_cursor;
      state.listError = false;
    } catch {
      if (seq !== listSeq) return;
      state.listError = true;
    }
    state.loadingList = false;
    renderList();
  }

  // background refresh: first page, merged with what's already loaded
  async function refreshList() {
    try {
      const d = await api(listQuery(null));
      const fresh = new Set(d.items.map((i) => i.id));
      const rest = state.items.filter((i) => !fresh.has(i.id));
      state.items = d.items.concat(rest.length && state.next ? rest : []);
      if (!state.next) state.next = d.next_cursor;
      renderList();
    } catch { /* next poll */ }
  }

  new IntersectionObserver((e) => e[0].isIntersecting && loadList(false), { root: null, rootMargin: "200px" })
    .observe($("#cv-more"));

  listEl.addEventListener("click", (e) => {
    const b = e.target.closest(".cv");
    if (b) return openConv(Number(b.dataset.id), true);
    if (e.target.closest("[data-retry]")) return loadList(true);
    if (e.target.closest("[data-goto-bots]")) return switchTab("bots", true);
  });

  $("#filters").addEventListener("click", (e) => {
    const b = e.target.closest("[data-f]");
    if (!b || b.dataset.f === state.filter) return;
    state.filter = b.dataset.f;
    markFilter();
    syncUrl(false);
    loadList(true);
  });
  function markFilter() {
    document.querySelectorAll("#filters [data-f]").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.f === state.filter)));
  }

  let qTimer;
  const qInput = $("#q");
  qInput.value = state.q;
  qInput.addEventListener("input", () => {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => {
      state.q = qInput.value.trim();
      syncUrl(false);
      loadList(true);
    }, 300);
  });

  // ---------- one conversation ----------
  let convSeq = 0;
  async function openConv(id, push) {
    if (!id) return closeConv(false);
    const seq = ++convSeq;
    const switching = id !== state.convId;
    state.convId = id;
    if (switching) { state.detail = null; state.messages = []; state.pending = []; state.suggestions = []; }
    if (push) state.pushed = true;
    syncUrl(push);
    ib.classList.toggle("is-chat", isPhone());
    listEl.querySelectorAll(".cv").forEach((b) => b.setAttribute("aria-current", String(Number(b.dataset.id) === id)));
    if (switching) renderChatSkeleton();
    try {
      const d = await api(`/api/inbox/conversations/${id}/messages`);
      if (seq !== convSeq) return;
      applyPage(d);
      renderChat(true);
      markRead();
      if (AI) loadSuggestions(id);
    } catch (err) {
      if (seq !== convSeq) return;
      chatEl.innerHTML = `<div class="ib-empty"><p>${esc(err.status === 404 ? "Զրույցը չի գտնվել" : err.message)}</p>
        ${isPhone() ? '<button class="btn" type="button" data-close>Վերադառնալ</button>' : ""}</div>`;
    }
  }

  function closeConv(fromPop) {
    state.convId = null; state.detail = null; convSeq++;
    ib.classList.remove("is-chat");
    chatEl.innerHTML = '<div class="ib-empty"><p>Ընտրիր զրույց ձախից</p></div>';
    listEl.querySelectorAll(".cv").forEach((b) => b.setAttribute("aria-current", "false"));
    if (!fromPop) syncUrl(false);
  }

  function back() {
    if (state.pushed && history.state !== undefined) { state.pushed = false; history.back(); }
    else closeConv(false);
  }

  window.addEventListener("popstate", () => {
    const u = new URL(location.href);
    state.tab = u.searchParams.get("tab") === "bots" ? "bots" : "inbox";
    setTab(state.tab, false);
    const c = Number(u.searchParams.get("c")) || null;
    if (c && c !== state.convId) openConv(c, false);
    else if (!c && state.convId) closeConv(true);
  });

  function applyPage(d) {
    state.detail = d.conversation;
    state.messages = d.messages;
    state.olderCursor = d.next_cursor;
    state.offset = parse(d.now).getTime() - Date.now();
  }

  function renderChatSkeleton() {
    chatEl.innerHTML = `<div class="ch-head"><span class="skeleton" style="width:44px;height:44px;border-radius:50%"></span>
      <span style="flex:1"><span class="skeleton" style="width:40%"></span></span></div>
      <div class="ch-scroll">${[60, 45, 70, 50].map((w, i) =>
        `<span class="skeleton" style="width:${w}%;height:42px;border-radius:16px;${i % 2 ? "align-self:flex-end" : ""}"></span>`).join("")}</div>`;
  }

  function headHtml(c) {
    const ct = c.contact;
    const sub = [ct.username ? "@" + ct.username : "", ct.followers != null ? fmt.compact(ct.followers) + " հետևորդ" : ""].filter(Boolean).join(" · ");
    return `<header class="ch-head">
      <button type="button" class="icon-btn ch-back" data-act="back" aria-label="Վերադառնալ ցուցակին">${svg("back")}</button>
      ${avatar(ct)}
      <div class="ch-who">
        <div class="ch-name-row"><span class="ch-name ell">${esc(ct.name)}</span>
          <span class="ch-cat"><button type="button" class="tag tag-${c.category}" data-act="cat" aria-haspopup="menu" aria-expanded="false"
            aria-label="Կատեգորիա՝ ${CATS[c.category]}։ Փոխել">${CATS[c.category]}</button></span></div>
        <div class="ch-sub ell">${esc(sub)}</div>
      </div>
      <div class="ch-actions">
        <label class="ch-bot">Բոտ <button type="button" class="switch" role="switch" data-act="bot" aria-checked="${!c.bot_paused}"
          aria-label="Բոտ և AI պատասխաններ այս զրույցում"></button></label>
        <button type="button" class="ch-star" data-act="star" aria-pressed="${c.is_important}" aria-label="Նշել որպես կարևոր">${svg("star")}</button>
        <button type="button" class="btn ch-deal" data-act="deal" aria-haspopup="dialog" aria-label="Ֆինանսներ՝ եկամուտ, ծախս, սպասվող">${svg("wallet")}<span>Ֆինանսներ</span></button>
      </div>
    </header>`;
  }

  function sourceHtml(s) {
    if (!s) return "";
    const what = s.trigger_type === "story_reply" ? "Պատասխան story-ին" : s.trigger_type === "dm_keyword" ? "Դիրեքթ նամակ"
      : `Քոմենթ ${s.media_type === "reels" ? "Reels" : "փոստ"}-ի տակ`;
    return `<button type="button" class="src" data-act="rule" data-rule="${s.rule ? s.rule.id : ""}" aria-label="Բացել ավտոմատացումը">
      <span class="src-thumb">${s.media_thumb ? `<img onerror="this.remove()" src="${esc(s.media_thumb)}" alt="" loading="lazy">` : ""}${s.media_type === "reels" ? '<span class="play">▶</span>' : ""}</span>
      <span class="src-main"><span class="src-what">💬 ${what}${s.comment_text ? `․ "${esc(s.comment_text)}"` : ""}</span>
        ${s.rule ? `<span class="src-rule ell">✦ ${esc(s.rule.name)}</span>` : ""}</span></button>`;
  }

  function senderLabel(m) {
    if (m.direction === "in") return "";
    return m.sender === "bot" ? '<span class="auto">✦ Բոտ</span> · ' : m.sender === "ai" ? '<span class="auto">✦ AI</span> · ' : "Դու · ";
  }

  function bodyHtml(m) {
    const p = m.payload || {};
    if (m.type === "postback") return `<div class="bub postback">👆 Սեղմեց․ ${esc(m.body || p.title || "")}</div>`;
    if (m.type === "file") {
      const ext = (String(p.name || "").split(".").pop() || "").toUpperCase();
      const inner = `<span class="file-ic">${svg("file")}</span><span class="ell"><span class="file-name ell" style="display:block">${esc(p.name || "Ֆայլ")}</span>
        <span class="file-sub">${esc(ext)}${p.size ? " · " + fileSize(p.size) : ""}</span></span>`;
      return m.attachment_url ? `<a class="file" href="${esc(m.attachment_url)}" target="_blank" rel="noopener">${inner}</a>` : `<div class="file">${inner}</div>`;
    }
    if (m.type === "image" && m.attachment_url) {
      return `<button type="button" class="img-msg" data-act="zoom" data-src="${esc(m.attachment_url)}" aria-label="Մեծացնել նկարը"><img onerror="this.remove()" src="${esc(m.attachment_url)}" alt="" loading="lazy"></button>`;
    }
    // A message Instagram sends without text (like, sticker, reaction…) — never an empty bubble.
    const text = m.body ? `<div class="bub">${esc(m.body)}</div>` : '<div class="bub is-empty">Չաջակցվող հաղորդագրություն</div>';
    if (m.type === "buttons" && Array.isArray(p.buttons) && p.buttons.length) {
      return `<div class="bub-btns">${text}${p.buttons.map((b) =>
        `<span class="bb">${b.type === "web_url" ? svg("link") : ""}${esc(b.title)}</span>`).join("")}</div>`;
    }
    return text;
  }

  function messagesHtml() {
    let out = "", lastDay = "", prev = null;
    for (const m of state.messages) {
      const d = parse(m.sent_at);
      const k = dayKey(d);
      if (k !== lastDay) { out += `<div class="day">${dayLabel(d)}</div>`; lastDay = k; prev = null; }
      const next = state.messages[state.messages.indexOf(m) + 1];
      const groupEnd = !next || next.sender !== m.sender || next.direction !== m.direction
        || parse(next.sent_at) - d > 5 * 60000 || dayKey(parse(next.sent_at)) !== k;
      // Incoming: like Instagram, the person's small photo next to the last message of a group.
      const body = m.direction === "in"
        ? `<div class="m-row">${groupEnd ? avatar(state.detail.contact) : '<span class="m-av-sp"></span>'}${bodyHtml(m)}</div>`
        : bodyHtml(m);
      out += `<div class="msg ${m.direction}${prev && prev.sender === m.sender ? " same" : ""}">${body}
        ${groupEnd ? `<span class="meta">${senderLabel(m)}${hm(d)}</span>` : ""}</div>`;
      prev = m;
    }
    for (const p of state.pending) {
      out += `<div class="msg out ${p.status}" data-tmp="${p.tmp}"><div class="bub">${esc(p.text)}</div>
        <span class="meta">${p.status === "failed"
          ? `<span class="fail">Չուղարկվեց</span> · <button type="button" data-act="retry" data-tmp="${p.tmp}">Կրկնել</button>`
          : "Ուղարկվում է…"}</span></div>`;
    }
    return out;
  }

  function windowLeftMs() {
    const exp = state.detail && state.detail.window_expires_at;
    return exp ? parse(exp).getTime() - (Date.now() + state.offset) : -1;
  }

  function timerHtml() {
    const left = windowLeftMs();
    if (left <= 0) return `<span class="timer closed">${svg("clock")}24 ժամն անցել է</span>`;
    const h = Math.floor(left / 3600000);
    const text = h >= 1 ? `${h} ժ` : `${Math.max(1, Math.ceil(left / 60000))} ր`;
    return `<span class="timer${left < WARN_HOURS * 3600000 ? " warn" : ""}">${svg("clock")}Պատասխանելու համար՝ ${text}</span>`;
  }

  function footHtml() {
    const closed = windowLeftMs() <= 0;
    const chips = state.suggestions.map((s, i) => `<button type="button" class="ai-chip" data-act="sugg" data-i="${i}">${esc(s)}</button>`).join("");
    return `<footer class="ch-foot">
      <div class="ai-row"><span class="ai-label${AI ? "" : " is-off"}">${svg("spark")}AI առաջարկ${AI ? "" : '<span class="soon">Շուտով</span>'}</span><span id="timer">${timerHtml()}</span></div>
      ${closed ? '<p class="closed-note">24 ժամն անցել է․ կարող ես պատասխանել, երբ մարդը նորից գրի</p>'
        : AI ? `<div class="ai-chips" id="ai-chips">${chips}</div>`
        : '<p class="ai-off-note">AI-ի պատասխանի առաջարկները ժամանակավորապես հասանելի չեն</p>'}
      <form class="compose" id="compose">
        <textarea id="reply" rows="1" maxlength="1000" placeholder="Գրել պատասխան…" aria-label="Պատասխան" ${closed ? "disabled" : ""}></textarea>
        <button class="btn btn-primary" type="submit" id="send" disabled aria-label="Ուղարկել">${svg("send")}<span>Ուղարկել</span></button>
      </form>
    </footer>`;
  }

  function renderChat(toBottom) {
    const c = state.detail;
    if (!c) return;
    const draft = $("#reply") ? $("#reply").value : "";
    chatEl.innerHTML = headHtml(c) +
      `<div class="ch-scroll" id="msgs">${state.olderCursor ? '<button type="button" class="btn ch-older" data-act="older">Ավելի հին նամակներ</button>' : ""}
        ${sourceHtml(c.source)}${messagesHtml()}</div>` + footHtml();
    const ta = $("#reply");
    if (ta && draft) { ta.value = draft; autosize(ta); }
    updateSendBtn();
    if (toBottom) scrollBottom();
  }

  function renderMessagesOnly(keepScroll) {
    const box = $("#msgs");
    if (!box) return renderChat(true);
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    box.innerHTML = (state.olderCursor ? '<button type="button" class="btn ch-older" data-act="older">Ավելի հին նամակներ</button>' : "")
      + sourceHtml(state.detail.source) + messagesHtml();
    if (!keepScroll && nearBottom) scrollBottom();
  }
  const scrollBottom = () => { const b = $("#msgs"); if (b) b.scrollTop = b.scrollHeight; };

  async function loadOlder() {
    const box = $("#msgs");
    try {
      const d = await api(`/api/inbox/conversations/${state.convId}/messages?cursor=${state.olderCursor}`);
      const h = box.scrollHeight;
      state.messages = d.messages.concat(state.messages);
      state.olderCursor = d.next_cursor;
      renderMessagesOnly(true);
      box.scrollTop = box.scrollHeight - h;
    } catch (e) { toast(e.message); }
  }

  async function loadSuggestions(id) {
    try {
      const d = await api(`/api/inbox/conversations/${id}/ai-suggestions`);
      if (id !== state.convId) return;
      state.suggestions = d.items;
      const box = $("#ai-chips");
      if (box) box.innerHTML = d.items.map((s, i) => `<button type="button" class="ai-chip" data-act="sugg" data-i="${i}">${esc(s)}</button>`).join("");
    } catch { /* chips stay empty */ }
  }

  async function markRead() {
    const c = state.detail;
    if (!c || !c.unread_count) return;
    const it = state.items.find((i) => i.id === c.id);
    c.unread_count = 0;
    if (it) { it.unread_count = 0; renderList(); }
    try { await api(`/api/inbox/conversations/${c.id}/read`, { method: "POST" }); loadSummary(); } catch { /* retried on next open */ }
  }

  // ---------- actions ----------
  async function patch(fields, okText) {
    const c = state.detail;
    try {
      const d = await api(`/api/inbox/conversations/${c.id}`, { method: "PATCH", body: fields });
      if (state.detail && state.detail.id === d.id) { Object.assign(state.detail, d); }
      const it = state.items.find((i) => i.id === d.id);
      if (it) { Object.assign(it, { category: d.category, is_important: d.is_important, bot_paused: d.bot_paused }); renderList(); }
      const draft = $("#reply") ? $("#reply").value : "";
      renderChat(false);
      if (draft) $("#reply").value = draft;
      if (okText) toast(okText);
    } catch (e) { toast(e.message); }
  }

  /** «Ֆինանսներ»: this contact's income / expense / pending, added straight into /finance (chat-finance.js). */
  function openFinance() {
    const ct = state.detail.contact;
    window.ChatFinance.open({ id: ct.id, name: ct.name, username: ct.username }, { toast });
  }

  function openMenu(anchor, items, right) {
    closeMenus();
    const wrap = anchor.parentElement;
    const m = document.createElement("div");
    m.className = "menu" + (right ? " right" : "");
    m.setAttribute("role", "menu");
    m.innerHTML = items.map((x, i) => `<button type="button" role="${x.checked !== undefined ? "menuitemradio" : "menuitem"}"
      ${x.checked !== undefined ? `aria-checked="${x.checked}"` : ""} data-i="${i}">${x.label}</button>`).join("");
    m.addEventListener("click", (e) => {
      const b = e.target.closest("[data-i]");
      if (!b) return;
      closeMenus();
      items[Number(b.dataset.i)].run();
    });
    m.addEventListener("keydown", (e) => {
      const btns = [...m.querySelectorAll("button")];
      const i = btns.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); btns[(i + 1) % btns.length].focus(); }
      if (e.key === "ArrowUp") { e.preventDefault(); btns[(i - 1 + btns.length) % btns.length].focus(); }
      if (e.key === "Escape") { closeMenus(); anchor.focus(); }
    });
    wrap.appendChild(m);
    anchor.setAttribute("aria-expanded", "true");
    m.querySelector("button").focus();
  }
  function closeMenus() {
    document.querySelectorAll(".ib .menu").forEach((m) => m.remove());
    document.querySelectorAll('.ib [aria-expanded="true"]').forEach((b) => b.setAttribute("aria-expanded", "false"));
  }
  document.addEventListener("click", (e) => { if (!e.target.closest(".menu, [aria-haspopup]")) closeMenus(); });

  chatEl.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const c = state.detail;
    switch (b.dataset.act) {
      case "back": return back();
      case "bot": return patch({ bot_paused: !c.bot_paused },
        c.bot_paused ? "Բոտը միացված է այս զրույցում" : "Բոտը և AI-ն կանգնեցված են այս զրույցում");
      case "star": return patch({ is_important: !c.is_important });
      case "deal": return openFinance();
      case "cat": return openMenu(b, [...Object.keys(CATS).map((k) => ({
        label: CATS[k], checked: c.category === k, run: () => k !== c.category && patch({ category: k }) })),
        // phone: the header has no star button, «կարևոր» lives here
        ...(PHONE.matches ? [{ label: c.is_important ? "★ Հանել կարևորներից" : "☆ Նշել որպես կարևոր",
          run: () => patch({ is_important: !c.is_important }) }] : [])]);
      case "rule": {
        const id = Number(b.dataset.rule);
        setTab("bots", true);
        return id && window.Bots && window.Bots.open(id);
      }
      case "older": return loadOlder();
      case "zoom": return zoom(b.dataset.src);
      case "retry": return retry(Number(b.dataset.tmp));
      case "sugg": {
        const ta = $("#reply");
        if (!ta || ta.disabled) return;
        ta.value = state.suggestions[Number(b.dataset.i)] || "";
        autosize(ta); updateSendBtn(); ta.focus();
        return;
      }
    }
  });

  // ---------- composer ----------
  function autosize(ta) { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 160) + "px"; }
  function updateSendBtn() {
    const ta = $("#reply"), btn = $("#send");
    if (btn) btn.disabled = !ta || ta.disabled || !ta.value.trim();
  }
  chatEl.addEventListener("input", (e) => { if (e.target.id === "reply") { autosize(e.target); updateSendBtn(); } });
  chatEl.addEventListener("keydown", (e) => {
    if (e.target.id === "reply" && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submit();
    }
  });
  chatEl.addEventListener("submit", (e) => { e.preventDefault(); submit(); });

  let tmpSeq = 0;
  function submit() {
    const ta = $("#reply");
    const text = ta ? ta.value.trim() : "";
    if (!text || ta.disabled) return;
    ta.value = ""; autosize(ta); updateSendBtn();
    const p = { tmp: ++tmpSeq, text, status: "sending", convId: state.convId };
    state.pending.push(p);
    renderMessagesOnly(false); scrollBottom();
    deliver(p);
  }

  async function deliver(p) {
    try {
      const m = await api(`/api/inbox/conversations/${p.convId}/messages`, { method: "POST", body: { text: p.text } });
      state.pending = state.pending.filter((x) => x !== p);
      if (state.convId !== p.convId) return;
      if (!state.messages.some((x) => x.id === m.id)) state.messages.push(m);
      renderMessagesOnly(false);
      const it = state.items.find((i) => i.id === p.convId);
      if (it) {
        Object.assign(it, { preview: m.body, last_message_at: m.sent_at, last_sender: "user", replied_by: null, unread_count: 0 });
        state.items = [it].concat(state.items.filter((i) => i !== it));
        renderList();
      }
    } catch (e) {
      p.status = "failed";
      if (e.code === "window_closed" && state.detail) {
        state.detail.window_expires_at = null;
        renderChat(false);
      } else renderMessagesOnly(false);
      toast(e.message);
    }
  }

  function retry(tmp) {
    const p = state.pending.find((x) => x.tmp === tmp);
    if (!p) return;
    p.status = "sending";
    renderMessagesOnly(false);
    deliver(p);
  }

  // ---------- lightbox ----------
  const lb = $("#lightbox");
  function zoom(src) { lb.querySelector("img").src = src; lb.hidden = false; lb.querySelector(".lb-close").focus(); }
  lb.addEventListener("click", (e) => { if (e.target !== lb.querySelector("img")) lb.hidden = true; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !lb.hidden) lb.hidden = true; });

  // ---------- polling (10 s) and the 24h timer ----------
  async function poll() {
    if (document.hidden || state.tab !== "inbox") return;
    loadSummary();
    refreshList();
    const id = state.convId;
    if (!id || !state.detail) return;
    try {
      const d = await api(`/api/inbox/conversations/${id}/messages`);
      if (id !== state.convId) return;
      const lastOld = state.messages.length ? state.messages[state.messages.length - 1].id : 0;
      const lastNew = d.messages.length ? d.messages[d.messages.length - 1].id : 0;
      const older = state.messages.filter((m) => d.messages.length && m.id < d.messages[0].id);
      const flagsChanged = ["bot_paused", "is_important", "category", "window_expires_at"].some((k) => state.detail[k] !== d.conversation[k]);
      state.detail = d.conversation;
      state.offset = parse(d.now).getTime() - Date.now();
      if (lastNew !== lastOld) {
        state.messages = older.concat(d.messages);
        renderMessagesOnly(false);
        markRead();
      }
      if (flagsChanged) renderChat(false);
      else { const t = $("#timer"); if (t) t.innerHTML = timerHtml(); }
    } catch { /* next poll */ }
  }
  setInterval(poll, POLL_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  setInterval(() => {
    if (!state.detail) return;
    const t = $("#timer");
    const closedNow = windowLeftMs() <= 0;
    if (closedNow && !$("#reply").disabled) renderChat(false); // the window just closed
    else if (t) t.innerHTML = timerHtml();
  }, 30000);

  // ---------- phone: keep the composer above the on-screen keyboard ----------
  if (window.visualViewport) {
    const fit = () => document.documentElement.style.setProperty("--vvh", visualViewport.height + "px");
    visualViewport.addEventListener("resize", fit);
    fit();
  }
  matchMedia("(max-width: 767px)").addEventListener("change", () =>
    ib.classList.toggle("is-chat", state.tab === "inbox" && !!state.convId && isPhone()));

  // ---------- start ----------
  markFilter();
  setTab(state.tab, false);
  loadSummary().then(() => loadList(true));
  if (state.convId) openConv(state.convId, false);
})();
