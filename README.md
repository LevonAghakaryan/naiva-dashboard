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
5 անհաջող փորձ 15 րոպեում (login/IP կամ user/IP) → 429։ Limiter-ը հիշողության մեջ է (production-ում՝ Redis)։
Կոդը՝ `core/security.py`, `app/services/auth_service.py`, `app/routers/auth_api.py`, `app/dependencies.py` (`get_current_user`, `require_role`), թեստերը՝ `tests/test_auth.py`։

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
