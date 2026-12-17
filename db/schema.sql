-- Creatorly — MySQL 8 schema (v1.5)
-- v1.1: + audience_online_hours, + ai_usage, + ai_messages.blocks
-- v1.2: account_daily_stats + follows/unfollows/engagement columns, + account_period_stats,
--       post_stats + reposts/follows (db/migrations/2026-11-11_instagram_v2.sql)
-- v1.3: competitors + bio/website/picture/sync state, competitor_daily_stats + follows_count,
--       competitor_posts + views/media_url/thumbnail_url, likes NULL = hidden,
--       unique (competitor_id, ig_media_id) (2026-11-14_competitors.sql)
-- v1.4: inbox & automations — bot_rules config/status/stats, conversations bot_paused/source_*,
--       messages type/payload/rule_id, bot_runs steps, contacts email, + ai_settings, + webhook_events,
--       ai_usage per account/conversation (2026-12-01_inbox_bots.sql)
-- v1.5: auth — users + username/is_active/role/token_version/totp_*, + backup_codes (2026-12-06_auth.sql)
-- utf8mb4 for Armenian text and emoji in DMs/captions

SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS creatorly CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE creatorly;

-- ========== 1. Users & Instagram accounts ==========

CREATE TABLE users (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  username      VARCHAR(32) NOT NULL UNIQUE,         -- ^[a-zA-Z0-9_]{3,32}$, never "@"
  email         VARCHAR(255) NOT NULL UNIQUE,        -- lowercase
  password_hash VARCHAR(255) NOT NULL,               -- bcrypt
  name          VARCHAR(120) NOT NULL,
  plan          ENUM('free','start','pro','business') NOT NULL DEFAULT 'free',
  timezone      VARCHAR(64) NOT NULL DEFAULT 'Asia/Yerevan',
  is_active     TINYINT(1) NOT NULL DEFAULT 1,
  role          ENUM('user','moderator','admin') NOT NULL DEFAULT 'user',
  token_version INT NOT NULL DEFAULT 0,              -- +1 invalidates every refresh token
  totp_secret   TEXT NULL,                           -- Fernet-encrypted (TOTP_ENCRYPTION_KEY)
  totp_enabled  TINYINT(1) NOT NULL DEFAULT 0,
  totp_last_used_step INT NULL,                      -- blocks replaying a TOTP code
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE backup_codes (                         -- 2FA one-time recovery codes (hash only)
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  code_hash  VARCHAR(255) NOT NULL,
  used_at    DATETIME NULL,
  KEY ix_backup_codes_user (user_id),
  CONSTRAINT fk_backup_codes_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE ig_accounts (
  id               BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id          BIGINT UNSIGNED NOT NULL,
  ig_user_id       VARCHAR(64) NOT NULL UNIQUE,
  username         VARCHAR(64) NOT NULL,
  profile_pic_url  TEXT,
  access_token     TEXT NOT NULL,            -- store encrypted (app-level)
  token_expires_at DATETIME,
  followers_count  INT UNSIGNED NOT NULL DEFAULT 0,
  media_count      INT UNSIGNED NOT NULL DEFAULT 0,
  last_synced_at   DATETIME,
  connected_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_ig_user (user_id)
) ENGINE=InnoDB;

-- ========== 2. Instagram analytics ==========
-- Instagram keeps account metrics only ~90 days, so we store a daily snapshot.

CREATE TABLE account_daily_stats (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  day           DATE NOT NULL,
  followers     INT UNSIGNED NOT NULL DEFAULT 0,   -- level, end of day
  new_follows   INT UNSIGNED NOT NULL DEFAULT 0,   -- flows for the day ↓
  unfollows     INT UNSIGNED NOT NULL DEFAULT 0,
  reach         INT UNSIGNED NOT NULL DEFAULT 0,   -- unique accounts that day
  non_follower_reach INT UNSIGNED NOT NULL DEFAULT 0,
  views         INT UNSIGNED NOT NULL DEFAULT 0,
  accounts_engaged INT UNSIGNED NOT NULL DEFAULT 0, -- unique accounts that day
  interactions  INT UNSIGNED NOT NULL DEFAULT 0,
  likes         INT UNSIGNED NOT NULL DEFAULT 0,
  comments      INT UNSIGNED NOT NULL DEFAULT 0,
  saves         INT UNSIGNED NOT NULL DEFAULT 0,
  shares        INT UNSIGNED NOT NULL DEFAULT 0,
  reposts       INT UNSIGNED NOT NULL DEFAULT 0,
  profile_views INT UNSIGNED NOT NULL DEFAULT 0,
  link_taps     INT UNSIGNED NOT NULL DEFAULT 0,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_account_day (ig_account_id, day)
) ENGINE=InnoDB;

-- Reach / accounts engaged are unique accounts: a period total can't be summed from days,
-- so it is stored per period exactly as the API returns it (fallback: daily sum).
CREATE TABLE account_period_stats (
  id                 BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id      BIGINT UNSIGNED NOT NULL,
  end_day            DATE NOT NULL,              -- last day of the period
  days               TINYINT UNSIGNED NOT NULL,  -- 7 / 30 / 90
  reach              INT UNSIGNED NOT NULL DEFAULT 0,
  non_follower_reach INT UNSIGNED NOT NULL DEFAULT 0,
  accounts_engaged   INT UNSIGNED NOT NULL DEFAULT 0,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_account_period (ig_account_id, end_day, days)
) ENGINE=InnoDB;

CREATE TABLE posts (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  ig_media_id   VARCHAR(64) NOT NULL UNIQUE,
  type          ENUM('post','carousel','reels','story') NOT NULL,
  caption       TEXT,
  permalink     VARCHAR(1024),
  thumbnail_url TEXT,
  posted_at     DATETIME NOT NULL,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  INDEX idx_posts_account_time (ig_account_id, posted_at)
) ENGINE=InnoDB;

-- Snapshots over time (stories must be captured within 24h)
CREATE TABLE post_stats (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  post_id     BIGINT UNSIGNED NOT NULL,
  captured_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  views       INT UNSIGNED NOT NULL DEFAULT 0,
  reach       INT UNSIGNED NOT NULL DEFAULT 0,
  likes       INT UNSIGNED NOT NULL DEFAULT 0,
  comments    INT UNSIGNED NOT NULL DEFAULT 0,
  saves       INT UNSIGNED NOT NULL DEFAULT 0,
  shares      INT UNSIGNED NOT NULL DEFAULT 0,
  reposts     INT UNSIGNED NOT NULL DEFAULT 0,
  follows     INT UNSIGNED NOT NULL DEFAULT 0,
  FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
  INDEX idx_post_stats (post_id, captured_at)
) ENGINE=InnoDB;

CREATE TABLE audience_stats (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  day           DATE NOT NULL,
  breakdown     ENUM('age','gender','city','country') NOT NULL,
  label         VARCHAR(100) NOT NULL,     -- '25-34', 'F', 'Yerevan'
  value         INT UNSIGNED NOT NULL,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_audience (ig_account_id, day, breakdown, label)
) ENGINE=InnoDB;

-- "When is the audience online" heatmap: weekday x hour
CREATE TABLE audience_online_hours (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  day           TINYINT UNSIGNED NOT NULL,   -- 0 = Monday … 6 = Sunday
  hour          TINYINT UNSIGNED NOT NULL,   -- 0 … 23 (account timezone)
  value         INT UNSIGNED NOT NULL DEFAULT 0,  -- online followers
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_online_hour (ig_account_id, day, hour),
  CHECK (day <= 6),
  CHECK (hour <= 23)
) ENGINE=InnoDB;

-- ========== 3. Inbox & bots ==========

CREATE TABLE contacts (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  ig_scoped_id  VARCHAR(64) NOT NULL,       -- Instagram-scoped user id
  username      VARCHAR(64),
  name          VARCHAR(120),
  email         VARCHAR(255),               -- asked by an automation (email step)
  profile_pic_url TEXT,
  followers_count INT UNSIGNED,
  type          ENUM('person','brand') NOT NULL DEFAULT 'person',
  notes         TEXT,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_contact (ig_account_id, ig_scoped_id)
) ENGINE=InnoDB;

-- Automations (ManyChat-like). Steps live in `config` JSON (validated in the app):
-- {"comment_reply":{enabled,variants[]}, "opening_dm":{enabled,text,button}, "follow_gate":{enabled,text,button},
--  "email":{enabled,question,invalid}, "final_dm":{text,url,button}}
-- Legacy columns scope/action_type/response_text/runs_count are unused; is_active mirrors status='active'.
CREATE TABLE bot_rules (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL,
  name          VARCHAR(120) NOT NULL,
  trigger_type  ENUM('comment','story_reply','dm_keyword','ai_fallback') NOT NULL,
  media_mode    ENUM('specific','any','next') NULL,   -- comment / story_reply only
  media_id      BIGINT UNSIGNED NULL,                 -- 'specific'; filled automatically for 'next'
  match_mode    ENUM('keywords','any') NOT NULL DEFAULT 'keywords',
  keywords      JSON,                       -- ["գին","price"]
  scope         ENUM('all','reels','posts','stories','dm') NOT NULL DEFAULT 'all',
  action_type   ENUM('send_dm','reply','send_link','handoff') NULL,
  response_text TEXT,
  config        JSON,
  status        ENUM('draft','active','paused') NOT NULL DEFAULT 'draft',
  activated_at  DATETIME NULL,              -- 'next' mode: first post after this moment
  is_active     BOOLEAN NOT NULL DEFAULT TRUE,
  runs_count    INT UNSIGNED NOT NULL DEFAULT 0,
  stats_triggered INT UNSIGNED NOT NULL DEFAULT 0,
  stats_dm_sent   INT UNSIGNED NOT NULL DEFAULT 0,
  stats_clicks    INT UNSIGNED NOT NULL DEFAULT 0,
  stats_links     INT UNSIGNED NOT NULL DEFAULT 0,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  CONSTRAINT fk_rules_media FOREIGN KEY (media_id) REFERENCES posts(id) ON DELETE SET NULL,
  INDEX idx_rules_lookup (ig_account_id, status, trigger_type),
  INDEX idx_rules_media (media_id)
) ENGINE=InnoDB;

CREATE TABLE conversations (
  id                BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id     BIGINT UNSIGNED NOT NULL,
  contact_id        BIGINT UNSIGNED NOT NULL,
  ig_thread_id      VARCHAR(128),
  category          ENUM('collab','question','feedback','other') NOT NULL DEFAULT 'other',
  status            ENUM('open','waiting','closed') NOT NULL DEFAULT 'open',
  is_important      BOOLEAN NOT NULL DEFAULT FALSE,
  bot_paused        BOOLEAN NOT NULL DEFAULT FALSE,   -- «Բոտ» toggle: no automations, no AI
  source_rule_id    BIGINT UNSIGNED NULL,             -- started by this automation
  source_media_id   BIGINT UNSIGNED NULL,
  source_comment_text VARCHAR(500) NULL,
  unread_count      INT UNSIGNED NOT NULL DEFAULT 0,
  last_message_at   DATETIME,
  window_expires_at DATETIME,               -- 24h messaging window
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
  CONSTRAINT fk_conv_rule  FOREIGN KEY (source_rule_id)  REFERENCES bot_rules(id) ON DELETE SET NULL,
  CONSTRAINT fk_conv_media FOREIGN KEY (source_media_id) REFERENCES posts(id) ON DELETE SET NULL,
  UNIQUE KEY uq_conv_contact (ig_account_id, contact_id),
  INDEX idx_conv_list (ig_account_id, status, last_message_at)
) ENGINE=InnoDB;

CREATE TABLE messages (
  id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  conversation_id BIGINT UNSIGNED NOT NULL,
  ig_message_id   VARCHAR(128) UNIQUE,
  direction       ENUM('in','out') NOT NULL,
  sender          ENUM('contact','user','bot','ai') NOT NULL,
  message_type    ENUM('text','buttons','postback','file','image','story_reply','comment_ref') NOT NULL DEFAULT 'text',
  body            TEXT,
  attachment_url  TEXT,
  payload         JSON,                     -- buttons / postback payload / file {name,size,mime}
  rule_id         BIGINT UNSIGNED NULL,     -- sent by this automation
  sent_at         DATETIME NOT NULL,
  FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
  CONSTRAINT fk_msg_rule FOREIGN KEY (rule_id) REFERENCES bot_rules(id) ON DELETE SET NULL,
  INDEX idx_msg_conv (conversation_id, sent_at)
) ENGINE=InnoDB;

CREATE TABLE bot_runs (
  id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  rule_id         BIGINT UNSIGNED NOT NULL,
  conversation_id BIGINT UNSIGNED,
  contact_id      BIGINT UNSIGNED NULL,
  ig_comment_id   VARCHAR(64) NULL,         -- the same comment is never processed twice
  step            ENUM('comment_reply','opening_dm','follow_gate','email','final_dm','ai_reply','done') NOT NULL DEFAULT 'opening_dm',
  status          ENUM('sent','queued','failed','skipped_window','skipped_limit') NOT NULL,
  error           TEXT NULL,                -- API error (never tokens)
  created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (rule_id) REFERENCES bot_rules(id) ON DELETE CASCADE,
  FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL,
  CONSTRAINT fk_runs_contact FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
  UNIQUE KEY uq_runs_comment (rule_id, ig_comment_id),
  INDEX idx_runs_contact (rule_id, contact_id, created_at),
  INDEX idx_runs_time (rule_id, created_at)   -- also used for the 200/hour limit
) ENGINE=InnoDB;

-- AI replies settings (one row per Instagram account)
CREATE TABLE ai_settings (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ig_account_id BIGINT UNSIGNED NOT NULL UNIQUE,
  enabled       BOOLEAN NOT NULL DEFAULT FALSE,
  about         TEXT,
  prices        TEXT,
  faq           JSON,                        -- [{"q": "...", "a": "..."}]
  tone          ENUM('du','duq') NOT NULL DEFAULT 'du',
  emojis        BOOLEAN NOT NULL DEFAULT TRUE,
  handoff       JSON,                        -- ["collab","complaint","unsure"]
  language_mode ENUM('auto','hy') NOT NULL DEFAULT 'auto',
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Instagram webhooks: stored first (dedup by event_key), processed in the background with retries
CREATE TABLE webhook_events (
  id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  event_key    VARCHAR(191) NOT NULL UNIQUE,
  payload      JSON NOT NULL,
  status       ENUM('pending','done','failed') NOT NULL DEFAULT 'pending',
  attempts     INT UNSIGNED NOT NULL DEFAULT 0,
  next_try_at  DATETIME NULL,
  error        TEXT NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  processed_at DATETIME NULL,
  INDEX idx_webhook_queue (status, next_try_at)
) ENGINE=InnoDB;

-- ========== 4. Finance ==========

CREATE TABLE categories (
  id      BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id BIGINT UNSIGNED,                   -- NULL = default category for everyone
  name    VARCHAR(80) NOT NULL,
  type    ENUM('income','expense') NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE deals (
  id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id      BIGINT UNSIGNED NOT NULL,
  contact_id   BIGINT UNSIGNED,
  brand_name   VARCHAR(120) NOT NULL,
  deliverables VARCHAR(255),                 -- '2 Reels + 3 stories'
  amount       DECIMAL(14,2) NOT NULL DEFAULT 0,
  currency     CHAR(3) NOT NULL DEFAULT 'AMD',
  stage        ENUM('negotiation','contract','in_progress','paid','lost') NOT NULL DEFAULT 'negotiation',
  due_date     DATE,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE SET NULL,
  INDEX idx_deals_stage (user_id, stage)
) ENGINE=InnoDB;

CREATE TABLE transactions (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id     BIGINT UNSIGNED NOT NULL,
  deal_id     BIGINT UNSIGNED,
  category_id BIGINT UNSIGNED,
  type        ENUM('income','expense') NOT NULL,
  amount      DECIMAL(14,2) NOT NULL,
  currency    CHAR(3) NOT NULL DEFAULT 'AMD',
  description VARCHAR(255),
  status      ENUM('paid','pending') NOT NULL DEFAULT 'paid',
  source      ENUM('manual','csv','receipt_scan') NOT NULL DEFAULT 'manual',
  receipt_url VARCHAR(1024),
  occurred_at DATE NOT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY (deal_id) REFERENCES deals(id) ON DELETE SET NULL,
  FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL,
  INDEX idx_tx_user_date (user_id, occurred_at)
) ENGINE=InnoDB;

-- ========== 5. Competitors (public data only) ==========

CREATE TABLE competitors (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  username   VARCHAR(64) NOT NULL,
  ig_user_id VARCHAR(64),
  name       VARCHAR(120),
  biography  TEXT,
  website    VARCHAR(255),
  profile_picture_url TEXT,
  added_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_synced_at DATETIME,
  sync_error VARCHAR(255),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  UNIQUE KEY uq_competitor (user_id, username)
) ENGINE=InnoDB;

CREATE TABLE competitor_daily_stats (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  competitor_id BIGINT UNSIGNED NOT NULL,
  day           DATE NOT NULL,
  followers     INT UNSIGNED NOT NULL,
  follows_count INT UNSIGNED,
  media_count   INT UNSIGNED NOT NULL,
  FOREIGN KEY (competitor_id) REFERENCES competitors(id) ON DELETE CASCADE,
  UNIQUE KEY uq_comp_day (competitor_id, day)
) ENGINE=InnoDB;

CREATE TABLE competitor_posts (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  competitor_id BIGINT UNSIGNED NOT NULL,
  ig_media_id   VARCHAR(64) NOT NULL,
  type          ENUM('post','carousel','reels') NOT NULL,
  caption       TEXT,
  permalink     VARCHAR(1024),
  media_url     TEXT,
  thumbnail_url TEXT,
  likes         INT UNSIGNED,                    -- NULL: the owner hides like counts
  comments      INT UNSIGNED NOT NULL DEFAULT 0,
  views         INT UNSIGNED,                    -- NULL: not returned
  is_collab       BOOLEAN NOT NULL DEFAULT 0,    -- marked by the user (the API doesn't say)
  manual_likes    INT UNSIGNED,                  -- typed by the user for a collab; NULL: use Instagram's
  manual_comments INT UNSIGNED,
  collab_with     VARCHAR(255),                  -- collaborators' usernames typed by the user: "a,b"
  posted_at     DATETIME NOT NULL,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (competitor_id) REFERENCES competitors(id) ON DELETE CASCADE,
  UNIQUE KEY uq_comp_media (competitor_id, ig_media_id),
  INDEX idx_comp_posts (competitor_id, posted_at)
) ENGINE=InnoDB;

-- ========== 6. AI assistant ==========

CREATE TABLE ai_chats (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  title      VARCHAR(200),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE ai_messages (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  chat_id    BIGINT UNSIGNED NOT NULL,
  role       ENUM('user','assistant') NOT NULL,
  content    MEDIUMTEXT NOT NULL,           -- plain text (also used as context for the model)
  blocks     JSON,                          -- structured reply: KPI cards, lists, action buttons
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (chat_id) REFERENCES ai_chats(id) ON DELETE CASCADE,
  INDEX idx_ai_msg (chat_id, created_at)
) ENGINE=InnoDB;

-- Daily AI summaries shown on Overview / Finance / Competitors pages
CREATE TABLE ai_insights (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  section    ENUM('overview','analytics','finance','competitors','inbox') NOT NULL,
  body       TEXT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_insights (user_id, section, created_at)
) ENGINE=InnoDB;

-- Every Claude API call: cost tracking and per-plan limits
CREATE TABLE ai_usage (
  id                 BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id            BIGINT UNSIGNED NOT NULL,
  ig_account_id      BIGINT UNSIGNED NULL,
  conversation_id    BIGINT UNSIGNED NULL,
  feature            ENUM('dm_classify','dm_reply','dm_suggest','bot_fallback','bot_test','receipt_scan','assistant','daily_summary') NOT NULL,
  model              VARCHAR(64) NOT NULL,      -- 'claude-haiku-5-5', 'claude-sonnet-5-5'
  input_tokens       INT UNSIGNED NOT NULL DEFAULT 0,
  output_tokens      INT UNSIGNED NOT NULL DEFAULT 0,
  cache_read_tokens  INT UNSIGNED NOT NULL DEFAULT 0,
  cache_write_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  is_batch           BOOLEAN NOT NULL DEFAULT FALSE,
  cost_usd           DECIMAL(12,6) NOT NULL DEFAULT 0,
  created_at         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_usage_account FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  CONSTRAINT fk_usage_conv FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL,
  INDEX idx_ai_usage (user_id, created_at)
) ENGINE=InnoDB;

-- Default categories
INSERT INTO categories (user_id, name, type) VALUES
 (NULL,'Համագործակցություն','income'),(NULL,'Գովազդ','income'),(NULL,'Affiliate','income'),(NULL,'Այլ եկամուտ','income'),
 (NULL,'Տեխնիկա','expense'),(NULL,'Աշխատավարձ','expense'),(NULL,'Ծրագրեր','expense'),(NULL,'Տրանսպորտ','expense'),(NULL,'Այլ ծախս','expense');
