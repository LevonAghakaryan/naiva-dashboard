// Creatorly — «Հաշիվ ու անվտանգություն» (/account): 2FA setup/disable, password, logout.
// Auth is the httpOnly cookie; JSON endpoints: /auth/2fa/* (setup, confirm), /auth/web/* (the rest).
(() => {
  const root = document.getElementById("ac");
  if (!root) return;

  const NETWORK = "Կապ չկա սերվերի հետ։ Փորձիր նորից։";

  async function post(url, data) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(data || {}),
    });
    if (res.status === 401 && !url.includes("/disable") && !url.includes("/password") && !url.includes("/confirm") && !url.includes("/passkeys")) {
      location.assign("/login?next=/account"); // session expired
    }
    let json = {};
    try { json = await res.json(); } catch { /* empty */ }
    return { status: res.status, ok: res.ok, data: json };
  }

  const errBox = (card) => card.querySelector(".ac-err");
  function showError(card, text) {
    const box = errBox(card);
    box.textContent = text || "";
    box.hidden = !text;
  }
  async function withBusy(btn, fn) {
    btn.disabled = true;
    try { await fn(); } finally { btn.disabled = false; }
  }
  async function copy(text, btn) {
    try {
      await navigator.clipboard.writeText(text);
      const old = btn.textContent;
      btn.textContent = "Պատճենված է ✓";
      setTimeout(() => { btn.textContent = old; }, 1600);
    } catch { /* clipboard blocked: the text is visible anyway */ }
  }

  // ---------- 2FA ----------
  const tfa = document.getElementById("tfa");
  const panels = Object.fromEntries([...tfa.querySelectorAll("[data-panel]")].map((p) => [p.dataset.panel, p]));
  const show = (name) => {
    Object.entries(panels).forEach(([k, p]) => { p.hidden = k !== name; });
    showError(tfa, "");
  };
  const badge = document.querySelector("[data-tfa-badge]");
  const setEnabled = (on) => {
    root.dataset.totp = on ? "on" : "off";
    badge.textContent = on ? "Պաշտպանված է 2FA-ով" : "2FA-ն միացված չէ";
    badge.className = "ac-badge " + (on ? "is-on" : "is-warn");
    const pwCode = document.querySelector("[data-pw-code]");  // absent for Google-only users
    if (pwCode) pwCode.hidden = !on;
  };

  async function startSetup(btn) {
    await withBusy(btn, async () => {
      try {
        const r = await post("/auth/2fa/setup");
        if (!r.ok) return showError(tfa, r.status === 400 ? "2FA-ն արդեն միացված է։" : "Չհաջողվեց սկսել։ Փորձիր նորից։");
        tfa.querySelector("[data-tfa-qr]").src = "data:image/png;base64," + r.data.qr_png_base64;
        tfa.querySelector("[data-tfa-secret]").textContent = r.data.secret.replace(/(.{4})/g, "$1 ").trim();
        tfa.querySelector("[data-tfa-secret]").dataset.raw = r.data.secret;
        show("setup");
        tfa.querySelector("[data-tfa-confirm]").code.focus();
      } catch { showError(tfa, NETWORK); }
    });
  }
  const startBtn = tfa.querySelector("[data-tfa-start]");
  startBtn.addEventListener("click", () => startSetup(startBtn));
  tfa.querySelector("[data-copy-secret]").addEventListener("click", (e) =>
    copy(tfa.querySelector("[data-tfa-secret]").dataset.raw || "", e.currentTarget));
  tfa.querySelector("[data-tfa-cancel]").addEventListener("click", () => show("off"));

  const confirmForm = tfa.querySelector("[data-tfa-confirm]");
  confirmForm.code.addEventListener("input", () => {
    confirmForm.code.value = confirmForm.code.value.replace(/\D/g, "").slice(0, 6);
  });
  let backupCodes = [];
  confirmForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = confirmForm.code.value;
    if (code.length !== 6) return showError(tfa, "Կոդը 6 թիվ է։");
    await withBusy(confirmForm.querySelector("[type=submit]"), async () => {
      try {
        const r = await post("/auth/2fa/confirm", { code });
        if (!r.ok) {
          confirmForm.code.value = "";
          return showError(tfa, "Կոդը սխալ է։ Ստուգիր, որ հեռախոսի ժամը ճիշտ է, և գրիր նոր կոդը։");
        }
        backupCodes = r.data.backup_codes;
        tfa.querySelector("[data-tfa-codes]").replaceChildren(...backupCodes.map((c) => {
          const li = document.createElement("li");
          li.textContent = c;
          return li;
        }));
        confirmForm.reset();
        setEnabled(true);
        show("codes");
      } catch { showError(tfa, NETWORK); }
    });
  });
  tfa.querySelector("[data-codes-copy]").addEventListener("click", (e) => copy(backupCodes.join("\n"), e.currentTarget));
  tfa.querySelector("[data-codes-download]").addEventListener("click", () => {
    const text = "Creatorly — 2FA backup codes (each works once)\n\n" + backupCodes.join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = "creatorly-backup-codes.txt";
    a.click();
    URL.revokeObjectURL(a.href);
  });
  tfa.querySelector("[data-codes-done]").addEventListener("click", () => {
    backupCodes = [];
    tfa.querySelector("[data-tfa-codes]").replaceChildren();
    show("on");
  });

  const disableForm = tfa.querySelector("[data-tfa-disable]");
  const disableOpen = tfa.querySelector("[data-tfa-disable-open]");
  disableOpen.addEventListener("click", () => {
    disableOpen.hidden = true;
    disableForm.hidden = false;
    disableForm.password.focus();
  });
  tfa.querySelector("[data-tfa-disable-cancel]").addEventListener("click", () => {
    disableForm.reset();
    disableForm.hidden = true;
    disableOpen.hidden = false;
    showError(tfa, "");
  });
  disableForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = disableForm.password.value;
    const code = disableForm.code.value.trim();
    if (!password || code.length < 6) return showError(tfa, "Լրացրու գաղտնաբառը և կոդը։");
    await withBusy(disableForm.querySelector("[type=submit]"), async () => {
      try {
        const r = await post("/auth/web/2fa/disable", { password, code });
        if (!r.ok) return showError(tfa, "Գաղտնաբառը կամ կոդը սխալ է։");
        disableForm.reset();
        disableForm.hidden = true;
        disableOpen.hidden = false;
        setEnabled(false);
        show("off");
      } catch { showError(tfa, NETWORK); }
    });
  });

  // From the register page: /account?setup=2fa starts the setup right away
  if (new URLSearchParams(location.search).get("setup") === "2fa" && root.dataset.totp === "off") {
    history.replaceState(null, "", "/account");
    startSetup(startBtn);
    tfa.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---------- password ----------
  const pwForm = document.querySelector("[data-pw-form]");  // absent for Google-only users
  const pwCard = pwForm?.closest(".ac-card");
  const pwOk = pwCard?.querySelector("[data-pw-ok]");
  pwForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    pwOk.hidden = true;
    const data = {
      old_password: pwForm.old_password.value,
      new_password: pwForm.new_password.value,
      code: root.dataset.totp === "on" ? pwForm.code.value.trim() || null : null,
    };
    if (!data.old_password) return showError(pwCard, "Գրիր ներկա գաղտնաբառը։");
    if (!pwForm.new_password.checkValidity()) return showError(pwCard, "Նոր գաղտնաբառը՝ 8–128 նիշ։");
    if (root.dataset.totp === "on" && !data.code) return showError(pwCard, "Գրիր 2FA կոդը։");
    await withBusy(pwForm.querySelector("[type=submit]"), async () => {
      try {
        const r = await post("/auth/web/password/change", data);
        if (!r.ok) {
          return showError(pwCard,
            r.data.detail === "invalid code" ? "2FA կոդը սխալ է։"
            : r.status === 422 && typeof r.data.detail === "string" ? r.data.detail
            : r.status === 422 ? "Նոր գաղտնաբառը՝ 8–128 նիշ։"
            : r.status === 429 ? "Շատ փորձեր։ Փորձիր մի փոքր ուշ։"
            : "Ներկա գաղտնաբառը սխալ է։");
        }
        pwForm.reset();
        showError(pwCard, "");
        pwOk.hidden = false;
      } catch { showError(pwCard, NETWORK); }
    });
  });

  // ---------- passkeys ----------
  const pk = document.getElementById("pk");
  if (pk) {
    const list = pk.querySelector("[data-pk-list]");
    const addForm = pk.querySelector("[data-pk-add]");
    const openBtn = pk.querySelector("[data-pk-add-open]");
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const day = (iso) => (iso ? new Date(iso).toLocaleDateString("hy-AM") : "—");

    async function loadPasskeys() {
      const res = await fetch("/auth/passkeys", { credentials: "same-origin" });
      if (!res.ok) return;
      const items = await res.json();
      list.innerHTML = items.length ? items.map((p) => `<li class="ac-pk"><span><b>${esc(p.name)}</b>
        <small class="ac-muted">ավելացվել է ${esc(day(p.created_at))} · վերջին մուտք՝ ${esc(day(p.last_used_at))}</small></span>
        <button class="btn btn-danger" type="button" data-pk-del="${Number(p.id)}">Հեռացնել</button></li>`).join("")
        : '<li class="ac-muted">Դեռ passkey չունես։</li>';
    }

    if (!(window.passkeys && window.passkeys.supported)) {
      pk.querySelector("[data-pk-unsupported]").hidden = false;
      openBtn.hidden = true;
    }
    loadPasskeys();
    openBtn.addEventListener("click", () => { addForm.hidden = false; openBtn.hidden = true; });
    pk.querySelector("[data-pk-add-cancel]").addEventListener("click", () => {
      addForm.hidden = true; openBtn.hidden = false; showError(pk, "");
    });
    addForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      showError(pk, "");
      await withBusy(addForm.querySelector("[type=submit]"), async () => {
        try {
          const opts = await post("/auth/passkeys/register/options", {
            password: addForm.password ? addForm.password.value : null,
            code: addForm.code ? addForm.code.value.trim() : null,
          });
          if (!opts.ok) {
            return showError(pk, opts.status === 429 ? "Շատ փորձեր։ Փորձիր մի փոքր ուշ։"
              : opts.status === 401 ? (addForm.code ? "2FA կոդը սխալ է։" : "Գաղտնաբառը սխալ է։")
              : opts.status === 400 && /2FA/.test(opts.data.detail || "") ? "Նախ միացրու 2FA-ն կամ դիր գաղտնաբառ։"
              : opts.status === 400 ? "Այլևս passkey ավելացնել չի կարելի (առավելագույնը 10)։" : "Չհաջողվեց սկսել։");
          }
          let credential;
          try { credential = await window.passkeys.create(opts.data); }
          catch { return showError(pk, "Passkey-ը չստեղծվեց (պատուհանը փակվեց կամ սարքը մերժեց)։"); }
          const r = await post("/auth/passkeys/register/verify", { credential, name: addForm.name.value });
          if (!r.ok) {
            return showError(pk, r.data.detail === "this passkey is already added"
              ? "Այս passkey-ը արդեն ավելացված է։" : "Passkey-ը չընդունվեց։ Փորձիր նորից։");
          }
          addForm.reset(); addForm.hidden = true; openBtn.hidden = false;
          loadPasskeys();
        } catch { showError(pk, NETWORK); }
      });
    });
    list.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-pk-del]");
      if (!btn || !confirm("Հեռացնե՞լ այս passkey-ը։")) return;
      const res = await fetch(`/auth/passkeys/${btn.dataset.pkDel}`, { method: "DELETE", credentials: "same-origin" });
      if (res.ok) loadPasskeys(); else showError(pk, "Չհաջողվեց հեռացնել։");
    });
  }

  // ---------- logout ----------
  document.querySelector("[data-logout]").addEventListener("click", async () => {
    try { await post("/auth/web/logout"); } finally { location.assign("/login"); }
  });
  document.querySelector("[data-logout-all]").addEventListener("click", async () => {
    if (!confirm("Դուրս գա՞լ բոլոր սարքերից, այդ թվում այս մեկից։")) return;
    try { await post("/auth/web/logout-all"); } finally { location.assign("/login"); }
  });
})();
