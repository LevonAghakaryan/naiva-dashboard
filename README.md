# naiva-dashboard

SaaS dashboard Instagram բլոգերների համար (աշխատանքային անուն՝ **Creatorly**)։
Վիճակագրություն, նամակներ ու բոտեր, ֆինանսներ, մրցակիցներ և AI օգնական։ Ինտերֆեյսը հայերեն է։

**Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 · MySQL 8 · Jinja2 + vanilla JS · Chart.js

## Գործարկում

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

copy .env.example .env          # լրացրեք DB_PASSWORD և ENCRYPTION_KEY
mysql -u root -p -e "source db/schema.sql"
# եթե բազան արդեն կա (սխեմա v1.1)՝ միայն migration-ը.
# mysql -u root -p creatorly < db/migrations/2026-11-11_instagram_v2.sql
.venv\Scripts\python.exe scripts\seed.py   # դեմո տվյալներ (@ani.travels)
.venv\Scripts\python.exe run.py            # http://127.0.0.1:8000
```

API-ի նկարագրությունը՝ http://127.0.0.1:8000/docs

## Auth

Գրանցում, մուտք (username **կամ** email), JWT (RS256) և TOTP 2FA։ API-ն՝ `/auth/*`, Swagger-ում «Authorize» կոճակը աշխատում է `/auth/login`-ով։

**Բանալիներ** (մեկ անգամ, `certs/`-ը և `.env`-ը git չեն մտնում).
```bash
mkdir certs
openssl genrsa -out certs/jwt-private.pem 2048
openssl rsa -in certs/jwt-private.pem -outform PEM -pubout -out certs/jwt-public.pem
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # → TOTP_ENCRYPTION_KEY
```

**`.env`** (default-ները `core/config.py`-ում).
`TOTP_ENCRYPTION_KEY` (պարտադիր) · `AUTH_PRIVATE_KEY_PATH=certs/jwt-private.pem` · `AUTH_PUBLIC_KEY_PATH=certs/jwt-public.pem` · `AUTH_ALGORITHM=RS256` · `ACCESS_TOKEN_EXPIRE_MINUTES=15` · `REFRESH_TOKEN_EXPIRE_DAYS=30` · `TWO_FA_TOKEN_EXPIRE_MINUTES=5` · `TOTP_ISSUER=Creatorly` · `LOGIN_MAX_FAILURES=5` · `LOGIN_FAILURE_WINDOW_MINUTES=15`

**Բազա**. `mysql -u root -p creatorly < db/migrations/2026-12-06_auth.sql`

**Flow**
```
POST /auth/register        {username, email, password} → 201 {id, username, email}
POST /auth/login           form: username (կամ email) + password
   ├─ սխալ             → 401 "invalid login or password" (միշտ նույն տեքստը)
   ├─ 2FA անջատված     → {access_token (15 րոպե), refresh_token (30 օր)}
   └─ 2FA միացված      → {requires_2fa: true, temp_token (5 րոպե)}
                          → POST /auth/login/2fa {temp_token, code} → access + refresh
Authorization: Bearer <access>   → GET /auth/me և մնացածը
POST /auth/refresh         {refresh_token} → նոր access token
POST /auth/password/change, /auth/logout-all → token_version += 1 (բոլոր սարքերից դուրս)
2FA միացնել. /auth/2fa/setup (QR) → /auth/2fa/confirm {code} → 10 backup code (մեկ անգամ)
2FA անջատել. /auth/2fa/disable {password, code}
```
5 անհաջող փորձ 15 րոպեում նույն login+IP-ից (կամ 20՝ մեկ IP-ից / մեկ login-ի վրա) → 429. այդպես օտարը չի կարող «փակել» ուրիշի հաշիվը։ Գաղտնաբառի փոփոխության և 2FA-ի կոդերի համար՝ նույն սահմանը user-ի վրա։ Limiter-ը հիշողության մեջ է (production-ում՝ Redis)։
Գաղտնաբառերը՝ **Argon2id** (հին bcrypt hash-երը աշխատում են և հաջորդ մուտքին ավտոմատ թարմացվում են)։ Արգելված են տարածված գաղտնաբառերը և username/email-ի վրա հիմնվածները (8–128 նիշ)։
Կոդը՝ `core/security.py`, `app/services/auth_service.py`, `app/routers/auth_api.py`, `app/dependencies.py` (`get_current_user`, `require_role`), թեստերը՝ `tests/test_auth.py`։

## Security

Ամբողջական նկարագրությունը՝ `docs/Creatorly-Security-Report.docx`, **խնդիրների լուծման ուղեցույցը և կարևոր ֆայլերի ցանկը՝ `docs/SECURITY.md`**։ Կարճ.
- `core/http_security.py` — ամեն պատասխանի security header-ներ (CSP առանց inline script-ի, HSTS https-ով, nosniff, frame-ancestors, Referrer/Permissions-Policy, COOP), CSRF (Sec-Fetch-Site + Origin), body-ի սահման (413)։ Inline `<script>` և արտաքին CDN script **չգրել** (CSP-ն կարգելի). JS-ը՝ `static/js/`, գրադարանները՝ `static/vendor/`։
- `ENVIRONMENT=production` → հավելվածը չի սկսվում վտանգավոր կարգավորումներով (`Settings.production_problems()`), Swagger-ը անջատված է, cookie-ները՝ Secure, կեղծ բանկը՝ 404։
- JWT-ն ունի `iss`/`aud`/`nbf`/`jti` և `ver` (logout-all / գաղտնաբառի փոփոխություն → հին access token-ները անմիջապես անվավեր են)։
- Media proxy-ն (`media_service.py`) նկար է բերում միայն Meta-ի CDN-ից https-ով (SSRF)։
- Refresh token-ների rotation (`refresh_tokens` աղյուսակ). գողացված token-ի կրկնակի օգտագործում → session-ը փակվում է։ Logout-ը սերվերում է փակում։
- Passkey-ներ (`app/services/passkey_service.py`, `static/js/passkeys.js`)՝ մուտք առանց գաղտնաբառի և 2FA կոդի (հիմա անջատված է՝ `PASSKEYS_ENABLED=false`)։
- Անվտանգության log՝ `data/logs/security.log` (`core/audit.py`)։ CI՝ `.github/workflows/security.yml`, `codeql.yml`, Dependabot։
- Ստուգումներ. `.venv\Scripts\python.exe -m pip_audit -r requirements.txt` · `.venv\Scripts\python.exe -m bandit -r app core -ll` · թեստերը՝ `tests/test_security.py`։

## Email

Գրանցվելուց հետո գնում է հաստատման նամակ. մինչև հղումը սեղմելը `/auth/login`-ը պատասխանում է `403 "email not verified"`։ Հղումը (`/verify-email?token=…`, 24 ժամ) հաստատում է email-ը և մտցնում հաշիվ (2FA-ով օգտատերը մտնում է ինքը)։ «Մոռացել եմ գաղտնաբառը»՝ `/forgot-password` → նամակ → `/reset-password?token=…` (30 րոպե, մեկ անգամ, բոլոր սարքերից դուրս, 2FA-ն մնում է)։

```
POST /auth/email/verify      {token}
POST /auth/email/resend      {email}          → միշտ {ok}, որ չերևա՝ email-ը գրանցված է, թե ոչ
POST /auth/password/forgot   {email}          → միշտ {ok}
POST /auth/password/reset    {token, new_password}
```
Token-ները մեկանգամյա են, բազայում պահվում է միայն SHA-256-ը (`email_tokens`)։ Սահման՝ 3 նամակ մեկ հասցեին 15 րոպեում, 9-ը մեկ IP-ից (ավելին → 429)։

**Ինչպես են ուղարկվում** (`EMAIL_BACKEND`, `app/integrations/email_sender.py`).
- `console` (default)՝ նամակը տպվում է `run.py`-ի log-ում
- `smtp`՝ լոկալ **Mailpit**. `docker run -d --name mailpit -p 8025:8025 -p 1025:1025 axllent/mailpit`, `.env`-ում `EMAIL_BACKEND=smtp`, նամակները՝ http://localhost:8025
- `resend`՝ live. `RESEND_API_KEY`, `EMAIL_FROM=Creatorly <no-reply@ձեր-domain>`, `PUBLIC_BASE_URL=https://ձեր-domain` (domain-ը հաստատված Resend-ում)

**Բազա**. `.venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-09_email.sql` (եղած օգտատերերը նշվում են հաստատված)։ Թեստերը՝ `tests/test_auth_email.py`։

## Billing

Փաթեթներ՝ Free · Start ֏3,000 · Pro ֏6,000 · Business ֏9,000 / ամիս (`plans` աղյուսակ, գինը կարդում է միայն սերվերը)։ Էջը՝ `/billing`։ Բանկը՝ **Ameriabank vPOS** (`app/integrations/payments/ameria.py`), այլ բանկ = նույն մեթոդներով մեկ նոր class (`payments/base.py`)։

**Հոսքը**. «Ընտրել» → `POST /api/billing/checkout` → բանկի քարտի էջ (`InitPayment`, քարտը պահվում է `CardHolderID`-ով) → բանկը վերադարձնում է `/billing/return` → մենք **ինքներս** հարցնում ենք բանկին (`GetPaymentDetails`) և ստուգում OrderID-ն, գումարը, արժույթը → միայն հետո `users.plan`-ը փոխվում է։ Ameria-ն webhook չունի, return URL-ի պարամետրերին չենք վստահում։

**Բանկի պայմաններից** (Ameriabank, ինտերնետ էքվայրինգ, 27.10.2026). «Ընտրել»-ից հետո պատուհանում երևում է ճշգրիտ ամսական գումարը և checkbox-ը, առանց որի checkout-ը 422 է (`accept_recurring`)։ Համաձայնության տեքստը, ժամը և IP-ն պահվում են վճարման մեջ (`payments.consent_*`), իսկ `subscriptions.consent_payment_id`-ն ցույց է տալիս, թե որ վճարման ժամանակ է այն տրվել (կետ 3.12.3, 9.4.2)։ Վճարումները պահվում են 3 տարի (կետ 3.9). օգտատիրոջը ջնջելիս `user_id`-ն դառնում է NULL, իսկ `user_email`-ը մնում է։

**Ֆոնային worker** (`BILLING_WORKER`, 5 րոպեն մեկ, `app/services/billing_worker.py`). անավարտ վճարումները ստուգում է բանկում (1 ժամից հետո՝ չեղարկված), ամսական գանձում է պահված քարտից (`MakeBindingPayment`), չանցնելու դեպքում՝ `past_due`, կրկին փորձ `BILLING_RETRY_DAYS`-ից հետո, `BILLING_MAX_ATTEMPTS` ձախողումից հետո՝ Free։ Չեղարկելուց հետո փաթեթն աշխատում է մինչև ժամկետի ավարտը, գանձում այլևս չկա։ Ամեն քայլ անցնում է `payment_events`-ի եզակի բանալիով, ուստի կրկնակի ակտիվացում կամ կրկնակի գանձում չի լինի։

**Ամսական գանձում առանց հստակ պատասխանի** (կապը կտրվեց, HTTP 5xx). վճարումը մնում է `pending`, և նոր գանձում չի արվում, մինչև բանկը չասի, թե ինչ եղավ առաջինի հետ. worker-ը հարցնում է `GetPaymentId` (OrderID-ով) → `GetPaymentDetails` (`_resolve_renewal`)։ Վճարված է → փաթեթը երկարում է, մերժված է կամ այդպիսի պատվեր չկա → սովորական կրկին փորձ, անհասկանալի է → սպասում ենք (1 օր հետո log-ում ERROR, ստուգել ձեռքով)։ Բանկի test-ի ժամանակ լրացնել `ORDER_NOT_FOUND_CODES`-ը (`ameria.py`)՝ «պատվերը չկա» կոդով. մինչ այդ նման պատասխանը համարվում է անհասկանալի։

```
GET  /api/billing/page                     փաթեթներ, բաժանորդագրություն, պատմություն
POST /api/billing/checkout   {plan_code}   → {redirect_url}
POST /api/billing/card       {accept_recurring}  → {redirect_url}   «Փոխել քարտը»
POST /api/billing/cancel | /resume
POST /api/billing/payments/{id}/refund     միայն admin
```

**Փոխել քարտը**. բանկի էջում գանձվում է `BILLING_CARD_CHECK_AMOUNT` (10 ֏, `payments.kind='card_change'`), նոր քարտը պահվում է նոր `CardHolderID`-ով, գումարը անմիջապես վերադարձվում է, հին binding-ը անջատվում է։ Փաթեթն ու ամսաթվերը չեն փոխվում. եթե բաժանորդագրությունը `past_due` էր, worker-ը հաջորդ շրջանում փորձում է նոր քարտը։

**Նամակներ** (`app/services/billing_emails.py`, ուղարկվում են միայն commit-ից հետո). անդորրագիր (առաջին և ամսական վճարում), հիշեցում գանձումից `BILLING_REMINDER_DAYS` օր առաջ (մեկ անգամ ամեն ժամանակահատվածի համար), չանցած գանձում, չեղարկման հաստատում, քարտի փոփոխություն։

**Իրավական էջեր** (բանկի պայմաններ, կետ 4.10). `/about`, `/contacts`, `/terms`, `/refund`, `/privacy`, `/payment-security` (`templates/legal/`), հղումները և Visa/MasterCard/ArCa լոգոները՝ landing-ի, մուտքի էջի և dashboard-ի ներքևում (`templates/partials/legal.html`)։ Ընկերության տվյալները՝ `.env`-ի `COMPANY_*`. քանի դեռ օրինակային են, էջերում դեղին նշում է երևում։ `static/img/cards/*.svg`-ը ժամանակավոր են. փոխարինել բանկից ստացված պաշտոնական գունավոր լոգոներով։

**Լոկալ, առանց բանկի** (`AMERIA_FAKE=true`). կեղծ Ameria-ն նույն API-ով աշխատում է հենց հավելվածում (`/dev/ameria`, `app/routers/fake_ameria.py`)։ Քարտի էջում կոճակներ են՝ հաջող, գումարը բավարար չէ, 3-D Secure-ի սխալ, չեղարկում, ինչպես նաև ընտրություն, թե ինչ կլինի ապագա ամսական գանձումների հետ (կհաջողվեն, կմերժվեն, կգանձվեն, բայց կապը կկտրվի)։ Վիճակը պահվում է `data/fake_ameria.json`-ում (ջնջել՝ սկսելու համար զրոյից)։ Ամսական գանձումը փորձելու համար, առանց մեկ ամիս սպասելու (`run.py`-ը պետք է աշխատի).
```
.venv\Scripts\python.exe scripts\billing_tick.py --end-period you@example.com
```

**Բանկի test-ին միանալը**. `AMERIA_FAKE=false`, `AMERIA_BASE_URL=https://servicestest.ameriabank.am/VPOS`, `AMERIA_CLIENT_ID/USERNAME/PASSWORD`՝ բանկի vPOS թիմից (`AMERIA_ORDER_ID_START`, եթե տան OrderID-ների միջակայք)։ Live՝ `https://services.ameriabank.am/VPOS` + live տվյալներ + `PUBLIC_BASE_URL=https://ձեր-domain`։ Ameria-ի դաշտերը և PaymentType 6-ը համեմատված են բանկի հրապարակային էջի հետ (`/VPOS/help`, 17.12.2026), պատասխանի կոդերը դեռ չեն ստուգվել։ Բանկին հարցնել՝ արդյոք `MakeBindingPayment`-ը պահանջում է 3-D Secure (պատասխանում կան `AcsUrl`/`PaReq`). առաջին test-ի ժամանակ ստուգել `ameria.py`-ը։

**Բազա**. `.venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-11_billing.sql`, հետո `2026-12-11_billing_consent.sql` և `2026-12-13_billing_card_change.sql`։ Թեստերը՝ `tests/test_billing.py`։

## Կառուցվածք

```
core/          config, DB, գաղտնագրում
app/models/    SQLAlchemy մոդելներ
app/schemas/   API-ի պատասխանների ձևը (Pydantic)
app/repositories/  միայն DB հարցումներ
app/services/  բիզնես լոգիկա
app/routers/   API + HTML էջեր
templates/, static/   frontend
db/schema.sql  MySQL սխեմա
scripts/       seed և այլ գործիքներ
```

Մանրամասն պլանը և որոշումները՝ [PROJECT.md](PROJECT.md)։

## Կարգավիճակ

- [x] Instagram վիճակագրություն (դեմո տվյալներով)
- [x] Ֆինանսներ (դեմո տվյալներով, գործարքներ և կատեգորիաներ՝ CRUD)
- [ ] Գլխավոր, Նամակներ ու բոտեր, Մրցակիցներ, AI օգնական
- [ ] Instagram API-ի իրական միացում
