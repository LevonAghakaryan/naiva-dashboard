"""All SQLAlchemy models. Import from here so every table is registered on Base.metadata."""
from app.models.analytics import (
    AccountDailyStats,
    AccountPeriodStats,
    AudienceOnlineHours,
    AudienceStats,
    Post,
    PostStats,
)
from app.models.backup_code import BackupCode
from app.models.billing import Payment, PaymentEvent, Plan, Subscription
from app.models.email_token import EmailToken
from app.models.security import Passkey, RefreshToken
from app.models.competitor import Competitor, CompetitorDailyStats, CompetitorPost
from app.models.finance import Category, Deal, Transaction
from app.models.ig_account import IgAccount
from app.models.inbox import (
    AiSettings,
    AiUsage,
    BotRule,
    BotRun,
    Contact,
    Conversation,
    Message,
    WebhookEvent,
)
from app.models.user import User

__all__ = [
    "Contact",
    "Conversation",
    "Message",
    "BotRule",
    "BotRun",
    "AiSettings",
    "AiUsage",
    "WebhookEvent",
    "User",
    "BackupCode",
    "Plan",
    "Subscription",
    "Payment",
    "PaymentEvent",
    "EmailToken",
    "RefreshToken",
    "Passkey",
    "IgAccount",
    "AccountDailyStats",
    "AccountPeriodStats",
    "Post",
    "PostStats",
    "AudienceStats",
    "AudienceOnlineHours",
    "Category",
    "Deal",
    "Transaction",
    "Competitor",
    "CompetitorDailyStats",
    "CompetitorPost",
]
