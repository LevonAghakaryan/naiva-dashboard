/* «Բոտեր» tab (creatorly-namakner-boter.md §4, §9). URL: ?tab=bots&r=<automation id | ai>.
   inbox.js owns the tab switch: it calls window.Bots.show() and asks window.Bots.canLeave() first. */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const esc = fmt.escape;
  const box = $("#tab-bots");
  if (!box) return;
  const AUTOSAVE_MS = 1500;
  const MAX_VARIANTS = 5;
  const BTN_MAX = 20;
  const TEXT_MAX = 640;

  const ICON = {
    plus: '<path d="M12 5v14M5 12h14"/>',
    spark: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/>',
    chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    comment: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    story: '<circle cx="12" cy="12" r="9" stroke-dasharray="3 2.4"/><path d="M12 8v8M8 12h8"/>',
    dm: '<path d="M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/><path d="m3 7 9 6 9-6"/>',
    more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
    back: '<path d="M15 18l-6-6 6-6"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    close: '<path d="M18 6 6 18M6 6l12 12"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  };
  const svg = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
  const TRIGGERS = {
    comment: { icon: "comment", label: "Քոմենթ փոստի կամ Reels-ի տակ" },
    story_reply: { icon: "story", label: "Պատասխան story-ին" },
    dm_keyword: { icon: "dm", label: "Դիրեքթ նամակ" },
  };
  const STATUS = { active: "Միացված", paused: "Անջատված", draft: "Սևագիր" };
  const EXAMPLES = ["Գին", "Հղում", "Գայդ"];
  const TEMPLATES = [
    { id: "guide", trigger: "comment", icon: "comment", title: "Քոմենթից՝ գայդ դիրեքթով", text: "«գայդ» քոմենթին՝ պատասխան և հղում դիրեքթով" },
    { id: "price", trigger: "dm_keyword", icon: "dm", title: "Գնի հարցին պատասխան դիրեքթով", text: "«գին», «արժե» բառերով նամակին՝ media kit" },
    { id: "story_thanks", trigger: "story_reply", icon: "story", title: "Story-ի պատասխանին՝ շնորհակալություն և հղում", text: "Ցանկացած story-ի պատասխանին" },
  ];

  const S = {
    inited: false, meta: null, rules: [], aiEnabled: false, filter: "all",
    sel: null, // null | "ai" | rule id
    rule: null, draft: null, dirty: false, saving: false, savedAt: null, errors: {}, warnings: [],
    ai: null, aiDraft: null, aiTest: null,
    posts: null, stories: null, ptab: "dm", mview: "edit", whyOpen: false,
  };
  let autosaveTimer = null;

  // ---------- helpers ----------
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      ...opts, body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 204) return null;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = typeof data.detail === "string" ? data.detail : "Չհաջողվեց․ փորձիր նորից";
      throw Object.assign(new Error(msg), { status: res.status, code: data.code, errors: data.errors || {} });
    }
    return data;
  }
  let toastT;
  function toast(text) {
    const t = $("#toast");
    t.textContent = text; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => (t.hidden = true), 2800);
  }
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const isPhone = () => matchMedia("(max-width: 767px)").matches;
  const isTablet = () => matchMedia("(min-width: 768px) and (max-width: 1279px)").matches;
  const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
  function set(obj, path, val) {
    const ks = path.split("."); const last = ks.pop();
    ks.reduce((o, k) => o[k], obj)[last] = val;
  }
  const thumbHtml = (m, cls = "thumb") => `<span class="${cls}">${m && m.thumb ? `<img data-hide-broken src="${esc(m.thumb)}" alt="" loading="lazy">` : ""}${m && m.type === "reels" ? '<span class="play">▶</span>' : ""}</span>`;

  function syncUrl(push) {
    const u = new URL(location.href);
    if (S.sel) u.searchParams.set("r", S.sel); else u.searchParams.delete("r");
    if (u.href !== location.href) history[push ? "pushState" : "replaceState"](null, "", u);
  }

  // ---------- dialogs ----------
  function dialog(html, cls = "bt-dlg") {
    const d = document.createElement("dialog");
    d.className = cls; d.innerHTML = html;
    document.body.appendChild(d);
    d.addEventListener("close", () => d.remove());
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
    d.showModal();
    return d;
  }
  function confirmDlg(title, text, okLabel, danger) {
    return new Promise((resolve) => {
      const d = dialog(`<div class="dlg-body"><h3>${esc(title)}</h3><p>${esc(text)}</p></div>
        <div class="dlg-acts"><button class="btn" type="button" data-no>Չեղարկել</button>
        <button class="btn ${danger ? "btn-red" : "btn-primary"}" type="button" data-yes>${esc(okLabel)}</button></div>`);
      let ok = false;
      d.querySelector("[data-yes]").onclick = () => { ok = true; d.close(); };
      d.querySelector("[data-no]").onclick = () => d.close();
      d.addEventListener("close", () => resolve(ok));
    });
  }
  function proDlg() {
    const d = dialog(`<div class="dlg-body"><h3><span class="pro">PRO</span> Հասանելի է Pro փաթեթում</h3>
      <p>Այս հնարավորությունը միացնելու համար անցիր Pro փաթեթին։</p></div>
      <div class="dlg-acts"><button class="btn" type="button" data-no>Փակել</button>
      <a class="btn btn-primary" href="/#pricing">Տեսնել փաթեթները</a></div>`);
    d.querySelector("[data-no]").onclick = () => d.close();
  }

  // Without Instagram the page is only a preview: anything that creates an automation opens this instead.
  const page = $("#ib").dataset;
  function connectDlg() {
    const d = dialog(`<button type="button" class="icon-btn dlg-x" data-no aria-label="Փակել">${svg("close")}</button>
      <div class="dlg-body">
        <span class="ib-empty-ic" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r="1"/></svg></span>
        <h3 id="ig-dlg-t">Instagram-ը միացված չէ</h3>
        <p>Բոտ ստեղծելու համար նախ կցիր քո Instagram հաշիվը։</p></div>
      <div class="dlg-acts"><button class="btn" type="button" data-no>Հետ</button>
        ${page.canConnect === "1" ? '<a class="btn btn-primary" href="/auth/instagram/login" autofocus>Կցել Instagram</a>'
        : '<button class="btn btn-primary" type="button" disabled>Կցել Instagram</button>'}</div>`, "bt-dlg bt-connect");
    d.setAttribute("aria-labelledby", "ig-dlg-t");
    d.querySelectorAll("[data-no]").forEach((b) => (b.onclick = () => d.close()));
  }

  // ---------- shell ----------
  function shell() {
    box.innerHTML = `
      <aside class="bt-list" aria-label="Ավտոմատացումներ">
        <div class="bt-new"><button type="button" class="btn btn-primary" data-a="new" aria-haspopup="menu" aria-expanded="false">${svg("plus")}Նոր ավտոմատացում</button></div>
        <button type="button" class="bt-ai bt-ov" data-a="overview" aria-current="true"><span class="ic">${svg("chart")}</span><span>Ընդհանուր</span>
          <span class="st">Այսօր և 7 օր</span></button>
        <button type="button" class="bt-ai" data-a="open-ai"></button>
        <div class="bt-filters" role="group" aria-label="Ֆիլտրեր">
          <button type="button" class="chip" data-f="all" aria-pressed="true">Բոլորը</button>
          <button type="button" class="chip" data-f="active" aria-pressed="false">Միացված</button>
          <button type="button" class="chip" data-f="off" aria-pressed="false">Անջատված</button>
        </div>
        <ul class="bt-rules" id="bt-rules"><li class="rl-empty"><span class="skeleton"></span></li></ul>
      </aside>
      <section class="bt-main" id="bt-main" aria-live="polite"></section>
      <aside class="bt-prev" id="bt-prev" aria-label="Նախադիտում">
        <button type="button" class="icon-btn bt-drawer-close" data-a="drawer-close" aria-label="Փակել նախադիտումը">${svg("close")}</button>
        <div id="bt-prev-in"></div>
      </aside>`;
  }

  // ---------- list ----------
  function renderList() {
    box.querySelector(".bt-ov").setAttribute("aria-current", String(S.sel === null));
    const ai = box.querySelector('[data-a="open-ai"]');
    ai.setAttribute("aria-current", String(S.sel === "ai"));
    ai.innerHTML = `<span class="ic">${svg("spark")}</span><span>AI պատասխաններ</span>
      ${S.meta && !S.meta.ai_available ? '<span class="st"><span class="soon">Շուտով</span></span>'
        : `<span class="st"><span class="dot ${S.aiEnabled ? "active" : "paused"}" aria-hidden="true"></span>${S.aiEnabled ? "Միացված" : "Անջատված"}</span>`}`;
    box.querySelectorAll("[data-f]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === S.filter)));
    const rows = S.rules.filter((r) => S.filter === "all" || (S.filter === "active" ? r.status === "active" : r.status !== "active"));
    const ul = $("#bt-rules");
    if (!rows.length) {
      ul.innerHTML = `<li class="rl-empty">${S.rules.length ? "Այստեղ ավտոմատացումներ չկան" : "Դեռ ավտոմատացումներ չկան"}</li>`;
      return;
    }
    ul.innerHTML = rows.map((r) => {
      const kws = r.match_mode === "any" ? ['<span class="kw">ցանկացած</span>']
        : r.keywords.slice(0, 3).map((k) => `<span class="kw">${esc(k)}</span>`).concat(r.keywords.length > 3 ? [`<span class="kw">+${r.keywords.length - 3}</span>`] : []);
      const rate = r.dm_sent ? Math.round((r.clicks / r.dm_sent) * 100) : 0;
      const media = r.media_type ? thumbHtml({ thumb: r.media_thumb, type: r.media_type })
        : `<span class="thumb ic ${r.trigger_type === "story_reply" ? "story" : r.trigger_type === "dm_keyword" ? "dm" : ""}">${svg(TRIGGERS[r.trigger_type].icon)}</span>`;
      return `<li><button type="button" class="rl" data-id="${r.id}" aria-current="${S.sel === r.id}">
        ${media}<span class="rl-main">
          <span class="rl-top"><span class="dot ${r.status}" aria-hidden="true"></span><span class="rl-name ell">${esc(r.name)}</span></span>
          <span class="rl-kws">${kws.join("")}</span>
          <span class="rl-stat">${STATUS[r.status]}${r.dm_sent ? ` · ${fmt.full(r.dm_sent)} DM · ${rate}% սեղմում` : ""}</span>
        </span></button></li>`;
    }).join("");
  }

  async function loadRules() {
    const d = await api("/api/bots/rules");
    S.rules = d.items; S.aiEnabled = d.ai_enabled;
    renderList();
  }

  function newMenu(btn) {
    closeMenus();
    const sheet = isPhone();
    const wrap = btn.parentElement;
    const m = document.createElement("div");
    m.className = "bt-menu" + (sheet ? " sheet" : "");
    m.setAttribute("role", "menu");
    m.innerHTML = `<div class="mh">Ընտրիր տրիգերը</div>` + Object.entries(TRIGGERS).map(([k, t]) =>
      `<button type="button" role="menuitem" data-trigger="${k}">${svg(t.icon)}${t.label}</button>`).join("");
    if (sheet) { const bg = document.createElement("div"); bg.className = "sheet-bg"; bg.onclick = closeMenus; wrap.appendChild(bg); }
    wrap.appendChild(m);
    btn.setAttribute("aria-expanded", "true");
    m.querySelector("button").focus();
    m.addEventListener("click", (e) => {
      const b = e.target.closest("[data-trigger]");
      if (b) { closeMenus(); createRule(b.dataset.trigger); }
    });
    menuKeys(m, btn);
  }
  function menuKeys(m, anchor) {
    m.addEventListener("keydown", (e) => {
      const bs = [...m.querySelectorAll("button")]; const i = bs.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); bs[(i + 1) % bs.length].focus(); }
      if (e.key === "ArrowUp") { e.preventDefault(); bs[(i - 1 + bs.length) % bs.length].focus(); }
      if (e.key === "Escape") { closeMenus(); anchor.focus(); }
    });
  }
  function closeMenus() {
    box.querySelectorAll(".bt-menu, .sheet-bg").forEach((m) => m.remove());
    box.querySelectorAll('[aria-expanded="true"]').forEach((b) => b.setAttribute("aria-expanded", "false"));
  }
  document.addEventListener("click", (e) => { if (!e.target.closest(".bt-menu, [aria-haspopup]")) closeMenus(); });

  async function createRule(trigger, template) {
    if (page.account !== "1") return connectDlg();
    if (!(await canLeave())) return;
    try {
      const r = await api("/api/bots/rules", { method: "POST", body: { trigger_type: trigger, template: template || null } });
      await loadRules();
      await select(r.id, true, r);
    } catch (e) { toast(e.message); }
  }

  // ---------- selection ----------
  async function select(sel, push, preloaded, openOverview) {
    if (sel === S.sel && !preloaded && !openOverview) return;
    if (!(await canLeave())) return;
    S.sel = sel; S.errors = {}; S.warnings = []; S.mview = "edit"; S.whyOpen = false; S.aiTest = null;
    S.rule = null; S.draft = null; S.dirty = false;
    syncUrl(push);
    renderList();
    box.classList.toggle("is-open", !!sel || !!openOverview); // phone: the overview opens full screen too
    if (!sel) return renderOverview();
    $("#bt-main").innerHTML = `<div class="bt-scroll">${[70, 160, 120, 200].map((h) => `<span class="skeleton" style="height:${h}px;border-radius:16px"></span>`).join("")}</div>`;
    try {
      if (sel === "ai") {
        S.ai = await api("/api/bots/ai-settings");
        S.aiDraft = clone(S.ai);
        S.ptab = "dm";
        renderAi();
      } else {
        const r = preloaded || await api(`/api/bots/rules/${sel}`);
        S.rule = r; S.draft = clone(r);
        S.ptab = r.trigger_type === "dm_keyword" ? "dm" : r.trigger_type === "story_reply" ? "post" : "post";
        renderBuilder();
        loadMedia();
      }
    } catch (e) {
      $("#bt-main").innerHTML = `<div class="bt-center"><p>${esc(e.status === 404 ? "Ավտոմատացումը չի գտնվել" : e.message)}</p>
        <button class="btn" type="button" data-a="back">Վերադառնալ</button></div>`;
      renderPreview();
    }
  }

  async function canLeave() {
    if (!S.dirty) return true;
    if (S.draft && S.rule && S.rule.status === "draft") { await saveRule(true); return true; } // drafts autosave
    const ok = await confirmDlg("Չպահպանված փոփոխություններ կան", "Դուրս գա՞լ առանց պահպանելու։ Փոփոխությունները կկորչեն։", "Դուրս գալ", true);
    if (ok) S.dirty = false;
    return ok;
  }

  // ---------- overview / empty states ----------
  async function renderOverview() {
    const main = $("#bt-main");
    const top = `<div class="bt-mtop"><button type="button" class="icon-btn" data-a="back" aria-label="Վերադառնալ ցուցակին">${svg("back")}</button><span class="t">Ընդհանուր</span></div>`;
    main.classList.remove("show-prev");
    renderPreview();
    if (!S.rules.length) {
      main.innerHTML = top + `<div class="bt-scroll"><div class="bt-center" style="flex:none;padding-top:28px">
          <span class="ib-empty-ic" aria-hidden="true">${svg("spark")}</span>
          <h2 class="ov-h">Ստեղծիր առաջին ավտոմատացումը</h2>
          <p style="margin:0">Ընտրիր պատրաստի կաղապար կամ սկսիր զրոյից՝ «+ Նոր ավտոմատացում»</p></div>
        <div class="tpl-grid">${TEMPLATES.map((t) => `<button type="button" class="tpl" data-tpl="${t.id}" data-trigger="${t.trigger}">
          <span class="ic">${svg(t.icon)}</span><b>${t.title}</b><span>${t.text}</span></button>`).join("")}</div></div>`;
      return;
    }
    main.innerHTML = top + `<div class="bt-scroll"><span class="skeleton" style="height:180px;border-radius:16px"></span></div>`;
    try {
      const [today, week] = await Promise.all([api("/api/bots/stats?range=today"), api("/api/bots/stats?range=7d")]);
      if (S.sel) return;
      const tiles = (s) => [["Բոտը արձագանքեց", s.triggered], ["Ուղարկված DM", s.dm_sent], ["Սեղմումներ", s.clicks], ["Հղումներ", s.links], ["AI պատասխաններ", s.ai_replies]]
        .map(([l, v]) => `<div class="ov-tile"><b>${fmt.full(v)}</b><span>${l}</span></div>`).join("");
      main.innerHTML = top + `<div class="bt-scroll">
        <h2 class="ov-h">Այսօր</h2><div class="ov-grid">${tiles(today)}</div>
        <h2 class="ov-h">Վերջին 7 օրը</h2><div class="ov-grid">${tiles(week)}</div>
        <p class="muted">${today.active_rules} միացված ավտոմատացում · ավտոմատացումը խմբագրելու համար ընտրիր այն ցուցակից</p></div>`;
    } catch (e) { main.innerHTML = `<div class="bt-center"><p>${esc(e.message)}</p></div>`; }
  }

  // ---------- builder ----------
  function stepErr(k) { return S.errors[k] ? `<div class="step-err" role="alert">${esc(S.errors[k])}</div>` : ""; }
  const counter = (path, max) => {
    const n = (get(S.draft, path) || "").length;
    return `<span class="cnt${n > max ? " over" : ""}" data-cnt="${path}" data-max="${max}">${n}/${max}</span>`;
  };
  const sw = (path, label, opts = {}) => `<button type="button" class="switch" role="switch" data-sw="${path}"
    aria-checked="${!!get(S.draft, path)}" aria-label="${esc(label)}" ${opts.disabled ? "disabled" : ""} ${opts.pro ? 'data-pro="1"' : ""}></button>`;

  function headHtml() {
    const r = S.draft, st = S.rule.stats;
    const saved = r.status === "draft" ? `<span class="bt-saved" id="bt-saved">${S.saving ? "Պահպանվում է…" : S.dirty ? "Չպահպանված" : "Պահպանված է"}</span>` : "";
    return `<div class="bt-mtop"><button type="button" class="icon-btn" data-a="back" aria-label="Վերադառնալ ցուցակին">${svg("back")}</button>
        <span class="t ell">${esc(r.name)}</span>${moreBtn()}</div>
      <div class="bt-mseg" role="group" aria-label="Տեսք"><button type="button" data-mview="edit" aria-pressed="${S.mview === "edit"}">Կարգավորում</button>
        <button type="button" data-mview="preview" aria-pressed="${S.mview === "preview"}">Նախադիտում</button></div>
      <div class="bt-head">
        <input class="bt-name" data-k="name" value="${esc(r.name)}" maxlength="120" aria-label="Ավտոմատացման անունը">
        ${saved}
        <label class="bt-onoff"><span class="dot ${r.status}" aria-hidden="true"></span>${STATUS[r.status]}
          <button type="button" class="switch" role="switch" data-a="onoff" aria-checked="${r.status === "active"}" aria-label="Միացված"></button></label>
        <button type="button" class="btn bt-prev-btn" data-a="drawer">${svg("eye")}Նախադիտում</button>
        <span class="bt-more-d">${moreBtn()}</span>
        ${r.status !== "draft" ? `<div class="bt-statline"><span>Բոտը արձագանքեց <b>${fmt.full(st.triggered)}</b></span><span>DM <b>${fmt.full(st.dm_sent)}</b></span>
          <span>Սեղմումներ <b>${fmt.full(st.clicks)}</b></span><span>Հղումներ <b>${fmt.full(st.links)}</b></span></div>` : ""}
      </div>`;
  }
  const moreBtn = () => `<span class="bt-more"><button type="button" class="icon-btn" data-a="more" aria-haspopup="menu" aria-expanded="false" aria-label="Այլ գործողություններ">${svg("more")}</button></span>`;

  function mediaStep() {
    const r = S.draft, story = r.trigger_type === "story_reply", pro = S.meta.is_pro;
    const list = story ? S.stories : S.posts;
    const sel = r.media && r.media.id;
    let strip;
    if (list === null) strip = `<div class="posts-strip">${"<span class='skeleton' style='aspect-ratio:4/5;height:auto'></span>".repeat(4)}</div>`;
    else if (!list.length) strip = `<p class="muted" style="padding-left:28px">${story ? "Հիմա ակտիվ story չկա" : "Փոստեր դեռ չկան"}</p>`;
    else {
      const items = list.slice(0, 4);
      if (sel && !items.some((p) => p.id === sel) && r.media) items[3] = r.media;
      strip = `<div class="posts-strip">${items.map((p) => pickHtml(p, sel)).join("")}
        ${!story ? '<button type="button" class="link-btn" data-a="all-posts">Տեսնել բոլորը</button>' : ""}</div>`;
    }
    const radio = (val, label, extra = "") => {
      const locked = !pro && !story && val !== "specific";
      return `<label class="radio${locked ? " locked" : ""}" ${locked ? 'data-pro="1"' : ""}><input type="radio" name="media_mode" value="${val}"
        ${r.media_mode === val ? "checked" : ""} ${locked ? 'aria-disabled="true"' : ""}><span>${label}</span>${extra}</label>`;
    };
    const proTag = pro ? "" : ' <span class="pro">PRO</span>';
    return `<section class="step${S.errors.media ? " has-err" : ""}" data-preview="post">
      <div class="step-h"><span class="step-n">1</span><span class="step-t">${story ? "Երբ ինչ-որ մեկը պատասխանում է…" : "Երբ ինչ-որ մեկը քոմենթ է գրում…"}</span></div>
      ${radio("specific", story ? "կոնկրետ story-ի" : "կոնկրետ փոստի կամ Reels-ի տակ")}
      ${r.media_mode === "specific" ? strip : ""}
      ${story ? radio("any", "ցանկացած story-ի")
        : radio("any", "ցանկացած փոստի կամ Reels-ի տակ", ` <span class="tip" tabindex="0" data-tip="Կաշխատի քո բոլոր փոստերի և Reels-ի վրա">i</span>${proTag}`)
        + radio("next", "հաջորդ փոստի կամ Reels-ի տակ", ` <span class="tip" tabindex="0" data-tip="Կաշխատի առաջին փոստի վրա, որը կդնես միացնելուց հետո">i</span>${proTag}`)}
      ${stepErr("media")}</section>`;
  }
  const pickHtml = (p, sel) => `<button type="button" class="pick" data-pick="${p.id}" aria-pressed="${p.id === sel}"
    aria-label="${esc((p.caption || (p.type === "reels" ? "Reels" : p.type === "story" ? "Story" : "Փոստ")) + " · " + fmt.dayMonth(p.posted_at))}">
    <span class="cap">${esc(p.caption || "")}</span>${p.thumb ? `<img data-hide-broken src="${esc(p.thumb)}" alt="" loading="lazy">` : ""}${p.type === "reels" ? '<span class="play">▶</span>' : ""}</button>`;

  function keywordsStep(n) {
    const r = S.draft, dm = r.trigger_type === "dm_keyword", story = r.trigger_type === "story_reply";
    const title = dm ? "Երբ նամակում կա…" : story ? "Եվ պատասխանում կա…" : "Եվ քոմենթում կա…";
    const chips = r.keywords.map((k, i) => `<span class="kwchip">${esc(k)}<button type="button" data-kwdel="${i}" aria-label="Հեռացնել ${esc(k)}">×</button></span>`).join("");
    return `<section class="step${S.errors.keywords ? " has-err" : ""}" data-preview="${dm ? "dm" : "comments"}">
      <div class="step-h"><span class="step-n">${n}</span><span class="step-t">${title}</span></div>
      <label class="radio"><input type="radio" name="match_mode" value="keywords" ${r.match_mode === "keywords" ? "checked" : ""}><span>կոնկրետ բառ կամ բառեր</span></label>
      ${r.match_mode === "keywords" ? `<div class="chipbox" data-a="focus-kw">${chips}<input id="kw-in" placeholder="${r.keywords.length ? "" : "Օրինակ՝ գայդ, guide"}" aria-label="Բանալի բառեր"></div>
        <span class="hint">Բառերը բաժանիր ստորակետով։ Կարող ես գրել նաև արտահայտություն («ինչ արժե»)։ Բառի ձևերն էլ են հաշվվում՝ «արժեք» → «արժեքը», «արժեքներ»։</span>
        <div class="examples"><span class="hint">Օրինակ՝</span>${EXAMPLES.map((e) => `<button type="button" class="ex" data-ex="${e}">+ ${e}</button>`).join("")}</div>` : ""}
      <label class="radio"><input type="radio" name="match_mode" value="any" ${r.match_mode === "any" ? "checked" : ""}><span>${dm ? "ցանկացած նամակ" : "ցանկացած բառ"}</span></label>
      ${stepErr("keywords")}</section>`;
  }

  function commentReplyStep(n) {
    const c = S.draft.config.comment_reply;
    const vars = c.variants.map((v, i) => `<div class="var-row"><input class="inp" data-k="config.comment_reply.variants.${i}" value="${esc(v)}" maxlength="300" aria-label="Տարբերակ ${i + 1}">
      ${c.variants.length > 1 ? `<button type="button" class="icon-btn" data-vardel="${i}" aria-label="Հեռացնել տարբերակ ${i + 1}">${svg("close")}</button>` : ""}</div>`).join("");
    return `<section class="step${S.errors.comment_reply ? " has-err" : ""}" data-preview="comments">
      <div class="step-h"><span class="step-n">${n}</span><span class="step-t">Պատասխանել քոմենթին փոստի տակ</span>${sw("config.comment_reply.enabled", "Պատասխանել քոմենթին")}</div>
      ${c.enabled ? `${vars}${c.variants.length < MAX_VARIANTS ? '<button type="button" class="link-btn" style="align-self:flex-start;padding:0" data-a="var-add">+ Ավելացնել տարբերակ</button>' : ""}
        <span class="hint">Ամեն անգամ կընտրվի պատահական տարբերակ, որ Instagram-ը սպամ չհամարի</span>` : ""}
      ${stepErr("comment_reply")}</section>`;
  }

  function dmStep(n) {
    const c = S.draft.config, dm = S.draft.trigger_type === "dm_keyword", pro = S.meta.is_pro;
    const openOff = !c.opening_dm.enabled;
    const lockTip = "Հասանելի է միայն բացման նամակով, որովհետև հաջորդ նամակները կարելի է ուղարկել միայն մարդու պատասխանից հետո";
    const proTag = pro ? "" : '<span class="pro">PRO</span>';
    const sub = (key, title, fields, err) => {
      const locked = openOff;
      return `<div class="sub${c[key].enabled ? "" : " off"}${locked ? " locked" : ""}">
        <div class="sub-h"><span class="t">${title}</span>${proTag}${locked ? `<span class="tip" tabindex="0" data-tip="${lockTip}">i</span>` : ""}
          ${sw(`config.${key}.enabled`, title, { disabled: locked, pro: !pro })}</div>
        <div class="fields" style="display:${c[key].enabled ? "flex" : "none"};flex-direction:column;gap:10px">${fields}</div>${stepErr(err)}</div>`;
    };
    return `<section class="step${["opening_dm", "follow_gate", "email"].some((k) => S.errors[k]) ? " has-err" : ""}" data-preview="dm">
      <div class="step-h"><span class="step-n">${n}</span><span class="step-t">Նրանք կստանան…</span></div>
      <div class="sub${c.opening_dm.enabled ? "" : " off"}" style="border:0;padding:0">
        <div class="sub-h"><span class="t">Բացման նամակ</span>${sw("config.opening_dm.enabled", "Բացման նամակ")}</div>
        <div class="fields" style="display:${c.opening_dm.enabled ? "flex" : "none"};flex-direction:column;gap:10px">
          <div class="field"><div class="field-row"><label for="f-open">Նամակի տեքստը</label>${counter("config.opening_dm.text", TEXT_MAX)}</div>
            <textarea id="f-open" class="ta" data-k="config.opening_dm.text" maxlength="${TEXT_MAX}">${esc(c.opening_dm.text)}</textarea></div>
          <div class="field"><div class="field-row"><label for="f-open-b">Կոճակի անունը${dm ? " (կարելի է թողնել դատարկ)" : ""}</label>${counter("config.opening_dm.button", BTN_MAX)}</div>
            <input id="f-open-b" class="inp" data-k="config.opening_dm.button" maxlength="${BTN_MAX}" value="${esc(c.opening_dm.button)}" placeholder="${dm ? "Առանց կոճակի" : "Ստանալ հղումը"}"></div>
          ${!dm ? `<div class="why"><button type="button" class="link-btn" style="padding:0" data-a="why" aria-expanded="${S.whyOpen}">ⓘ Ինչու է բացման նամակը կարևոր</button>
            ${S.whyOpen ? '<div class="why-pop" role="note">Instagram-ը թույլ է տալիս քոմենթից հետո ուղարկել միայն մեկ նամակ։ Երբ մարդը սեղմում է կոճակը, բացվում է 24 ժամ, և արդեն կարող ենք ուղարկել հղումը և հաջորդ նամակները։</div>' : ""}</div>` : ""}
        </div>${stepErr("opening_dm")}
      </div>
      ${sub("follow_gate", "Խնդրել հետևել էջին, նախքան հղումը ստանալը", `
        <div class="field"><div class="field-row"><label for="f-fg">Նամակի տեքստը</label>${counter("config.follow_gate.text", TEXT_MAX)}</div>
          <textarea id="f-fg" class="ta" data-k="config.follow_gate.text" maxlength="${TEXT_MAX}">${esc(c.follow_gate.text)}</textarea></div>
        <div class="field"><div class="field-row"><label for="f-fg-b">Կոճակի անունը</label>${counter("config.follow_gate.button", BTN_MAX)}</div>
          <input id="f-fg-b" class="inp" data-k="config.follow_gate.button" maxlength="${BTN_MAX}" value="${esc(c.follow_gate.button)}"></div>`, "follow_gate")}
      ${sub("email", "Խնդրել email-ը", `
        <div class="field"><label for="f-em">Հարցի տեքստը</label>
          <textarea id="f-em" class="ta" data-k="config.email.question" maxlength="${TEXT_MAX}">${esc(c.email.question)}</textarea></div>
        <div class="field"><label for="f-em-i">Սխալ email-ի դեպքում</label>
          <input id="f-em-i" class="inp" data-k="config.email.invalid" maxlength="${TEXT_MAX}" value="${esc(c.email.invalid)}"></div>`, "email")}
    </section>`;
  }

  function finalStep(n) {
    const f = S.draft.config.final_dm;
    return `<section class="step${S.errors.final_dm ? " has-err" : ""}" data-preview="dm">
      <div class="step-h"><span class="step-n">${n}</span><span class="step-t">Իսկ հետո կստանան…</span></div>
      <div class="field"><div class="field-row"><label for="f-fin">Նամակի տեքստը</label>${counter("config.final_dm.text", TEXT_MAX)}</div>
        <textarea id="f-fin" class="ta" data-k="config.final_dm.text" maxlength="${TEXT_MAX}">${esc(f.text)}</textarea></div>
      <div class="field"><label for="f-url">Հղում</label>
        <input id="f-url" class="inp" type="url" inputmode="url" data-k="config.final_dm.url" value="${esc(f.url)}" placeholder="https://"></div>
      <div class="field"><div class="field-row"><label for="f-fin-b">Հղման կոճակի անունը</label>${counter("config.final_dm.button", BTN_MAX)}</div>
        <input id="f-fin-b" class="inp" data-k="config.final_dm.button" maxlength="${BTN_MAX}" value="${esc(f.button)}"></div>
      ${stepErr("final_dm")}</section>`;
  }

  function saveBarHtml() {
    if (!S.dirty || (S.rule && S.rule.status === "draft" && S.sel !== "ai")) return "";
    return `<div class="bt-savebar" role="region" aria-label="Պահպանում"><span class="t">Չպահպանված փոփոխություններ կան</span>
      <button type="button" class="btn" data-a="discard">Չեղարկել</button>
      <button type="button" class="btn btn-primary" data-a="save" ${S.saving ? "disabled" : ""}>Պահպանել</button></div>`;
  }

  function renderBuilder(keepFocus) {
    const main = $("#bt-main");
    const active = document.activeElement;
    const focusKey = keepFocus && active && (active.dataset.k || active.id);
    const caret = focusKey && active.selectionStart != null ? [active.selectionStart, active.selectionEnd] : null;
    const scroll = main.querySelector(".bt-scroll");
    const top = scroll ? scroll.scrollTop : 0;
    const t = S.draft.trigger_type;
    let n = 0;
    const steps = [
      t !== "dm_keyword" ? mediaStep(++n) : "",
      keywordsStep(++n),
      t === "comment" ? commentReplyStep(++n) : "",
      dmStep(++n),
      finalStep(++n),
    ].join("");
    main.classList.toggle("show-prev", S.mview === "preview");
    main.innerHTML = headHtml() + `<div class="bt-scroll">${S.warnings.map((w) => `<div class="bt-warn" role="status">⚠ ${esc(w)}</div>`).join("")}${steps}</div>`
      + `<div class="bt-mprev" id="bt-mprev"></div>` + saveBarHtml();
    const sc = main.querySelector(".bt-scroll");
    if (sc) sc.scrollTop = top;
    if (focusKey) {
      const el = main.querySelector(`[data-k="${focusKey}"]`) || document.getElementById(focusKey);
      if (el) { el.focus(); if (caret && el.setSelectionRange) try { el.setSelectionRange(...caret); } catch { /* type=url */ } }
    }
    renderPreview();
  }

  function markDirty() {
    S.dirty = true;
    const saved = $("#bt-saved");
    if (saved) saved.textContent = "Չպահպանված";
    if (S.sel === "ai" || S.rule.status !== "draft") {
      if (!$("#bt-main .bt-savebar")) $("#bt-main").insertAdjacentHTML("beforeend", saveBarHtml());
    } else {
      clearTimeout(autosaveTimer);
      autosaveTimer = setTimeout(() => saveRule(true), AUTOSAVE_MS);
    }
  }

  function ruleBody() {
    const d = S.draft;
    return { name: d.name.trim() || S.rule.name, media_mode: d.media_mode, media_id: d.media ? d.media.id : null,
      match_mode: d.match_mode, keywords: d.keywords, config: d.config };
  }

  async function saveRule(silent) {
    clearTimeout(autosaveTimer);
    if (!S.dirty || !S.draft) return true;
    S.saving = true;
    const saved = $("#bt-saved"); if (saved) saved.textContent = "Պահպանվում է…";
    const sentFor = S.sel;
    const sent = JSON.stringify(ruleBody());
    try {
      const r = await api(`/api/bots/rules/${S.rule.id}`, { method: "PUT", body: JSON.parse(sent) });
      S.saving = false;
      if (S.sel !== sentFor) return true;
      S.rule = r; S.errors = {};
      // whatever was typed while saving stays in the draft (and stays dirty)
      S.dirty = JSON.stringify(ruleBody()) !== sent;
      if (!S.dirty) { S.draft = clone(r); }
      updateListRow(r);
      if (silent) { const s = $("#bt-saved"); if (s) s.textContent = "Պահպանված է"; }
      else { toast("Պահպանված է"); renderBuilder(true); }
      return true;
    } catch (e) {
      S.saving = false;
      if (e.code === "pro_required") proDlg();
      else if (e.status === 422 && Object.keys(e.errors).length) { S.errors = e.errors; renderBuilder(true); toast(e.message); }
      else toast(e.message || "Չհաջողվեց․ փորձիր նորից");
      const s = $("#bt-saved"); if (s) s.textContent = "Չպահպանված";
      return false;
    }
  }

  function updateListRow(r) {
    const it = S.rules.find((x) => x.id === r.id);
    if (it) Object.assign(it, { name: r.name, status: r.status, keywords: r.keywords, match_mode: r.match_mode,
      media_type: r.media ? r.media.type : null, media_thumb: r.media ? r.media.thumb : null });
    renderList();
  }

  async function toggleActive() {
    const r = S.rule;
    try {
      if (r.status === "active") {
        if (S.dirty && !(await confirmDlg("Չպահպանված փոփոխություններ կան", "Անջատելուց առաջ պահպանե՞լ փոփոխությունները։", "Պահպանել", false))) return renderBuilder(true);
        if (S.dirty && !(await saveRule(true))) return;
        const out = await api(`/api/bots/rules/${r.id}/pause`, { method: "POST" });
        S.rule = out; S.draft = clone(out); S.warnings = [];
        toast("Ավտոմատացումը անջատված է");
      } else {
        if (S.dirty && !(await saveRule(true))) return renderBuilder(true);
        const out = await api(`/api/bots/rules/${r.id}/activate`, { method: "POST" });
        S.rule = out.rule; S.draft = clone(out.rule); S.errors = {}; S.warnings = out.warnings;
        toast("Ավտոմատացումը միացված է");
      }
      S.dirty = false;
      updateListRow(S.rule);
      renderBuilder();
    } catch (e) {
      if (e.code === "pro_required") proDlg();
      else if (e.status === 422) { S.errors = e.errors; toast(e.message); }
      else toast(e.message);
      renderBuilder();
      const first = $("#bt-main .step.has-err");
      if (first) first.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  function moreMenu(btn) {
    closeMenus();
    const m = document.createElement("div");
    m.className = "bt-menu right"; m.setAttribute("role", "menu");
    m.innerHTML = `<button type="button" role="menuitem" data-m="dup">${svg("copy")}Պատճենել</button>
      <button type="button" role="menuitem" class="danger" data-m="del">${svg("trash")}Ջնջել</button>`;
    btn.parentElement.appendChild(m);
    btn.setAttribute("aria-expanded", "true");
    m.querySelector("button").focus();
    menuKeys(m, btn);
    m.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-m]"); if (!b) return;
      closeMenus();
      if (b.dataset.m === "dup") {
        if (S.dirty && !(await saveRule(true))) return;
        try {
          const r = await api(`/api/bots/rules/${S.rule.id}/duplicate`, { method: "POST" });
          await loadRules(); S.dirty = false; await select(r.id, true, r); toast("Պատճենված է");
        } catch (err) { toast(err.message); }
      } else {
        if (!(await confirmDlg("Ջնջե՞լ ավտոմատացումը", `«${S.rule.name}»-ը կջնջվի։ Սա հետ բերել հնարավոր չէ։`, "Ջնջել", true))) return;
        try {
          await api(`/api/bots/rules/${S.rule.id}`, { method: "DELETE" });
          S.dirty = false; await loadRules(); await select(null, false); toast("Ջնջված է");
        } catch (err) { toast(err.message); }
      }
    });
  }

  // ---------- media ----------
  async function loadMedia() {
    const story = S.draft && S.draft.trigger_type === "story_reply";
    if (!S.draft || S.draft.trigger_type === "dm_keyword") return;
    if (story ? S.stories !== null : S.posts !== null) return;
    try {
      const d = await api(`/api/bots/media?kind=${story ? "stories" : "posts"}&limit=4`);
      if (story) S.stories = d.items; else S.posts = d.items;
    } catch { if (story) S.stories = []; else S.posts = []; }
    if (S.draft) renderBuilder(true);
  }

  function choose(p) {
    S.draft.media = p;
    delete S.errors.media;
    markDirty();
    renderBuilder(true);
  }

  async function allPosts() {
    const d = dialog(`<div class="media-head"><h3>Ընտրիր փոստը</h3><button type="button" class="icon-btn" data-x aria-label="Փակել">${svg("close")}</button></div>
      <div class="media-grid" id="mg"></div><div class="media-more"><button type="button" class="btn" data-more hidden>Ավելին</button></div>`, "bt-dlg bt-media");
    d.querySelector("[data-x]").onclick = () => d.close();
    const grid = d.querySelector("#mg"), more = d.querySelector("[data-more]");
    let cursor = null;
    async function page() {
      more.disabled = true;
      try {
        const r = await api(`/api/bots/media?kind=posts&limit=24${cursor ? "&cursor=" + encodeURIComponent(cursor) : ""}`);
        grid.insertAdjacentHTML("beforeend", r.items.map((p) => pickHtml(p, S.draft.media && S.draft.media.id)).join(""));
        r.items.forEach((p) => (grid.dataset["p" + p.id] = JSON.stringify(p)));
        cursor = r.next_cursor; more.hidden = !cursor;
      } catch (e) { toast(e.message); }
      more.disabled = false;
    }
    more.onclick = page;
    grid.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pick]"); if (!b) return;
      choose(JSON.parse(grid.dataset["p" + b.dataset.pick]));
      d.close();
    });
    page();
  }

  // ---------- preview ----------
  function phone(bar, body) {
    return `<div class="phone" aria-hidden="true"><div class="ph-screen">
      <div class="ph-status"><span>9:41</span><span class="sig"><span class="bars"><i style="height:4px"></i><i style="height:6px"></i><i style="height:8px"></i><i style="height:10px"></i></span><span class="bat"></span></span></div>
      ${bar}<div class="ph-body">${body}</div></div></div>`;
  }
  const phAv = () => `<span class="ph-av"><span>${S.meta.avatar_url ? `<img data-hide-broken src="${esc(S.meta.avatar_url)}" alt="">` : esc(S.meta.username.slice(0, 1).toUpperCase())}</span></span>`;
  const msg = (t, me) => `<div class="ph-msg${me ? " me" : ""}">${esc(t)}</div>`;
  const card = (t, btn) => `<div class="ph-card">${msg(t)}${btn ? `<span class="b">${esc(btn)}</span>` : ""}</div>`;

  function previewTabs() {
    if (S.sel === "ai") return [["dm", "DM"]];
    const t = S.draft.trigger_type;
    if (t === "dm_keyword") return [["dm", "DM"]];
    if (t === "story_reply") return [["post", "Story"], ["dm", "DM"]];
    return [["post", "Փոստ"], ["comments", "Քոմենթներ"], ["dm", "DM"]];
  }

  function previewBody() {
    const user = S.meta.username;
    if (S.sel === "ai") {
      if (!S.meta.ai_available) {
        return phone(`<div class="ph-bar">${phAv()}<span>${esc(user)}</span></div>`,
          '<div class="ph-empty">✦ AI պատասխանները շուտով կհասանելի դառնան</div>');
      }
      const a = S.aiDraft;
      const q = a.faq.find((f) => f.q && f.a);
      const lines = [msg("Բարև, ինչ արժե Reels-ը?", true)];
      lines.push(a.enabled ? msg(a.prices || "Գների մասին կպատասխանեմ շուտով 😊") : '<div class="ph-note">AI պատասխանները անջատված են</div>');
      if (q && a.enabled) lines.push(msg(q.q + "?", true), msg(q.a));
      return phone(`<div class="ph-bar">${phAv()}<span>${esc(user)}</span></div>`, `<div class="ph-note">✦ AI · օրինակ զրույց</div>${lines.join("")}`);
    }
    const d = S.draft, c = d.config;
    const kw = d.match_mode === "keywords" && d.keywords.length ? d.keywords[0] : (d.trigger_type === "dm_keyword" ? "Բարև" : "Վաու 😍");
    if (S.ptab === "post") {
      const m = d.media;
      if (d.trigger_type === "story_reply") {
        return phone("", `<div class="ph-img" style="margin:0 -12px;flex:1;aspect-ratio:auto;border-radius:12px">${m && m.thumb ? `<img data-hide-broken src="${esc(m.thumb)}" alt="">` : (d.media_mode === "any" ? "Ցանկացած story" : "Ընտրիր story")}</div>
          <div class="ph-msg" style="align-self:stretch;max-width:none;background:transparent;border:1px solid #3F3F46">Պատասխանել ${esc(user)}-ին…</div>`);
      }
      const label = d.media_mode === "any" ? "Ցանկացած փոստ" : d.media_mode === "next" ? "Հաջորդ փոստը" : "Ընտրիր փոստը";
      const cover = m && m.thumb ? `<img data-hide-broken src="${esc(m.thumb)}" alt="">` : "";
      const fallback = `<span class="ph-ph">${esc(m ? (m.caption || (m.type === "reels" ? "Reels" : "Փոստ")) : label)}</span>`;
      if (m && m.type === "reels") {
        // like the Reels viewer: the whole 9:16 cover, actions on the right, name + 2 caption lines over it
        return phone("", `<div class="ph-reel">${fallback}${cover}
          <div class="ph-reel-side"><span>♡</span><span>◯</span><span>▷</span></div>
          <div class="ph-reel-cap"><div class="u">${phAv()}<b>${esc(user)}</b></div><div class="t">${esc(m.caption || "")}</div></div></div>`);
      }
      return phone(`<div class="ph-bar">${phAv()}<span>${esc(user)}</span></div>`,
        `<div class="ph-img">${fallback}${cover}</div>
        <div class="ph-icons"><span>♡</span><span>◯</span><span>▷</span></div>
        <div class="ph-cap"><b>${esc(user)}</b> ${esc((m && m.caption) || "")}</div>`);
    }
    if (S.ptab === "comments") {
      const v = (c.comment_reply.variants || []).find((x) => x.trim());
      return phone(`<div class="ph-bar" style="justify-content:center">Քոմենթներ</div>`,
        `<div class="ph-cmt"><span class="a">ա</span><div><b>անուն_ազգանուն</b>${esc(kw)}<small>1 ր · Պատասխանել</small></div></div>
        ${c.comment_reply.enabled && v ? `<div class="ph-cmt reply">${phAv()}<div><b>${esc(user)}</b>${esc(v)}<small>հենց նոր</small></div></div>` : ""}`);
    }
    const out = [];
    if (d.trigger_type === "comment") out.push('<div class="ph-note">Պատասխանել է քո քոմենթին</div>');
    if (d.trigger_type === "dm_keyword") out.push(msg(kw, true));
    if (d.trigger_type === "story_reply") out.push('<div class="ph-note">Պատասխանեց քո story-ին</div>', msg(kw, true));
    const o = c.opening_dm;
    if (o.enabled) {
      out.push(card(o.text || "…", o.button || (d.trigger_type === "dm_keyword" ? "" : "…")));
      if (o.button || d.trigger_type !== "dm_keyword") out.push(msg(o.button || "…", true));
      if (c.follow_gate.enabled) out.push(card(c.follow_gate.text || "…", c.follow_gate.button || "…"), msg(c.follow_gate.button || "…", true));
      if (c.email.enabled) out.push(msg(c.email.question || "…"), msg("anna@mail.com", true));
    }
    const f = c.final_dm;
    out.push(card(f.text || "…", f.url || f.button ? (f.button || "Բացել") : ""));
    return phone(`<div class="ph-bar">${phAv()}<span>${esc(user)}</span></div>`, out.join(""));
  }

  function renderPreview() {
    const outEls = [$("#bt-prev-in"), $("#bt-mprev")].filter(Boolean);
    let html;
    if (!S.sel || (S.sel !== "ai" && !S.draft) || (S.sel === "ai" && !S.aiDraft)) {
      html = phone("", '<div class="ph-empty">Ընտրիր ավտոմատացում, և այստեղ կտեսնես, թե ինչպես է այն երևում Instagram-ում</div>');
    } else {
      const tabs = previewTabs();
      if (!tabs.some(([k]) => k === S.ptab)) S.ptab = tabs[0][0];
      html = previewBody() + (tabs.length > 1 ? `<div class="ph-seg" role="group" aria-label="Նախադիտման տեսակ">${tabs.map(([k, l]) =>
        `<button type="button" data-ptab="${k}" aria-pressed="${S.ptab === k}">${l}</button>`).join("")}</div>` : "");
    }
    outEls.forEach((el) => (el.innerHTML = html));
  }

  // ---------- AI settings ----------
  function renderAi() {
    const a = S.aiDraft, main = $("#bt-main");
    const faq = a.faq.map((f, i) => `<div class="faq-row"><input class="inp" data-ak="faq.${i}.q" value="${esc(f.q)}" placeholder="Հարց" maxlength="200" aria-label="Հարց ${i + 1}">
      <textarea class="ta" style="min-height:44px" data-ak="faq.${i}.a" placeholder="Պատասխան" maxlength="1000" aria-label="Պատասխան ${i + 1}">${esc(f.a)}</textarea>
      <button type="button" class="icon-btn" style="width:44px;height:44px" data-faqdel="${i}" aria-label="Հեռացնել հարց ${i + 1}">${svg("close")}</button></div>`).join("");
    const chk = (v, l) => `<label class="check"><input type="checkbox" data-handoff="${v}" ${a.handoff.includes(v) ? "checked" : ""}>${l}</label>`;
    const rad = (name, v, l) => `<label class="radio"><input type="radio" name="${name}" value="${v}" ${a[name] === v ? "checked" : ""}><span>${l}</span></label>`;
    const t = S.aiTest;
    const off = !S.meta.ai_available; // «Շուտով»: visible, not editable
    main.classList.toggle("show-prev", S.mview === "preview");
    main.innerHTML = `<div class="bt-mtop"><button type="button" class="icon-btn" data-a="back" aria-label="Վերադառնալ ցուցակին">${svg("back")}</button><span class="t">AI պատասխաններ</span></div>
      <div class="bt-mseg" role="group" aria-label="Տեսք"><button type="button" data-mview="edit" aria-pressed="${S.mview === "edit"}">Կարգավորում</button>
        <button type="button" data-mview="preview" aria-pressed="${S.mview === "preview"}">Նախադիտում</button></div>
      <div class="bt-head"><span class="bt-name" style="border:0">✦ AI պատասխաններ</span>
        <label class="bt-onoff">Միացնել AI պատասխանները <button type="button" class="switch" role="switch" data-ai-sw="enabled" aria-checked="${a.enabled && !off}" aria-label="Միացնել AI պատասխանները" ${off ? "disabled" : ""}></button></label>
        <button type="button" class="btn bt-prev-btn" data-a="drawer">${svg("eye")}Նախադիտում</button></div>
      <div class="bt-scroll">
        ${off ? `<div class="ai-soon" role="note"><b>${svg("spark")}AI պատասխանները ժամանակավորապես հասանելի չեն</b>
          <span>Այս հնարավորությունը շուտով կավելացվի։ Կարգավորումները կարող ես տեսնել, բայց դեռ չես կարող փոխել։</span></div>` : ""}
        <fieldset class="ai-fields" ${off ? "disabled" : ""}>
        <p class="hint" style="margin:0">AI-ն պատասխանում է միայն այն նամակներին, որոնք ոչ մի ավտոմատացման չեն համապատասխանում, եթե զրույցում բոտը կանգնեցված չէ, և 24 ժամը բաց է։</p>
        <section class="step"><div class="field"><label for="ai-about">Ինչի մասին է էջդ</label>
          <textarea id="ai-about" class="ta" data-ak="about" maxlength="2000" placeholder="Ով ես, ինչ ես առաջարկում">${esc(a.about)}</textarea></div>
          <div class="field"><label for="ai-prices">Գներ և ծառայություններ</label>
          <textarea id="ai-prices" class="ta" data-ak="prices" maxlength="2000">${esc(a.prices)}</textarea></div></section>
        <section class="step"><span class="flabel">Հաճախակի հարցեր</span>${faq || '<p class="muted" style="margin:0">Դեռ հարցեր չկան</p>'}
          ${a.faq.length < 30 ? '<button type="button" class="link-btn" style="align-self:flex-start;padding:0" data-a="faq-add">+ Ավելացնել</button>' : ""}</section>
        <section class="step"><span class="flabel">Ոճը</span>${rad("tone", "du", "«Դու»-ով")}${rad("tone", "duq", "«Դուք»-ով")}
          <div class="sub-h" style="min-height:44px"><span class="t">Էմոջիներ</span><button type="button" class="switch" role="switch" data-ai-sw="emojis" aria-checked="${a.emojis}" aria-label="Էմոջիներ"></button></div></section>
        <section class="step"><span class="flabel">Երբ փոխանցել ինձ</span><div class="checks">
          ${chk("collab", "Համագործակցության առաջարկներ")}${chk("complaint", "Բողոքներ")}${chk("unsure", "Երբ AI-ն վստահ չէ")}</div></section>
        <section class="step"><span class="flabel">Պատասխանի լեզուն</span>${rad("language_mode", "auto", "Ինչ լեզվով գրեն, այդ լեզվով")}${rad("language_mode", "hy", "Միշտ հայերեն")}</section>
        <section class="step"><label class="flabel" for="ai-try">Փորձել</label>
          <form class="try-row" data-a="try"><input id="ai-try" class="inp" placeholder="Գրիր օրինակ հարց…" maxlength="500"><button class="btn btn-primary" type="submit">Փորձել</button></form>
          ${t ? `<div class="try-out">${t.answer ? `<div>${esc(t.answer)}</div>` : '<div class="handoff">→ Կփոխանցվի քեզ, AI-ն չի պատասխանի</div>'}<span class="hint">${esc(t.note)}</span></div>` : ""}
        </section>
        </fieldset>
      </div><div class="bt-mprev" id="bt-mprev"></div>${saveBarHtml()}`;
    renderPreview();
  }

  async function saveAi() {
    S.saving = true;
    try {
      const out = await api("/api/bots/ai-settings", { method: "PUT", body: S.aiDraft });
      S.ai = out; S.aiDraft = clone(out); S.dirty = false; S.aiEnabled = out.enabled;
      renderList(); renderAi(); toast("Պահպանված է");
    } catch (e) { toast(e.message); }
    S.saving = false;
  }

  // ---------- events ----------
  box.addEventListener("click", async (e) => {
    const t = e.target;
    const pro = t.closest('[data-pro="1"]');
    // free plan: PRO options can't be turned on, but one already on can always be turned off
    if (pro && !S.meta.is_pro && !(pro.matches(".switch") && pro.getAttribute("aria-checked") === "true")) {
      e.preventDefault(); return proDlg();
    }
    const rl = t.closest(".rl"); if (rl) return select(Number(rl.dataset.id), true);
    const f = t.closest("[data-f]"); if (f) { S.filter = f.dataset.f; return renderList(); }
    const tpl = t.closest("[data-tpl]"); if (tpl) return createRule(tpl.dataset.trigger, tpl.dataset.tpl);
    const pt = t.closest("[data-ptab]"); if (pt) { S.ptab = pt.dataset.ptab; return renderPreview(); }
    const mv = t.closest("[data-mview]"); if (mv) { S.mview = mv.dataset.mview; $("#bt-main").classList.toggle("show-prev", S.mview === "preview");
      box.querySelectorAll("[data-mview]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mview === S.mview))); return; }
    const pk = t.closest("[data-pick]"); if (pk && !t.closest("dialog")) {
      const list = (S.draft.trigger_type === "story_reply" ? S.stories : S.posts) || [];
      const p = list.find((x) => x.id === Number(pk.dataset.pick)) || S.draft.media;
      return choose(p);
    }
    const sw = t.closest("[data-sw]");
    if (sw && !sw.disabled) {
      set(S.draft, sw.dataset.sw, !get(S.draft, sw.dataset.sw));
      if (sw.dataset.sw === "config.opening_dm.enabled" && !S.draft.config.opening_dm.enabled) {
        S.draft.config.follow_gate.enabled = false; S.draft.config.email.enabled = false;
      }
      markDirty(); return renderBuilder(true);
    }
    const aisw = t.closest("[data-ai-sw]");
    if (aisw) { S.aiDraft[aisw.dataset.aiSw] = !S.aiDraft[aisw.dataset.aiSw]; markDirty(); return renderAi(); }
    const kd = t.closest("[data-kwdel]"); if (kd) { S.draft.keywords.splice(Number(kd.dataset.kwdel), 1); markDirty(); return renderBuilder(); }
    const ex = t.closest("[data-ex]"); if (ex) { addKeywords(ex.dataset.ex); return; }
    const vd = t.closest("[data-vardel]"); if (vd) { S.draft.config.comment_reply.variants.splice(Number(vd.dataset.vardel), 1); markDirty(); return renderBuilder(); }
    const fd = t.closest("[data-faqdel]"); if (fd) { S.aiDraft.faq.splice(Number(fd.dataset.faqdel), 1); markDirty(); return renderAi(); }
    const a = t.closest("[data-a]"); if (!a) return;
    switch (a.dataset.a) {
      case "new": return newMenu(a);
      case "open-ai": return select("ai", true);
      case "overview": return select(null, true, null, true);
      case "back":
        if (S.sel === null) { box.classList.remove("is-open"); return; } // phone: close the overview
        return select(null, false);
      case "more": return moreMenu(a);
      case "onoff": return toggleActive();
      case "save": return S.sel === "ai" ? saveAi() : saveRule(false);
      case "discard":
        if (S.sel === "ai") { S.aiDraft = clone(S.ai); S.dirty = false; return renderAi(); }
        S.draft = clone(S.rule); S.dirty = false; S.errors = {}; return renderBuilder();
      case "all-posts": return allPosts();
      case "focus-kw": { const i = $("#kw-in"); if (i && t === a) i.focus(); return; }
      case "var-add": S.draft.config.comment_reply.variants.push(""); markDirty(); renderBuilder();
        return $(`[data-k="config.comment_reply.variants.${S.draft.config.comment_reply.variants.length - 1}"]`).focus();
      case "why": S.whyOpen = !S.whyOpen; return renderBuilder(true);
      case "faq-add": S.aiDraft.faq.push({ q: "", a: "" }); markDirty(); renderAi(); return $(`[data-ak="faq.${S.aiDraft.faq.length - 1}.q"]`).focus();
      case "drawer": $("#bt-prev").classList.add("open"); return $("#bt-prev .bt-drawer-close").focus();
      case "drawer-close": return $("#bt-prev").classList.remove("open");
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { const p = $("#bt-prev"); if (p) p.classList.remove("open"); } });

  box.addEventListener("submit", async (e) => {
    if (!e.target.matches('[data-a="try"]')) return;
    e.preventDefault();
    const q = $("#ai-try").value.trim(); if (!q) return;
    if (S.dirty) await saveAi();
    try { S.aiTest = await api("/api/bots/ai-settings/test", { method: "POST", body: { question: q } }); renderAi(); $("#ai-try").value = q; }
    catch (err) { toast(err.message); }
  });

  box.addEventListener("change", (e) => {
    const t = e.target;
    if (S.sel === "ai") {
      if (t.name === "tone" || t.name === "language_mode") { S.aiDraft[t.name] = t.value; markDirty(); }
      if (t.dataset.handoff) {
        const h = new Set(S.aiDraft.handoff);
        t.checked ? h.add(t.dataset.handoff) : h.delete(t.dataset.handoff);
        S.aiDraft.handoff = [...h]; markDirty();
      }
      return;
    }
    if (!S.draft) return;
    if (t.name === "media_mode") {
      if (!S.meta.is_pro && S.draft.trigger_type === "comment" && t.value !== "specific") { t.checked = false; renderBuilder(true); return proDlg(); }
      S.draft.media_mode = t.value; markDirty(); renderBuilder(true);
    }
    if (t.name === "match_mode") { S.draft.match_mode = t.value; delete S.errors.keywords; markDirty(); renderBuilder(true); if (t.value === "keywords") $("#kw-in")?.focus(); }
  });

  function addKeywords(raw) {
    const have = new Set(S.draft.keywords.map((k) => k.toLocaleLowerCase()));
    raw.split(/[,،]/).map((s) => s.trim()).filter(Boolean).forEach((k) => {
      if (!have.has(k.toLocaleLowerCase()) && S.draft.keywords.length < 20) { S.draft.keywords.push(k.slice(0, 50)); have.add(k.toLocaleLowerCase()); }
    });
    delete S.errors.keywords;
    markDirty(); renderBuilder(); $("#kw-in")?.focus();
  }

  box.addEventListener("input", (e) => {
    const t = e.target;
    if (t.id === "kw-in") { if (/[,،]/.test(t.value)) { addKeywords(t.value); } return; }
    if (t.dataset.ak !== undefined) {
      const ks = t.dataset.ak.split(".");
      if (ks[0] === "faq") S.aiDraft.faq[Number(ks[1])][ks[2]] = t.value; else S.aiDraft[ks[0]] = t.value;
      markDirty(); return renderPreview();
    }
    const k = t.dataset.k; if (!k || !S.draft) return;
    if (k.startsWith("config.comment_reply.variants.")) S.draft.config.comment_reply.variants[Number(k.split(".").pop())] = t.value;
    else set(S.draft, k, t.value);
    const c = box.querySelector(`[data-cnt="${k}"]`);
    if (c) { c.textContent = `${t.value.length}/${c.dataset.max}`; c.classList.toggle("over", t.value.length > Number(c.dataset.max)); }
    if (k === "name") { const mt = box.querySelector(".bt-mtop .t"); if (mt) mt.textContent = t.value; }
    markDirty(); renderPreview();
  });
  box.addEventListener("keydown", (e) => {
    const t = e.target;
    if (t.id === "kw-in") {
      if (e.key === "Enter") { e.preventDefault(); if (t.value.trim()) addKeywords(t.value); }
      else if (e.key === "Backspace" && !t.value && S.draft.keywords.length) { S.draft.keywords.pop(); markDirty(); renderBuilder(); $("#kw-in").focus(); }
    }
  });
  box.addEventListener("focusout", (e) => { if (e.target.id === "kw-in" && e.target.value.trim()) addKeywords(e.target.value); });
  // the preview follows the step being edited
  box.addEventListener("focusin", (e) => {
    const step = e.target.closest("[data-preview]");
    if (!step || !S.draft) return;
    const want = step.dataset.preview;
    if (previewTabs().some(([k]) => k === want) && S.ptab !== want) { S.ptab = want; renderPreview(); }
  });

  window.addEventListener("beforeunload", (e) => {
    if (S.dirty && S.draft && S.rule && S.rule.status === "draft") { saveRule(true); return; }
    if (S.dirty) { e.preventDefault(); e.returnValue = ""; }
  });
  window.addEventListener("popstate", () => {
    const u = new URL(location.href);
    if (u.searchParams.get("tab") !== "bots" || !S.inited) return;
    const r = u.searchParams.get("r");
    const sel = r === "ai" ? "ai" : Number(r) || null;
    if (sel !== S.sel) select(sel, false);
  });

  // ---------- public ----------
  async function show() {
    if (S.inited) return;
    S.inited = true;
    shell();
    try {
      S.meta = await api("/api/bots/meta");
      await loadRules();
    } catch (e) {
      $("#bt-main").innerHTML = `<div class="bt-center"><p>${esc(e.message)}</p></div>`;
      return;
    }
    const r = new URL(location.href).searchParams.get("r");
    await select(r === "ai" ? "ai" : Number(r) || null, false);
    if (!S.sel) renderOverview();
  }
  window.Bots = {
    show,
    canLeave: () => canLeave(),
    open: async (id) => { await show(); await select(id, true); },
  };
})();
