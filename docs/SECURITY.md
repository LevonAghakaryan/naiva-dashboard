# Անվտանգություն — ուղեցույց (ինչ ունենք, ինչից կարող է խնդիր լինել, ինչին ուշադրություն դարձնել)

Ամբողջական հաշվետվությունը՝ `docs/Creatorly-Security-Report.docx`։

## 1. Եթե ինչ-որ բան չի աշխատում — ինչից կարող է լինել

| Ինչ ես տեսնում | Ամենայն հավանականությամբ | Որտեղ նայել / ինչ անել |
|---|---|---|
| `403 {"detail":"forbidden: cross-site request ..."}` | CSRF պաշտպանություն. POST-ը եկել է ուրիշ կայքից կամ այլ domain/port-ից (օր.՝ էջը բացել ես `127.0.0.1`-ով, իսկ `PUBLIC_BASE_URL`-ը `localhost` է) | `core/http_security.py` → `csrf_refusal`. Էջը բացիր նույն հասցեով, ինչ `PUBLIC_BASE_URL`-ում։ Server-to-server endpoint-ը ավելացրու `CSRF_EXEMPT_PREFIXES`-ում (միայն եթե այն ինքն է ստուգում ստորագրություն) |
| JS-ը չի աշխատում, console-ում `Refused to execute inline script` / `Content-Security-Policy` | CSP. inline `<script>`, `onclick="..."`, `onerror="..."` կամ արտաքին CDN script | Կոդը տեղափոխիր `static/js/*.js`, գրադարանը՝ `static/vendor/`։ Նկարի `onerror`-ի փոխարեն՝ `data-hide-broken` |
| Font / նկար չի բեռնվում (CSP) | Նոր արտաքին domain | `core/http_security.py` → `_BASE_CSP` (`img-src`, `font-src`, `connect-src`) |
| `429 too many attempts` | Login limiter. 5 սխալ նույն login+IP-ից, 20՝ մեկ IP-ից կամ մեկ login-ի վրա, 15 րոպե | Սպասել 15 րոպե, կամ «Մոռացե՞լ ես գաղտնաբառը»-ով reset (մաքրում է սահմանը)։ Սերվերի restart-ն էլ է մաքրում (եթե Redis չկա) |
| `429 too many new accounts` | 10 գրանցում մեկ IP-ից ժամում | `REGISTRATIONS_PER_IP_HOUR` |
| `413 request body too large` | Request > 2 MB (webhook > 1 MB) | `MAX_BODY_BYTES` |
| `400 Invalid host header` | Host-ը `ALLOWED_HOSTS`-ում չէ (production) | `.env` → `ALLOWED_HOSTS` կամ `PUBLIC_BASE_URL` |
| Բոլորը հանկարծ դուրս եկան | Փոխվել է JWT բանալին, `JWT_ISSUER`/`JWT_AUDIENCE`, կամ (մեկ օգտատեր) «Դուրս գալ բոլոր սարքերից» / գաղտնաբառի փոփոխություն / 2FA-ի անջատում | Նորմալ է. մուտք գործել նորից |
| Մեկ օգտատեր անընդհատ դուրս է ընկնում | Refresh token-ի «կրկնակի օգտագործում» (reuse) է հայտնաբերվել → այդ session-ը փակվել է | `data/logs/security.log` → `refresh_token_reuse`. Եթե հաճախ է՝ հնարավոր է token-ը գողացված է, կամ client-ը 60 վ-ից ավելի ուշ է կրկնում հին token-ը |
| Սերվերը չի սկսվում՝ `ENVIRONMENT=production, but unsafe settings` | Live-ի ստուգումը | Սխալի տեքստում գրված է ինչը ուղղել (`core/config.py` → `production_problems`) |
| Passkey-ը չի աշխատում | Էջը բացված չէ նույն domain-ով, ինչ `PUBLIC_BASE_URL`-ը (`localhost` ≠ `127.0.0.1`), կամ http է (ոչ localhost) | Passkey-ը կապված է domain-ին։ Live-ում՝ միայն https։ Domain-ը փոխելիս հին passkey-ները չեն աշխատի |
| Post-ի / avatar-ի նկարը չի երևում | Media proxy-ն բերում է միայն Meta CDN-ից (`*.cdninstagram.com`, `*.fbcdn.net`) https-ով | `app/services/media_service.py` → `ALLOWED_HOST_SUFFIXES` |
| Վճարումը չի սկսվում՝ `AMERIA_BASE_URL must be https://` | Բանկի հասցեն http է | Միայն https (http՝ միայն localhost-ի կեղծ բանկին) |
| Կեղծ բանկը 404 է | `ENVIRONMENT=production` կամ `AMERIA_FAKE=false` | Ճիշտ է. live-ում կեղծ բանկ չի լինում |
| SMTP-ն չի ուղարկում `CERTIFICATE_VERIFY_FAILED` | SMTP սերվերի սերտիֆիկատը անվավեր է | Ուղղել սերվերի սերտիֆիկատը (ստուգումը անջատել ՉԻ կարելի) |
| Գրանցման ժամանակ «գաղտնաբառը շատ տարածված է» | Գաղտնաբառի քաղաքականություն | `core/security.py` → `password_problem`, `_COMMON_PASSWORDS` |

**Անվտանգության log**՝ `data/logs/security.log` (JSON, մեկ տող = մեկ իրադարձություն)։ Ամենակարևորները (WARNING)՝ `refresh_token_reuse`, `login_locked`, `twofa_locked`, `csrf_refused`, `passkey_sign_count`։ Մնացածը՝ `login`, `login_failed`, `password_changed`, `password_reset`, `twofa_enabled/disabled`, `passkey_added/removed`, `logout_all`։

## 2. Կոդի մասեր, որոնց պետք է ԱՆՊԱՅՄԱՆ ուշադրություն դարձնել

Այս ֆայլերի ցանկացած փոփոխություն կարող է բացել անվտանգության խնդիր. փոխելուց հետո միշտ աշխատեցրու `tests/test_security.py`-ն և `tests/test_passkeys_sessions.py`-ը։

1. **`core/security.py`** — գաղտնաբառեր (Argon2id), JWT (iss/aud/ver), TOTP, backup code-եր։ Երբեք մի փոխիր ալգորիթմը HS256-ի, մի հանիր `audience`/`issuer` ստուգումը, մի իջեցրու Argon2-ի պարամետրերը։
2. **`app/dependencies.py`** — `get_current_user`, `_resolve_payload`, `require_role`։ Ամեն API endpoint, որը տվյալ է տալիս/փոխում, պետք է ունենա `Depends(get_current_active_user)` (կամ `require_role("admin")`)։ Նոր endpoint ավելացնելիս սա ամենահաճախ մոռացվող բանն է։
3. **Repository-ներ (`app/repositories/*`)** — ամեն query պետք է ֆիլտրի `user_id`-ով կամ `ig_account_id`-ով (IDOR). մի օգտատերը չպետք է կարողանա ուրիշի id-ով տվյալ տեսնել/փոխել։ Երբեք `db.get(Model, id)` առանց տիրոջը ստուգելու։
4. **`app/services/auth_service.py`** — login, 2FA, refresh rotation, reset, limiter-ներ։ Սխալի տեքստը պետք է նույնը մնա անհայտ և սխալ գաղտնաբառի համար (`INVALID_LOGIN`)։
5. **`app/services/passkey_service.py`** — `require_user_verification=True`, `expected_origin`, `expected_rp_id`, challenge-ի մեկանգամյա օգտագործում։ Սրանցից որևէ մեկը թուլացնելը = auth bypass։
6. **`core/http_security.py`** — CSP, CSRF, header-ներ։ `CSRF_EXEMPT_PREFIXES`-ում ավելացնել միայն endpoint, որն ինքն է ստուգում ստորագրություն (Meta webhook)։ CSP-ում մի ավելացրու `'unsafe-inline'`/`'unsafe-eval'` script-src-ում։
7. **`static/js/*` — `innerHTML`** — ամեն տվյալ, որը գալիս է սերվերից (անուն, caption, DM-ի տեքստ, username), ՊԵՏՔ է անցնի `fmt.escape()`/`esc()`-ով։ Link-երը՝ `fmt.safeUrl()`, style-ի url-ը՝ `fmt.cssUrl()`։ Instagram-ի ցանկացած օգտատեր կարող է իր անունում `<script>` գրել ու DM ուղարկել։
8. **`app/routers/webhooks_api.py` + `webhook_service.signature_ok`** — Meta-ի ստորագրության ստուգումը երբեք չհանել։
9. **Billing (`billing_service.py`, `payments/ameria.py`, `pages.py: /billing/return`)** — վճարման կարգավիճակը միշտ վերցնել բանկից (`GetPaymentDetails`), երբեք URL-ի պարամետրերից։ `AMERIA_FAKE` — երբեք live-ում։
10. **`app/services/media_service.py`** — `allowed_image_url`. սերվերը ինքը URL է բացում. ցանկացած նոր «բեր URL-ից» ֆունկցիոնալ պետք է ունենա նույն allowlist-ը (SSRF)։
11. **`core/urls.py: safe_next`** — ամեն `?next=` / redirect պետք է անցնի սրանով։
12. **`.env`, `certs/`** — երբեք git-ում։ `ENCRYPTION_KEY`-ը փոխելիս Instagram token-ները չեն վերծանվի. `TOTP_ENCRYPTION_KEY`-ը փոխելիս 2FA-ն և backup code-երը չեն աշխատի։

## 3. Live-ից առաջ (checklist)

- [ ] `.env`: `ENVIRONMENT=production`, `DEBUG=false`, `AMERIA_FAKE=false`, `PUBLIC_BASE_URL=https://<domain>`, `EMAIL_BACKEND=resend` (կամ smtp + TLS), MySQL-ի առանձին user (ոչ root)
- [ ] Նոր `ENCRYPTION_KEY`, `TOTP_ENCRYPTION_KEY` և JWT բանալիներ live-ի համար (ոչ թե լոկալի պատճենը)
- [ ] Migration-ները կիրառված են (`db/migrations/`, վերջինը՝ `2026-12-24_security.sql`)
- [ ] Cloudflare: SSL/TLS → Full (strict), Always Use HTTPS, WAF Managed Rules, Bot Fight Mode, Rate limiting rule `/auth/*`-ի համար
- [ ] Ստուգել. https://securityheaders.com, https://developer.mozilla.org/observatory, https://www.ssllabs.com/ssltest/
- [ ] MySQL backup (գաղտնագրված), և փորձել վերականգնել մեկ անգամ
- [ ] Մի քանի worker/սերվեր լինելու դեպքում՝ `REDIS_URL`
- [ ] GitHub → Settings → Code security: միացնել Dependabot alerts, Secret scanning, Push protection

## 4. Պարբերաբար

- `.venv\Scripts\python.exe -m pip_audit -r requirements.txt` — կախվածությունների CVE-ներ (GitHub-ում ավտոմատ՝ `.github/workflows/security.yml`, ամեն երկուշաբթի)
- `.venv\Scripts\python.exe -m bandit -q -r app core -ll`
- `.venv\Scripts\python.exe -m pytest -q`
- Dependabot-ի PR-ները չթողնել երկար բաց
- Ամիսը մեկ նայել `data/logs/security.log`-ի WARNING-ները
