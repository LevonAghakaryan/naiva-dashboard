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
        showError(loginForm,
          r.status === 429 ? TOO_MANY
          : r.status === 403 ? "Այս հաշիվն անջատված է։"
          : "Սխալ username/email կամ գաղտնաբառ։");
      } catch { showError(loginForm, NETWORK); }
      finally { busy(loginForm, false); }
    });

    const codeInput = twoFaForm.code;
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
      password: "Գաղտնաբառը՝ 8–72 նիշ։",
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
          regForm.hidden = true;
          document.getElementById("step-offer").hidden = false;
          return;
        }
        if (r.status === 409) return showError(regForm, "Այս username-ը կամ email-ը արդեն զբաղված է։");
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
})();
