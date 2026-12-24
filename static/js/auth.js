// Creatorly — login / register (templates/auth.html). Tokens live in httpOnly cookies set by /auth/web/*.
(() => {
  const body = document.body;
  const nextUrl = body.dataset.next || "/home";

  async function post(url, data) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(data),
    });
    let json = {};
    try { json = await res.json(); } catch { /* empty body */ }
    return { status: res.status, ok: res.ok, data: json };
  }

  function showError(form, text) {
    const box = form.querySelector(".au-err");
    box.textContent = text;
    box.hidden = !text;
  }

  function busy(form, on) {
    const btn = form.querySelector(".au-submit");
    btn.setAttribute("aria-busy", on ? "true" : "false");
    btn.disabled = on;
  }

  const NETWORK = "Կապ չկա սերվերի հետ։ Փորձիր նորից։";
  const TOO_MANY = "Չափազանց շատ անհաջող փորձեր։ Փորձիր 15 րոպեից։";
  const TOO_MANY_MAILS = "Չափազանց շատ նամակներ։ Փորձիր 15 րոպեից։";
  const BAD_LINK = "Հղումը ժամկետանց է կամ արդեն օգտագործված։ Խնդրիր նոր հղում։";

  function note(step, text) {
    const box = step.querySelector(".au-note");
    if (!box) return;
    box.textContent = text;
    box.hidden = !text;
  }

  // «Check your inbox» steps (after register / unverified login): show the address, «send again»
  function showCheckEmail(step, email, hideEl) {
    if (hideEl) hideEl.hidden = true;
    step.dataset.email = email;
    step.querySelectorAll("[data-email]").forEach((el) => { el.textContent = email; });
    step.hidden = false;
    step.querySelector("[data-resend]").focus();
  }

  async function resend(step, email, btn) {
    showError(step, "");
    note(step, "");
    btn.disabled = true;
    try {
      const r = await post("/auth/email/resend", { email });
      if (r.status === 429) return showError(step, TOO_MANY_MAILS);
      if (!r.ok) return showError(step, "Չհաջողվեց ուղարկել։ Փորձիր նորից։");
      note(step, "Նոր նամակն ուղարկված է։ Նախորդ հղումն այլևս չի աշխատում։");
    } catch { showError(step, NETWORK); }
    finally { btn.disabled = false; }
  }

  document.querySelectorAll("[data-check-email] [data-resend]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const step = btn.closest("[data-check-email]");
      resend(step, step.dataset.email, btn);
    });
  });

  // Show / hide password
  document.querySelectorAll("[data-pw-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = btn.parentElement.querySelector("input");
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-pressed", String(show));
      btn.setAttribute("aria-label", show ? "Թաքցնել գաղտնաբառը" : "Ցույց տալ գաղտնաբառը");
    });
  });

  // ---------- login ----------
  const loginForm = document.getElementById("step-login");
  const twoFaForm = document.getElementById("step-2fa");

  // ---------- passkey (fingerprint / face / PIN of this device) ----------
  const pkBtn = document.querySelector("[data-passkey-login]");
  if (pkBtn && window.passkeys && window.passkeys.supported) {
    pkBtn.hidden = false;
    pkBtn.addEventListener("click", async () => {
      showError(loginForm, "");
      pkBtn.disabled = true;
      try {
        const opts = await post("/auth/web/passkey/options", {});
        if (!opts.ok) return showError(loginForm, "Passkey-ով մուտքը հիմա հասանելի չէ։");
        let credential;
        try { credential = await window.passkeys.get(opts.data); }
        catch { return; } // the person closed the device's dialog
        const r = await post("/auth/web/passkey/verify", { credential });
        if (r.ok) return location.assign(nextUrl);
        showError(loginForm, r.status === 429 ? TOO_MANY
          : r.status === 403 ? "Այս հաշիվն անջատված է։"
          : "Այս passkey-ը չի ճանաչվել։ Մտիր գաղտնաբառով։");
      } catch { showError(loginForm, NETWORK); }
      finally { pkBtn.disabled = false; }
    });
  }
  let tempToken = null;
  let backupMode = false;

  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const login = loginForm.login.value.trim();
      const password = loginForm.password.value;
      if (!login || !password) return showError(loginForm, "Լրացրու username-ը (կամ email-ը) և գաղտնաբառը։");
      showError(loginForm, "");
      busy(loginForm, true);
      try {
        const r = await post("/auth/web/login", { login, password });
        if (r.ok && r.data.ok) return location.assign(nextUrl);
        if (r.ok && r.data.requires_2fa) {
          tempToken = r.data.temp_token;
          loginForm.hidden = true;
          twoFaForm.hidden = false;
          twoFaForm.code.focus();
          return;
        }
        if (r.status === 403 && r.data.detail === "email not verified") {
          return showCheckEmail(document.getElementById("step-unverified"), r.data.email, loginForm);
        }
        showError(loginForm,
          r.status === 429 ? TOO_MANY
          : r.status === 403 ? "Այս հաշիվն անջատված է։"
          : "Սխալ username/email կամ գաղտնաբառ։");
      } catch { showError(loginForm, NETWORK); }
      finally { busy(loginForm, false); }
    });

    const codeInput = twoFaForm.code;
    // «Sign in with Google» + 2FA: the temp token is in an httpOnly cookie, only the code is asked here
    if (loginForm.hasAttribute("data-google-2fa")) codeInput.focus();
    const setMode = (backup) => {
      backupMode = backup;
      codeInput.value = "";
      codeInput.classList.toggle("is-backup", backup);
      codeInput.inputMode = backup ? "text" : "numeric";
      codeInput.maxLength = backup ? 9 : 6;
      codeInput.placeholder = backup ? "XXXX-XXXX" : "000000";
      codeInput.autocomplete = backup ? "off" : "one-time-code";
      twoFaForm.querySelector("[data-hint-totp]").hidden = backup;
      twoFaForm.querySelector("[data-hint-backup]").hidden = !backup;
      twoFaForm.querySelector("[data-backup-toggle]").textContent = backup ? "Օգտագործել հավելվածի կոդը" : "Օգտագործել backup կոդ";
      showError(twoFaForm, "");
      codeInput.focus();
    };
    twoFaForm.querySelector("[data-backup-toggle]").addEventListener("click", () => setMode(!backupMode));
    twoFaForm.querySelector("[data-back]").addEventListener("click", () => {
      tempToken = null;
      setMode(false);
      twoFaForm.hidden = true;
      loginForm.hidden = false;
      loginForm.password.value = "";
      loginForm.password.focus();
    });
    codeInput.addEventListener("input", () => {
      if (!backupMode) {
        codeInput.value = codeInput.value.replace(/\D/g, "").slice(0, 6);
        if (codeInput.value.length === 6) twoFaForm.requestSubmit();
      }
    });

    twoFaForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const code = codeInput.value.trim();
      if (backupMode ? code.replace(/[-\s]/g, "").length < 8 : code.length !== 6) {
        return showError(twoFaForm, backupMode ? "Backup կոդը 8 նշան է (օր.՝ ABCD-EFGH)։" : "Կոդը 6 թիվ է։");
      }
      showError(twoFaForm, "");
      busy(twoFaForm, true);
      try {
        const r = await post("/auth/web/login/2fa", { temp_token: tempToken, code });
        if (r.ok) return location.assign(nextUrl);
        if (r.status === 401 && r.data.detail === "expired, login again") {
          twoFaForm.querySelector("[data-back]").click();
          return showError(loginForm, "Ժամանակը լրացավ (5 րոպե)։ Մուտք գործիր նորից։");
        }
        codeInput.value = "";
        showError(twoFaForm, r.status === 429 ? TOO_MANY : "Կոդը սխալ է կամ արդեն օգտագործված։");
      } catch { showError(twoFaForm, NETWORK); }
      finally { busy(twoFaForm, false); codeInput.focus(); }
    });
  }

  // ---------- register ----------
  const regForm = document.getElementById("step-register");
  if (regForm) {
    const FIELD_ERRORS = {
      username: "Username-ը՝ 3–32 նիշ, միայն լատինատառ, թվեր կամ _ (առանց @-ի)։",
      email: "Email-ը սխալ է։",
      password: "Գաղտնաբառը՝ 8–128 նիշ։",
    };
    regForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      regForm.querySelectorAll("input").forEach((i) => i.removeAttribute("aria-invalid"));
      const data = {
        username: regForm.username.value.trim(),
        email: regForm.email.value.trim(),
        password: regForm.password.value,
      };
      const bad = Object.keys(data).find((k) => !regForm[k].checkValidity());
      if (bad) {
        regForm[bad].setAttribute("aria-invalid", "true");
        regForm[bad].focus();
        return showError(regForm, FIELD_ERRORS[bad]);
      }
      showError(regForm, "");
      busy(regForm, true);
      try {
        const r = await post("/auth/web/register", data);
        if (r.ok) {
          if (r.data.email_verified) {  // verification switched off: already logged in
            regForm.hidden = true;
            document.getElementById("step-offer").hidden = false;
            return;
          }
          return showCheckEmail(document.getElementById("step-sent"), r.data.email, regForm);
        }
        if (r.status === 429) return showError(regForm, String(r.data.detail || "").startsWith("too many new accounts") ? "Այստեղից շատ նոր հաշիվներ են ստեղծվել։ Փորձիր մեկ ժամից։" : TOO_MANY_MAILS);
        if (r.status === 409) return showError(regForm, "Այս username-ը կամ email-ը արդեն զբաղված է։");
        if (r.status === 422 && typeof r.data.detail === "string") return showError(regForm, r.data.detail);
        if (r.status === 422 && Array.isArray(r.data.detail)) {
          const field = r.data.detail.map((d) => d.loc && d.loc[d.loc.length - 1]).find((f) => FIELD_ERRORS[f]);
          if (field) {
            regForm[field].setAttribute("aria-invalid", "true");
            return showError(regForm, FIELD_ERRORS[field]);
          }
        }
        showError(regForm, "Չհաջողվեց գրանցել։ Փորձիր նորից։");
      } catch { showError(regForm, NETWORK); }
      finally { busy(regForm, false); }
    });
  }

  // ---------- broken / expired verification link: email a new one ----------
  const resendForm = document.getElementById("step-resend");
  if (resendForm) {
    resendForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = resendForm.email.value.trim();
      if (!resendForm.email.checkValidity()) return showError(resendForm, "Email-ը սխալ է։");
      busy(resendForm, true);
      await resend(resendForm, email, resendForm.querySelector(".au-submit"));
      busy(resendForm, false);
    });
  }

  // ---------- forgot password ----------
  const forgotForm = document.getElementById("step-forgot");
  if (forgotForm) {
    forgotForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = forgotForm.email.value.trim();
      if (!forgotForm.email.checkValidity()) return showError(forgotForm, "Email-ը սխալ է։");
      showError(forgotForm, "");
      busy(forgotForm, true);
      try {
        const r = await post("/auth/password/forgot", { email });
        if (r.status === 429) return showError(forgotForm, TOO_MANY_MAILS);
        if (!r.ok) return showError(forgotForm, "Չհաջողվեց ուղարկել։ Փորձիր նորից։");
        const sent = document.getElementById("step-forgot-sent");
        sent.querySelector("[data-email]").textContent = email;
        forgotForm.hidden = true;
        sent.hidden = false;
      } catch { showError(forgotForm, NETWORK); }
      finally { busy(forgotForm, false); }
    });
  }

  // ---------- reset password (link from the email) ----------
  const resetForm = document.getElementById("step-reset");
  if (resetForm) {
    resetForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const pw = resetForm.password, pw2 = resetForm.password2;
      [pw, pw2].forEach((i) => i.removeAttribute("aria-invalid"));
      if (!pw.checkValidity()) {
        pw.setAttribute("aria-invalid", "true");
        pw.focus();
        return showError(resetForm, "Գաղտնաբառը՝ 8–128 նիշ։");
      }
      if (pw.value !== pw2.value) {
        pw2.setAttribute("aria-invalid", "true");
        pw2.focus();
        return showError(resetForm, "Գաղտնաբառերը չեն համընկնում։");
      }
      showError(resetForm, "");
      busy(resetForm, true);
      try {
        const r = await post("/auth/password/reset", { token: resetForm.dataset.token, new_password: pw.value });
        if (r.ok) {
          resetForm.hidden = true;
          document.getElementById("step-reset-done").hidden = false;
          return;
        }
        showError(resetForm, r.status === 400 || (r.status === 422 && !resetForm.dataset.token) ? BAD_LINK
          : r.status === 422 && typeof r.data.detail === "string" ? r.data.detail
          : r.status === 422 ? "Գաղտնաբառը՝ 8–128 նիշ։" : "Չհաջողվեց պահպանել։ Փորձիր նորից։");
      } catch { showError(resetForm, NETWORK); }
      finally { busy(resetForm, false); }
    });
  }
})();
