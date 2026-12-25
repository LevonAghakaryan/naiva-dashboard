from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Creatorly"
    # development | production. production refuses to start with unsafe settings (see production_problems)
    environment: str = "development"
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    # Reverse proxies whose X-Forwarded-For / -Proto are trusted (cloudflared runs on the same machine).
    forwarded_allow_ips: str = "127.0.0.1"
    # Host headers the app answers to, comma-separated. Empty = the host of PUBLIC_BASE_URL in production,
    # anything in development.
    allowed_hosts: str = ""
    max_body_bytes: int = 2 * 1024 * 1024  # requests with a bigger body are refused (413)

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "root"
    db_password: str = ""
    db_name: str = "creatorly"
    # Optional full URL; overrides the DB_* parts (e.g. for tests).
    database_url: str | None = None

    encryption_key: str = ""

    # Auth: JWT signed with RS256 (keys: README «Auth»), TOTP 2FA secrets encrypted with their own Fernet key.
    auth_private_key_path: Path = BASE_DIR / "certs" / "jwt-private.pem"
    auth_public_key_path: Path = BASE_DIR / "certs" / "jwt-public.pem"
    auth_algorithm: str = "RS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30
    two_fa_token_expire_minutes: int = 5
    totp_issuer: str = "Creatorly"
    totp_encryption_key: str = ""
    jwt_issuer: str = "creatorly"
    jwt_audience: str = "creatorly-web"
    # Web pages keep the tokens in httpOnly cookies (JS can't read them). Always on when
    # PUBLIC_BASE_URL is https (see cookie_secure).
    auth_cookie_secure: bool = False
    login_max_failures: int = 5  # failed /auth/login(/2fa) attempts per login+IP (×4 per IP, ×4 per login) …
    login_failure_window_minutes: int = 15  # … within this window → 429
    registrations_per_ip_hour: int = 10  # new accounts from one IP per hour
    security_log_file: bool = True  # data/logs/security.log (core/audit.py)
    # Login limiter storage: empty = this process's memory (one server process); redis://host:6379/0 when
    # several workers or servers run (they then share the counters).
    redis_url: str = ""
    # Passkeys (WebAuthn): the site's domain and its https origin come from PUBLIC_BASE_URL.
    passkeys_enabled: bool = False  # off: no UI, endpoints answer 404

    # Email (verification after registration, password reset). README «Email».
    # Links in emails start with this (live: https://your-domain).
    public_base_url: str = "http://localhost:8000"
    require_email_verification: bool = True  # false = new users may log in before clicking the link
    # console = printed to the server log (no setup); smtp = any SMTP server (Mailpit locally:
    # localhost:1025, inbox at http://localhost:8025); resend = Resend HTTP API (live).
    email_backend: str = "console"
    email_from: str = "Creatorly <no-reply@creatorly.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    resend_api_key: str = ""
    email_verify_hours: int = 24  # the verification link works this long
    email_reset_minutes: int = 30  # the password reset link works this long
    email_max_per_window: int = 3  # emails to one address (and from one IP ×3) …
    email_window_minutes: int = 15  # … within this window; more are refused

    # «Sign in with Google» (console.cloud.google.com → Google Auth Platform → Clients, Web application).
    # The button is hidden until both are set. The redirect URI must be listed on the client exactly.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/google/callback"

    # Instagram Graph API (Business Discovery for competitors). Off until Meta App Review:
    # with it off, a new competitor is saved by username only and filled by the nightly sync later.
    instagram_sync: bool = False
    graph_api_version: str = "v27.0"

    # Instagram API with Unified login (own account: OAuth, insights, nightly sync).
    # App ID / Secret: developers.facebook.com → App settings → Basic. Config ID: API setup with
    # Unified login. The connect button is hidden until all three are set.
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_config_id: str = ""
    # Local testing without OAuth (scripts/instagram_local.py): a token generated in the dashboard.
    instagram_account_id: str = ""
    instagram_access_token: str = ""
    instagram_redirect_uri: str = "http://localhost:8000/auth/instagram/callback"
    instagram_backfill_days: int = 30  # first sync after connecting (API keeps ~90 days)
    instagram_resync_days: int = 3  # nightly sync re-reads the last N days (late-arriving data)
    instagram_media_limit: int = 50  # newest posts whose insights are refreshed each sync

    # Inbox & automations (creatorly-namakner-boter.md §8)
    meta_webhook_verify_token: str = ""  # the same string as in Meta → Configure webhooks
    webhook_fields: str = "comments,messages,messaging_postbacks"
    instagram_send: bool = True  # false = never call Instagram for DMs/replies (log only), for local tries
    bots_hourly_limit: int = 200  # automated DMs per account per hour
    bots_worker: bool = True  # background thread that processes webhooks and queued DMs
    # AI (replies, suggestions, «Փորձել»): shown in the UI as «Շուտով» until switched on (a future plan feature)
    ai_features: bool = False

    # Billing (Free / Start / Pro / Business) through Ameriabank vPOS. README «Billing».
    # ameria_fake = a fake Ameria inside this app (/dev/ameria): the same API, no bank, no money.
    # NEVER true on the live server. Bank test: https://servicestest.ameriabank.am/VPOS,
    # live: https://services.ameriabank.am/VPOS (credentials come from the bank's vPOS team).
    ameria_fake: bool = False
    ameria_base_url: str = ""  # empty + ameria_fake → {public_base_url}/dev/ameria
    ameria_client_id: str = ""
    ameria_username: str = ""
    ameria_password: str = ""
    ameria_lang: str = "am"  # the bank's payment page language: am / en / ru
    ameria_order_id_start: int = 0  # OrderID sent to the bank = this + payments.id (the bank's test may give a range)
    billing_retry_days: int = 1  # a failed monthly charge is retried after this many days …
    billing_max_attempts: int = 3  # … and after this many failures the plan falls back to Free
    billing_worker: bool = True  # background thread: monthly charges, unfinished payments, cancellations
    billing_worker_interval: int = 300  # seconds between rounds

    billing_reminder_days: int = 3  # email this many days before a monthly charge
    billing_card_check_amount: int = 10  # AMD charged (and refunded at once) to save a new card

    # Who runs the site: shown on /about, /contacts, /terms … (the bank requires it, terms 4.10).
    # The defaults are PLACEHOLDERS: replace them in .env before going live.
    company_name: str = "ԱՁ Անուն Ազգանուն"
    company_tax_id: str = "00000000"
    company_address: str = "ՀՀ, ք. Երևան, Օրինակ փողոց 1"
    company_phone: str = "+374 00 000 000"
    company_email: str = "support@example.com"
    company_hours: str = "Երկ–Ուրբ, 10:00–19:00"

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in ("production", "prod", "live")

    @property
    def cookie_secure(self) -> bool:
        return self.auth_cookie_secure or self.is_production or self.public_base_url.startswith("https://")

    @property
    def public_origin(self) -> str:
        """scheme://host[:port] of PUBLIC_BASE_URL (CSRF origin check, CSP)."""
        u = urlsplit(self.public_base_url.strip())
        return f"{u.scheme}://{u.netloc}".lower() if u.scheme and u.netloc else ""

    @property
    def allowed_host_list(self) -> list[str]:
        hosts = [h.strip().lower() for h in self.allowed_hosts.split(",") if h.strip()]
        if hosts:
            return hosts
        if self.is_production and (host := urlsplit(self.public_base_url).hostname):
            return [host.lower()]
        return ["*"]

    def production_problems(self) -> list[str]:
        """Settings that must never reach the live server. Checked at startup when ENVIRONMENT=production."""
        problems = []
        if self.debug:
            problems.append("DEBUG must be false")
        if self.ameria_fake:
            problems.append("AMERIA_FAKE must be false (the fake bank would give plans away for free)")
        if not self.public_base_url.startswith("https://"):
            problems.append("PUBLIC_BASE_URL must be https://")
        if not self.google_redirect_uri.startswith("https://") and self.google_configured:
            problems.append("GOOGLE_REDIRECT_URI must be https://")
        if not self.instagram_redirect_uri.startswith("https://") and self.instagram_configured:
            problems.append("INSTAGRAM_REDIRECT_URI must be https://")
        for name in ("encryption_key", "totp_encryption_key"):
            if not getattr(self, name):
                problems.append(f"{name.upper()} must be set")
        if self.encryption_key and self.encryption_key == self.totp_encryption_key:
            problems.append("ENCRYPTION_KEY and TOTP_ENCRYPTION_KEY must be different keys")
        if self.email_backend not in ("smtp", "resend"):
            problems.append("EMAIL_BACKEND must be smtp or resend")
        if self.email_backend == "smtp" and not self.smtp_starttls and self.smtp_port != 465:
            problems.append("SMTP needs SMTP_STARTTLS=true (or port 465) so mail isn't sent in clear text")
        if self.db_user == "root" and not self.database_url:
            problems.append("DB_USER must not be root (create a user with rights on this database only)")
        if self.instagram_configured and not self.meta_webhook_verify_token:
            problems.append("META_WEBHOOK_VERIFY_TOKEN must be set")
        return problems

    @property
    def company_placeholder(self) -> bool:
        return self.company_tax_id.strip() in ("", "00000000") or self.company_email.endswith("@example.com")

    @property
    def ameria_url(self) -> str:
        if self.ameria_base_url.strip():
            return self.ameria_base_url.strip().rstrip("/")
        return f"{self.public_base_url.rstrip('/')}/dev/ameria" if self.ameria_fake else ""

    @property
    def billing_configured(self) -> bool:
        return self.ameria_fake or bool(self.ameria_url and self.ameria_client_id and self.ameria_username
                                        and self.ameria_password)

    @property
    def instagram_configured(self) -> bool:
        return bool(self.meta_app_id and self.meta_app_secret and self.meta_config_id)

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id.strip() and self.google_client_secret.strip())

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            return self.database_url
        return (
            f"mysql+pymysql://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
