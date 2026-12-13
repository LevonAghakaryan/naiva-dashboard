// Creatorly — «Փաթեթ և վճարումներ» (/billing): plans, checkout (→ the bank's page), card change, cancel/resume, history.
// API: /api/billing/* (numbers come raw, formatting is here via window.fmt).
(() => {
  const root = document.getElementById("bl");
  if (!root) return;

  const $ = (sel) => root.querySelector(sel);
  const esc = (s) => fmt.escape(s ?? "");
  const NETWORK = "Կապ չկա սերվերի հետ։ Փորձիր նորից։";

  const RESULTS = {
    paid: ["is-ok", "Վճարումը հաջողվեց, փաթեթը միացված է ✓"],
    card: ["is-ok", "Քարտը փոխված է ✓ Ստուգման գումարը վերադարձվում է քարտին։"],
    failed: ["is-bad", "Վճարումը չհաջողվեց։ Քարտից գումար չի գանձվել։ Փորձիր նորից կամ այլ քարտով։"],
    canceled: ["is-bad", "Վճարումը չեղարկվեց։"],
    pending: ["is-wait", "Վճարումը դեռ մշակվում է։ Մի քանի րոպեից էջը թարմացրու։"],
    unknown: ["is-bad", "Վճարումը չգտնվեց։ Եթե գումարը գանձվել է, գրիր մեզ։"],
  };
  const SUB_STATUS = {
    active: ["is-active", "Ակտիվ"],
    past_due: ["is-warn", "Վճարումը չի անցել"],
    canceled: ["is-off", "Չեղարկված"],
    expired: ["is-off", "Ավարտված"],
  };
  const KIND = { renewal: "ամսական", card_change: "քարտի ստուգում" };
  const PAY_STATUS = { paid: "Վճարված", failed: "Մերժված", canceled: "Չեղարկված", pending: "Սպասման մեջ", refunded: "Վերադարձված" };

  function date(iso) {
    if (!iso) return "";
    return `${fmt.dayMonth(iso)}, ${String(iso).slice(0, 4)}`; // "Դեկտ 11, 2026"
  }

  function showError(text) {
    const box = $("[data-error]");
    box.textContent = text || "";
    box.hidden = !text;
  }

  async function api(method, url, body) {
    let res;
    try {
      res = await fetch(url, {
        method, credentials: "same-origin",
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new Error(NETWORK);
    }
    if (res.status === 401) { location.assign("/login?next=/billing"); throw new Error(""); }
    let data = {};
    try { data = await res.json(); } catch { /* 204 */ }
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Սխալ. փորձիր նորից։");
    return data;
  }

  // ---------- render ----------
  function renderMode(mode) {
    const box = $("[data-mode]");
    const text = {
      fake: "Թեստային ռեժիմ (կեղծ բանկ). իրական գումար չի գանձվում։",
      test: "Բանկի թեստային միջավայր. օգտագործիր բանկի test քարտերը։",
    }[mode];
    box.textContent = text || "";
    box.hidden = !text;
  }

  function renderCurrent(page) {
    const box = $("[data-current]");
    const sub = page.subscription;
    if (!sub) { box.hidden = true; return; }
    const [cls, label] = SUB_STATUS[sub.status] || ["is-off", sub.status];
    const live = sub.status === "active" || sub.status === "past_due";
    let line = "";
    if (sub.status === "active" && sub.cancel_at_period_end) {
      line = `Չեղարկված է։ Փաթեթը կաշխատի մինչև <strong>${date(sub.current_period_end)}</strong>, այլևս գանձում չի լինի։`;
    } else if (sub.status === "active") {
      line = `Հաջորդ գանձումը՝ <strong>${date(sub.current_period_end)}</strong>`
        + (sub.card_mask ? ` · քարտ ${esc(sub.card_mask)}` : "");
    } else if (sub.status === "past_due") {
      line = `Ամսական վճարումը չանցավ (փորձ ${sub.failed_attempts})։ Կրկին կփորձենք՝ <strong>${date(sub.next_retry_at)}</strong>։ `
        + "Ստուգիր, որ քարտում գումար լինի։";
    } else {
      line = `Ավարտվել է՝ ${date(sub.current_period_end)}`;
    }
    let action = "";
    if (live && !sub.cancel_at_period_end) {
      action = (page.available ? '<button class="btn" data-card>Փոխել քարտը</button>' : "")
        + '<button class="btn btn-danger" data-cancel>Չեղարկել բաժանորդագրությունը</button>';
    }
    if (sub.status === "active" && sub.cancel_at_period_end) action = '<button class="btn btn-primary" data-resume>Վերականգնել</button>';
    box.innerHTML = `
      <div class="bl-current-main">
        <div class="bl-current-name">${esc(sub.plan_name)}<span class="bl-status ${cls}">${label}</span></div>
        <div class="bl-current-line">${line}</div>
      </div>
      <div class="bl-current-actions">${action}</div>`;
    box.hidden = false;
  }

  function renderPlans(page) {
    const sub = page.subscription;
    const busy = sub && (sub.status === "active" || sub.status === "past_due");
    const free = `
      <div class="card bl-plan${page.current_plan === "free" ? " is-current" : ""}">
        ${page.current_plan === "free" ? '<span class="bl-plan-tag">Ընթացիկ</span>' : ""}
        <div class="bl-plan-name">Free</div>
        <div class="bl-plan-price">֏0 <small>/ ամիս</small></div>
        <p class="bl-muted">Հիմնական հնարավորությունները</p>
      </div>`;
    const paid = page.plans.map((p) => {
      const current = p.is_current && busy;
      const months = p.period_months === 1 ? "ամիս" : `${p.period_months} ամիս`;
      let btn;
      if (!page.available) btn = '<button class="btn" disabled title="Վճարումները դեռ միացված չեն">Շուտով</button>';
      else if (current && sub.cancel_at_period_end) btn = '<button class="btn btn-primary" data-resume>Վերականգնել</button>';
      else if (current) btn = '<button class="btn" disabled>Ընթացիկ փաթեթ</button>';
      else btn = `<button class="btn btn-primary" data-buy="${esc(p.code)}">${busy ? "Անցնել" : "Ընտրել"} ${esc(p.name)}</button>`;
      return `
        <div class="card bl-plan${current ? " is-current" : ""}">
          ${current ? '<span class="bl-plan-tag">Ընթացիկ</span>' : ""}
          <div class="bl-plan-name">${esc(p.name)}</div>
          <div class="bl-plan-price">${fmt.amd(p.price_amd)} <small>/ ${months}</small></div>
          ${p.features?.length ? `<ul class="bl-features">${p.features.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
          ${btn}
        </div>`;
    }).join("");
    $("[data-plans]").innerHTML = free + paid;
  }

  function renderHistory(page) {
    const box = $("[data-history]");
    if (!page.payments.length) { box.innerHTML = '<p class="bl-muted">Վճարումներ դեռ չկան։</p>'; return; }
    box.innerHTML = `
      <table class="bl-table">
        <thead><tr><th>Ամսաթիվ</th><th>Փաթեթ</th><th>Քարտ</th><th class="num">Գումար</th><th>Կարգավիճակ</th></tr></thead>
        <tbody>${page.payments.map((p) => `
          <tr>
            <td>${date(p.paid_at || p.created_at)}</td>
            <td>${esc(p.plan_name)}${KIND[p.kind] ? ` <span class="bl-muted">· ${KIND[p.kind]}</span>` : ""}</td>
            <td>${esc(p.card_mask || "—")}</td>
            <td class="num">${fmt.amd(p.amount)}</td>
            <td><span class="bl-pay is-${p.status}">${PAY_STATUS[p.status] || p.status}</span>
              ${p.error && p.status !== "paid" ? `<span class="bl-err">${esc(p.error)}</span>` : ""}</td>
          </tr>`).join("")}
        </tbody>
      </table>`;
  }

  // ---------- consent dialog (before the bank's page) ----------
  const dialog = $("[data-confirm]");
  const consent = dialog.querySelector("[data-consent]");
  const payBtn = dialog.querySelector("[data-confirm-pay]");
  let plans = [];
  let current = null; // page.subscription
  let checkAmount = 10;
  let chosen = null; // a plan, or "card" for «Փոխել քարտը»

  function dialogError(text) {
    const box = dialog.querySelector("[data-confirm-error]");
    box.textContent = text || "";
    box.hidden = !text;
  }

  function openConfirm(code) {
    chosen = plans.find((p) => p.code === code);
    if (!chosen) return;
    const months = chosen.period_months === 1 ? "ամիս" : `${chosen.period_months} ամիս`;
    dialog.querySelector("[data-confirm-title]").textContent = `${chosen.name} փաթեթ`;
    dialog.querySelector("[data-confirm-price]").innerHTML = `${fmt.amd(chosen.price_amd)} <small>/ ${months}, ավտոմատ</small>`;
    dialog.querySelector("[data-consent-text]").textContent = chosen.consent_text;
    payBtn.textContent = "Անցնել վճարման";
    showDialog();
  }

  function openCardChange() {
    if (!current?.card_consent_text) return;
    chosen = "card";
    dialog.querySelector("[data-confirm-title]").textContent = "Փոխել քարտը";
    dialog.querySelector("[data-confirm-price]").innerHTML =
      `${fmt.amd(checkAmount)} <small>ստուգում, անմիջապես կվերադարձվի</small>`;
    dialog.querySelector("[data-consent-text]").textContent = current.card_consent_text;
    payBtn.textContent = "Անցնել բանկի էջ";
    showDialog();
  }

  function showDialog() {
    consent.checked = false;
    payBtn.disabled = true;
    dialogError("");
    dialog.showModal();
  }

  consent.addEventListener("change", () => { payBtn.disabled = !consent.checked; });
  dialog.querySelector("[data-confirm-close]").addEventListener("click", () => dialog.close());
  payBtn.addEventListener("click", async () => {
    if (!chosen || !consent.checked) return;
    payBtn.disabled = true;
    dialogError("");
    try {
      const { redirect_url } = chosen === "card"
        ? await api("POST", "/api/billing/card", { accept_recurring: true })
        : await api("POST", "/api/billing/checkout", { plan_code: chosen.code, accept_recurring: true });
      location.assign(redirect_url); // the bank's card page
    } catch (e) {
      if (e.message) dialogError(e.message);
      payBtn.disabled = !consent.checked;
    }
  });

  async function load() {
    try {
      const page = await api("GET", "/api/billing/page");
      plans = page.plans;
      current = page.subscription;
      checkAmount = page.card_check_amount;
      renderMode(page.mode);
      renderCurrent(page);
      renderPlans(page);
      renderHistory(page);
    } catch (e) {
      if (e.message) showError(e.message);
    }
  }

  // ---------- actions ----------
  root.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-buy], [data-card], [data-cancel], [data-resume]");
    if (!btn) return;
    showError("");
    if (btn.dataset.buy) { openConfirm(btn.dataset.buy); return; }
    if (btn.hasAttribute("data-card")) { openCardChange(); return; }
    btn.disabled = true;
    try {
      if (btn.hasAttribute("data-cancel")) {
        if (!confirm("Չեղարկե՞լ բաժանորդագրությունը։ Փաթեթը կաշխատի մինչև վճարված ժամկետի ավարտը, հետո այլևս գանձում չի լինի։")) return;
        await api("POST", "/api/billing/cancel");
      } else {
        await api("POST", "/api/billing/resume");
      }
      await load();
    } catch (e) {
      if (e.message) showError(e.message);
    } finally {
      btn.disabled = false;
    }
  });

  // ?result= after the bank's page
  const result = new URLSearchParams(location.search).get("result");
  if (result && RESULTS[result]) {
    const box = $("[data-result]");
    box.className = `bl-result ${RESULTS[result][0]}`;
    box.textContent = RESULTS[result][1];
    box.hidden = false;
    history.replaceState(null, "", "/billing");
  }

  load();
})();
