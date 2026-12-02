/* «Ֆինանսներ» modal of an inbox chat: the contact's income / expense / pending, and the same add & edit
   form as the finance page. Everything goes through /api/finance/*, so it shows up in /finance too
   (linked to the contact). Usage: ChatFinance.open({id, name, username}, {toast}). */
(function () {
  const esc = fmt.escape;
  const UNDO_MS = 6000;
  const WEEKDAYS = ["Երկ", "Երք", "Չրք", "Հնգ", "Ուրբ", "Շբթ", "Կիր"];
  const MONTHS_FULL = ["Հունվար", "Փետրվար", "Մարտ", "Ապրիլ", "Մայիս", "Հունիս", "Հուլիս", "Օգոստոս",
    "Սեպտեմբեր", "Հոկտեմբեր", "Նոյեմբեր", "Դեկտեմբեր"];
  const ICON = {
    in: '<path d="M17 7 7 17M7 9v8h8"/>',
    out: '<path d="M7 17 17 7M9 7h8v8"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    check: '<path d="m5 12 5 5 9-10"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    left: '<path d="m15 6-6 6 6 6"/>',
    right: '<path d="m9 6 6 6-6 6"/>',
    back: '<path d="M15 18l-6-6 6-6"/>',
    ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  };
  const svg = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
  const signedMoney = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + fmt.amd(Math.abs(n));
  const typeOf = (amount) => (amount > 0 ? "income" : "expense");
  const monthOf = (iso) => iso.slice(0, 7);
  function isoAdd(iso, days) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
  }
  function shiftMonth(ym, n) {
    const [y, m] = ym.split("-").map(Number);
    const idx = y * 12 + (m - 1) + n;
    return `${Math.floor(idx / 12)}-${String((idx % 12) + 1).padStart(2, "0")}`;
  }

  async function api(method, url, body) {
    const res = await fetch(url, {
      method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    if (res.status === 204) return null;
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof json.detail === "string" ? json.detail : "Սխալ տեղի ունեցավ։ Փորձիր նորից։");
    return json;
  }

  // ---------- state ----------
  const st = {
    contact: null, data: null, error: "", view: "list", undo: null, opts: {}, opener: null,
    // the form, like finance.js `add`
    f: { type: "income", cat: null, day: "today", status: "done", calOpen: false, calMonth: null,
      newCat: null, error: "", edit: null, busy: false },
  };

  const root = document.createElement("div");
  root.className = "cf-backdrop";
  root.hidden = true;
  root.innerHTML = '<div class="cf" role="dialog" aria-modal="true" aria-labelledby="cf-title"></div>';
  document.body.appendChild(root);
  const box = root.firstElementChild;
  const $ = (s) => box.querySelector(s);

  // ---------- open / close / load ----------
  async function open(contact, opts = {}) {
    Object.assign(st, { contact, data: null, error: "", view: "list", opts, opener: document.activeElement });
    clearUndo();
    root.hidden = false;
    document.body.classList.add("cf-open");
    render();
    await load();
    $(".cf-close")?.focus();
  }

  function close() {
    root.hidden = true;
    document.body.classList.remove("cf-open");
    clearUndo();
    if (st.opener && st.opener.isConnected) st.opener.focus();
  }

  async function load() {
    try {
      st.data = await api("GET", `/api/finance/contacts/${st.contact.id}`);
      st.error = "";
    } catch (e) { st.error = e.message; }
    render();
  }

  const cats = () => (st.data ? st.data.categories : []);
  const firstCat = (type) => (cats().find((c) => c.type === type) || {}).id ?? null;
  const today = () => st.data.today;
  const name = () => (st.data ? st.data.contact.name : st.contact.name);

  // ---------- render ----------
  function render() {
    if (st.view === "form" && st.data) { renderForm(); return; }
    const c = st.contact;
    const sub = c.username ? `@${c.username}` : "";
    let body;
    if (st.error) body = `<p class="cf-error" role="alert">${esc(st.error)}</p>`;
    else if (!st.data) body = '<div class="cf-loading"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div>';
    else body = listBody();
    box.innerHTML = `<header class="cf-head">
        <div class="cf-head-main"><h2 id="cf-title">Ֆինանսներ</h2><p class="cf-sub ell">${esc(c.name)}${sub ? ` · ${esc(sub)}` : ""}</p></div>
        <button type="button" class="icon-btn cf-close" data-cf="close" aria-label="Փակել">${svg("x")}</button>
      </header>
      <div class="cf-body">${body}</div>
      ${st.data ? `<footer class="cf-foot">
        <a class="cf-link" href="/finance">${svg("ext")}Բացել Ֆինանսներում</a>
        <span class="cf-foot-btns">
          <button type="button" class="btn cf-add-exp" data-cf="new" data-type="expense">− Ծախս</button>
          <button type="button" class="btn cf-add-inc" data-cf="new" data-type="income">+ Եկամուտ</button>
        </span></footer>` : ""}`;
  }

  function listBody() {
    const d = st.data;
    const t = d.totals;
    let html = `<div class="cf-tiles">
      <div class="cf-tile in"><span>Ստացված</span><b>${fmt.amd(t.income)}</b></div>
      <div class="cf-tile wait"><span>Սպասվող</span><b>${fmt.amd(t.pending_income)}</b>${t.pending_expense
        ? `<small>Ծախս՝ ${fmt.amd(-t.pending_expense)}</small>` : ""}</div>
      <div class="cf-tile out"><span>Ծախսված</span><b>${fmt.amd(t.expense)}</b></div></div>`;

    if (st.undo) {
      html += `<div class="cf-undo" role="status"><span>«${esc(st.undo.item.title)}»-ը ${st.undo.verb}</span>
        <button type="button" data-cf="undo">Հետ բերել</button></div>`;
    }
    if (d.pending.length) {
      html += `<section class="cf-sec"><h3>${svg("clock")}Սպասվող <span class="cf-count">${d.pending.length}</span></h3>
        <ul class="cf-pd-list">${d.pending.map(pendingRow).join("")}</ul>`;
      html += '<p class="cf-hint">✓ — կատարվել է, ✕ — չեղարկել</p></section>';
    }

    html += '<section class="cf-sec"><h3>Պատմություն</h3>';
    html += d.transactions.length
      ? `<ul class="cf-tx-list">${d.transactions.map(txRow).join("")}</ul>`
      : `<p class="cf-empty">${d.pending.length ? "Կատարված գործարք դեռ չկա" : "Այս զրուցակցի հետ դեռ գործարք չկա։<br>Ավելացրու եկամուտ կամ ծախս՝ այն կերևա նաև Ֆինանսներում։"}</p>`;
    return html + "</section>";
  }

  function txRow(t) {
    const inc = t.amount > 0;
    return `<li><button type="button" class="cf-tx ${inc ? "in" : "out"}" data-cf="edit" data-id="${t.id}"
      aria-label="Խմբագրել՝ ${esc(t.title)}, ${signedMoney(t.amount)}">
      <span class="cf-ico">${svg(inc ? "in" : "out")}</span>
      <span class="cf-main"><span class="cf-title ell">${esc(t.title)}</span><span class="cf-meta ell">${esc(t.category)} · ${fmt.dayMonth(t.date)}</span></span>
      <span class="cf-amt">${signedMoney(t.amount)}</span></button></li>`;
  }

  function pendingRow(t) {
    const inc = t.amount > 0;
    return `<li class="cf-pd ${inc ? "in" : "out"}">
      <button type="button" class="cf-pd-edit" data-cf="edit" data-id="${t.id}" aria-label="Խմբագրել՝ ${esc(t.title)}, ${signedMoney(t.amount)}">
        <span class="cf-ico">${svg("clock")}</span>
        <span class="cf-main"><span class="cf-title ell">${esc(t.title)}</span>
          <span class="cf-meta ell">${inc ? "Եկամուտ" : "Ծախս"} · ${fmt.dayMonth(t.date)}</span></span>
        <span class="cf-amt">${signedMoney(t.amount)}</span></button>
      <button type="button" class="cf-pd-x" data-cf="cancel" data-id="${t.id}" aria-label="Չեղարկել՝ ${esc(t.title)}">${svg("x")}</button>
      <button type="button" class="cf-pd-ok" data-cf="confirm" data-id="${t.id}" aria-label="Հաստատել՝ ${esc(t.title)}">${svg("check")}</button></li>`;
  }

  // ---------- form ----------
  function openForm(type, tx = null) {
    const f = st.f;
    Object.assign(f, { type, cat: firstCat(type), day: "today", status: "done", calOpen: false,
      calMonth: monthOf(today()), newCat: null, error: "", edit: tx, busy: false });
    let title = "";
    let amount = "";
    if (tx) {
      const day = tx.date === today() ? "today" : tx.date === isoAdd(today(), -1) ? "yesterday" : tx.date;
      Object.assign(f, { type: typeOf(tx.amount), cat: tx.category_id, day, status: tx.status, calMonth: monthOf(tx.date) });
      // An empty description is stored as the category name (finance) or the contact name (here).
      title = tx.title === tx.category || tx.title === name() ? "" : tx.title;
      amount = Math.abs(tx.amount).toLocaleString("en-US");
    }
    st.view = "form";
    renderForm();
    $("#cf-amount").value = amount;
    $("#cf-note").value = title;
    $("#cf-amount").focus();
  }

  function formDate() {
    const f = st.f;
    if (f.day === "today") return today();
    if (f.day === "yesterday") return isoAdd(today(), -1);
    return f.day;
  }

  /** Re-render the form but keep what was typed. */
  function rerenderForm() {
    const amount = $("#cf-amount")?.value ?? "";
    const note = $("#cf-note")?.value ?? "";
    const ncName = $("[data-cf-nc] input")?.value;
    if (st.f.newCat && ncName !== undefined) st.f.newCat.name = ncName;
    renderForm();
    $("#cf-amount").value = amount;
    $("#cf-note").value = note;
  }

  function renderForm() {
    const f = st.f;
    const editing = !!f.edit;
    const heading = editing ? (f.type === "income" ? "Խմբագրել եկամուտը" : "Խմբագրել ծախսը")
      : (f.type === "income" ? "Նոր եկամուտ" : "Նոր ծախս");
    const isOther = !["today", "yesterday"].includes(f.day);
    const chips = cats().filter((c) => c.type === f.type).map((c) =>
      `<button type="button" class="cf-chip${f.cat === c.id ? " is-on " + f.type : ""}" data-cf="cat" data-id="${c.id}"
        aria-pressed="${f.cat === c.id}">${esc(c.name)}</button>`).join("") +
      (f.newCat ? newCatHtml() : '<button type="button" class="cf-chip cf-chip-add" data-cf="newcat">+ Նոր կատեգորիա</button>');

    box.innerHTML = `<header class="cf-head">
        <button type="button" class="icon-btn" data-cf="back" aria-label="Վերադառնալ">${svg("back")}</button>
        <div class="cf-head-main"><h2 id="cf-title">${heading}</h2><p class="cf-sub ell">${esc(name())}</p></div>
        <button type="button" class="icon-btn cf-close" data-cf="close" aria-label="Փակել">${svg("x")}</button>
      </header>
      <form class="cf-body cf-form ${f.type === "income" ? "is-income" : "is-expense"}" id="cf-form" novalidate>
        <div class="cf-seg-type" role="group" aria-label="Տեսակ">
          <button type="button" data-cf="type" data-type="income" aria-pressed="${f.type === "income"}">+ Եկամուտ</button>
          <button type="button" data-cf="type" data-type="expense" aria-pressed="${f.type === "expense"}">− Ծախս</button>
        </div>
        <div class="cf-grid">
          <label class="cf-field"><span>Գումար, ֏</span>
            <input id="cf-amount" class="cf-amount" type="text" inputmode="numeric" placeholder="0" autocomplete="off"></label>
          <label class="cf-field"><span>Նկարագրություն</span>
            <input id="cf-note" type="text" maxlength="255" placeholder="${esc(name())}" autocomplete="off"></label>
        </div>
        <div class="cf-field"><span>Կատեգորիա</span><div class="cf-chips">${chips}</div></div>
        <div class="cf-grid">
          <div class="cf-field"><span>Օր</span>
            <div class="cf-seg" role="group" aria-label="Օր">
              <button type="button" data-cf="day" data-day="today" aria-pressed="${f.day === "today"}">Այսօր</button>
              <button type="button" data-cf="day" data-day="yesterday" aria-pressed="${f.day === "yesterday"}">Երեկ</button>
              <button type="button" data-cf="day" data-day="other" aria-pressed="${isOther}" aria-expanded="${f.calOpen}">${
                isOther ? fmt.dayMonth(f.day) : "Այլ օր"} ${svg("down")}</button>
            </div>
            ${f.calOpen ? miniCal() : ""}
          </div>
          <div class="cf-field"><span>Կարգավիճակ</span>
            <div class="cf-seg" role="group" aria-label="Կարգավիճակ">
              <button type="button" data-cf="status" data-status="done" aria-pressed="${f.status === "done"}">Կատարված</button>
              <button type="button" data-cf="status" data-status="pending" class="is-pending" aria-pressed="${f.status === "pending"}">Սպասվող</button>
            </div>
          </div>
        </div>
        <p class="cf-error" role="alert"${f.error ? "" : " hidden"}>${esc(f.error)}</p>
        <div class="cf-actions">
          ${editing ? '<button type="button" class="btn btn-danger cf-del" data-cf="delete">Ջնջել</button>' : ""}
          <button type="button" class="btn" data-cf="back">Չեղարկել</button>
          <button type="submit" class="btn btn-primary"${f.busy ? " disabled" : ""}>${editing ? "Պահպանել" : "Ավելացնել"}</button>
        </div>
      </form>`;
  }

  function newCatHtml() {
    const nc = st.f.newCat;
    return `<span class="cf-nc" data-cf-nc>
      <input type="text" maxlength="80" placeholder="Նոր կատեգորիայի անուն" aria-label="Նոր կատեգորիայի անուն" value="${esc(nc.name || "")}">
      <button type="button" class="btn btn-sm btn-primary" data-cf="nc-save">Ավելացնել</button>
      <button type="button" class="icon-btn" data-cf="nc-cancel" aria-label="Փակել">${svg("x")}</button>
      ${nc.error ? `<span class="cf-nc-err" role="alert">${esc(nc.error)}</span>` : ""}</span>`;
  }

  function miniCal() {
    const ym = st.f.calMonth;
    const [y, m] = ym.split("-").map(Number);
    const days = new Date(y, m, 0).getDate();
    const offset = (new Date(y, m - 1, 1).getDay() + 6) % 7;
    const picked = formDate();
    let html = `<div class="cf-cal"><div class="cf-cal-head">
      <button type="button" class="icon-btn" data-cf="mc" data-n="-1" aria-label="Նախորդ ամիս">${svg("left")}</button>
      <b>${MONTHS_FULL[m - 1]} ${y}</b>
      <button type="button" class="icon-btn" data-cf="mc" data-n="1" aria-label="Հաջորդ ամիս">${svg("right")}</button></div>
      <div class="cf-cal-grid">${WEEKDAYS.map((w) => `<span class="cf-wd" aria-hidden="true">${w}</span>`).join("")}${"<span></span>".repeat(offset)}`;
    for (let d = 1; d <= days; d++) {
      const iso = `${ym}-${String(d).padStart(2, "0")}`;
      html += `<button type="button" class="cf-day${iso === picked ? " is-on" : ""}${iso === today() ? " is-today" : ""}"
        data-cf="pick" data-iso="${iso}" aria-label="${fmt.dayMonth(iso)}" aria-pressed="${iso === picked}">${d}</button>`;
    }
    return html + "</div></div>";
  }

  async function save() {
    const f = st.f;
    const digits = $("#cf-amount").value.replace(/\D/g, "").replace(/^0+/, "").slice(0, 12);
    if (!digits) { f.error = "Նախ գրիր գումարը"; rerenderForm(); $("#cf-amount").focus(); return; }
    const body = {
      type: f.type, amount: Number(digits), date: formDate(), title: $("#cf-note").value.trim() || name(),
      category_id: f.cat, status: f.status, contact_id: st.contact.id,
    };
    f.busy = true; f.error = ""; rerenderForm();
    try {
      if (f.edit) await api("PUT", `/api/finance/transactions/${f.edit.id}`, body);
      else await api("POST", "/api/finance/transactions", body);
    } catch (e) {
      f.busy = false; f.error = e.message; rerenderForm(); return;
    }
    const what = f.edit ? "Գործարքը թարմացվեց"
      : `${f.status === "pending" ? (f.type === "income" ? "Սպասվող եկամուտն" : "Սպասվող ծախսն")
        : (f.type === "income" ? "Եկամուտն" : "Ծախսն")} ավելացվեց Ֆինանսներում · ${fmt.amd(body.amount)}`;
    st.view = "list";
    await load();
    notify(what);
    $(".cf-close")?.focus();
  }

  async function saveCategory() {
    const f = st.f;
    const input = $("[data-cf-nc] input");
    const nm = (input ? input.value : "").trim();
    if (!nm) { f.newCat = { name: "", error: "Գրիր անունը" }; rerenderForm(); $("[data-cf-nc] input")?.focus(); return; }
    try {
      const cat = await api("POST", "/api/finance/categories", { name: nm, type: f.type });
      st.data.categories.push(cat);
      f.newCat = null; f.cat = cat.id;
      rerenderForm();
    } catch (e) {
      f.newCat = { name: nm, error: e.message }; rerenderForm(); $("[data-cf-nc] input")?.focus();
    }
  }

  // ---------- pending ✓ / ✕, delete, undo ----------
  const findTx = (id) => st.data.transactions.find((t) => t.id === id) || st.data.pending.find((t) => t.id === id);

  async function confirmTx(id) {
    try {
      await api("POST", `/api/finance/transactions/${id}/confirm`);
      await load();
      notify("Նշվեց որպես կատարված");
    } catch (e) { notify(e.message); render(); }
  }

  /** ✕ on a pending row, or «Ջնջել» in the form: delete, then 6 s «Հետ բերել» (re-created with the same data). */
  async function removeTx(id, verb) {
    const item = findTx(id);
    if (!item) return;
    try {
      await api("DELETE", `/api/finance/transactions/${id}`);
    } catch (e) {
      if (st.view === "form") { st.f.error = e.message; rerenderForm(); } else notify(e.message);
      return;
    }
    clearUndo();
    st.undo = { item, verb, timer: setTimeout(() => { st.undo = null; if (st.view === "list") render(); }, UNDO_MS) };
    st.view = "list";
    await load();
    $(".cf-undo button")?.focus();
  }

  async function undo() {
    if (!st.undo) return;
    const { item } = st.undo;
    clearUndo();
    try {
      await api("POST", "/api/finance/transactions", {
        type: typeOf(item.amount), amount: Math.abs(item.amount), date: item.date, title: item.title,
        category_id: item.category_id, status: item.status, contact_id: st.contact.id,
      });
    } catch (e) { notify(e.message); }
    await load();
  }

  function clearUndo() {
    if (st.undo) clearTimeout(st.undo.timer);
    st.undo = null;
  }

  function notify(text) {
    if (st.opts.toast) st.opts.toast(text);
  }

  // ---------- events ----------
  root.addEventListener("click", async (e) => {
    if (e.target === root) { close(); return; }
    const b = e.target.closest("[data-cf]");
    if (!b) return;
    const d = b.dataset;
    const f = st.f;
    switch (d.cf) {
      case "close": return close();
      case "back": st.view = "list"; render(); $(".cf-close")?.focus(); return;
      case "new": return openForm(d.type);
      case "edit": { const tx = findTx(Number(d.id)); if (tx) openForm(typeOf(tx.amount), tx); return; }
      case "confirm": b.disabled = true; return confirmTx(Number(d.id));
      case "cancel": b.disabled = true; return removeTx(Number(d.id), "չեղարկվեց");
      case "undo": return undo();
      case "delete": b.disabled = true; return removeTx(f.edit.id, "ջնջվեց");
      case "type":
        if (f.type !== d.type) { f.type = d.type; f.cat = firstCat(f.type); f.newCat = null; }
        f.error = ""; return rerenderForm();
      case "cat": f.cat = Number(d.id); return rerenderForm();
      case "newcat": f.newCat = { name: "", error: "" }; rerenderForm(); $("[data-cf-nc] input")?.focus(); return;
      case "nc-cancel": f.newCat = null; return rerenderForm();
      case "nc-save": return saveCategory();
      case "day":
        if (d.day === "other") { f.calOpen = !f.calOpen; f.calMonth = monthOf(formDate()); } else { f.day = d.day; f.calOpen = false; }
        return rerenderForm();
      case "mc": f.calMonth = shiftMonth(f.calMonth, Number(d.n)); return rerenderForm();
      case "pick": f.day = d.iso; f.calOpen = false; return rerenderForm();
      case "status": f.status = d.status; return rerenderForm();
    }
  });

  root.addEventListener("submit", (e) => { e.preventDefault(); if (!st.f.busy) save(); });

  root.addEventListener("input", (e) => {
    if (e.target.id !== "cf-amount") return;
    const digits = e.target.value.replace(/\D/g, "").replace(/^0+/, "").slice(0, 12);
    e.target.value = digits ? Number(digits).toLocaleString("en-US") : "";
    if (st.f.error) { st.f.error = ""; const p = $(".cf-error"); if (p) p.hidden = true; }
  });

  root.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.closest("[data-cf-nc]")) { e.preventDefault(); saveCategory(); return; }
    if (e.key === "Escape") {
      e.stopPropagation();
      if (st.view === "form") { st.view = "list"; render(); $(".cf-close")?.focus(); } else close();
      return;
    }
    if (e.key === "Tab") { // keep focus inside the dialog
      const els = [...box.querySelectorAll("button:not([disabled]), input, a[href]")].filter((x) => x.offsetParent !== null);
      if (!els.length) return;
      const first = els[0];
      const last = els[els.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  });

  window.ChatFinance = { open, close };
})();
