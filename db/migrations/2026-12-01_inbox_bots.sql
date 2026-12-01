-- Schema v1.3 → v1.4 («Նամակներ ու բոտեր»: inbox + ManyChat-like automations + AI replies)
-- Run once on an existing database:  mysql -u root -p creatorly < db/migrations/2026-12-01_inbox_bots.sql
-- Nothing is deleted: legacy bot_rules columns (scope, action_type, response_text, is_active, runs_count)
-- stay; is_active is kept in sync with the new `status` by the app.

SET NAMES utf8mb4;

-- ---------- contacts ----------
ALTER TABLE contacts
  ADD COLUMN email           VARCHAR(255) NULL AFTER name,
  ADD COLUMN profile_pic_url TEXT         NULL AFTER email,
  ADD COLUMN followers_count INT UNSIGNED NULL AFTER profile_pic_url;

-- ---------- bot_rules ----------
-- trigger_type: 'comment_keyword' → 'comment' (widen, move rows, then narrow)
ALTER TABLE bot_rules
  MODIFY trigger_type ENUM('comment_keyword','comment','story_reply','dm_keyword','ai_fallback') NOT NULL;
UPDATE bot_rules SET trigger_type = 'comment' WHERE trigger_type = 'comment_keyword';
ALTER TABLE bot_rules
  MODIFY trigger_type ENUM('comment','story_reply','dm_keyword','ai_fallback') NOT NULL,
  MODIFY action_type  ENUM('send_dm','reply','send_link','handoff') NULL,
  ADD COLUMN media_mode     ENUM('specific','any','next') NULL AFTER trigger_type,
  ADD COLUMN media_id       BIGINT UNSIGNED NULL AFTER media_mode,
  ADD COLUMN match_mode     ENUM('keywords','any') NOT NULL DEFAULT 'keywords' AFTER media_id,
  ADD COLUMN config         JSON NULL AFTER response_text,
  ADD COLUMN status         ENUM('draft','active','paused') NOT NULL DEFAULT 'draft' AFTER config,
  ADD COLUMN activated_at   DATETIME NULL AFTER status,
  ADD COLUMN stats_triggered INT UNSIGNED NOT NULL DEFAULT 0 AFTER runs_count,
  ADD COLUMN stats_dm_sent   INT UNSIGNED NOT NULL DEFAULT 0 AFTER stats_triggered,
  ADD COLUMN stats_clicks    INT UNSIGNED NOT NULL DEFAULT 0 AFTER stats_dm_sent,
  ADD COLUMN stats_links     INT UNSIGNED NOT NULL DEFAULT 0 AFTER stats_clicks,
  ADD COLUMN updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER created_at,
  ADD CONSTRAINT fk_rules_media FOREIGN KEY (media_id) REFERENCES posts(id) ON DELETE SET NULL,
  ADD INDEX idx_rules_lookup (ig_account_id, status, trigger_type),
  ADD INDEX idx_rules_media (media_id);
UPDATE bot_rules SET status = IF(is_active, 'active', 'paused'), stats_triggered = runs_count;

-- ---------- conversations ----------
ALTER TABLE conversations
  ADD COLUMN bot_paused          BOOLEAN NOT NULL DEFAULT FALSE AFTER is_important,
  ADD COLUMN source_rule_id      BIGINT UNSIGNED NULL AFTER bot_paused,
  ADD COLUMN source_media_id     BIGINT UNSIGNED NULL AFTER source_rule_id,
  ADD COLUMN source_comment_text VARCHAR(500) NULL AFTER source_media_id,
  ADD CONSTRAINT fk_conv_rule  FOREIGN KEY (source_rule_id)  REFERENCES bot_rules(id) ON DELETE SET NULL,
  ADD CONSTRAINT fk_conv_media FOREIGN KEY (source_media_id) REFERENCES posts(id) ON DELETE SET NULL,
  ADD UNIQUE KEY uq_conv_contact (ig_account_id, contact_id);

-- ---------- messages ----------
ALTER TABLE messages
  MODIFY attachment_url TEXT NULL,
  ADD COLUMN message_type ENUM('text','buttons','postback','file','image','story_reply','comment_ref')
             NOT NULL DEFAULT 'text' AFTER sender,
  ADD COLUMN payload JSON NULL AFTER attachment_url,
  ADD COLUMN rule_id BIGINT UNSIGNED NULL AFTER payload,
  ADD CONSTRAINT fk_msg_rule FOREIGN KEY (rule_id) REFERENCES bot_rules(id) ON DELETE SET NULL;

-- ---------- bot_runs ----------
ALTER TABLE bot_runs
  MODIFY status ENUM('sent','queued','failed','skipped_window','skipped_limit') NOT NULL,
  ADD COLUMN contact_id    BIGINT UNSIGNED NULL AFTER conversation_id,
  ADD COLUMN ig_comment_id VARCHAR(64) NULL AFTER contact_id,
  ADD COLUMN step ENUM('comment_reply','opening_dm','follow_gate','email','final_dm','ai_reply','done')
             NOT NULL DEFAULT 'opening_dm' AFTER ig_comment_id,
  ADD COLUMN error      TEXT NULL AFTER status,
  ADD COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER created_at,
  ADD CONSTRAINT fk_runs_contact FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
  ADD UNIQUE KEY uq_runs_comment (rule_id, ig_comment_id),
  ADD INDEX idx_runs_contact (rule_id, contact_id, created_at);

-- ---------- ai_usage: per Instagram account / conversation ----------
ALTER TABLE ai_usage
  MODIFY feature ENUM('dm_classify','dm_reply','dm_suggest','bot_fallback','bot_test','receipt_scan','assistant','daily_summary') NOT NULL,
  ADD COLUMN ig_account_id   BIGINT UNSIGNED NULL AFTER user_id,
  ADD COLUMN conversation_id BIGINT UNSIGNED NULL AFTER ig_account_id,
  ADD CONSTRAINT fk_usage_account FOREIGN KEY (ig_account_id) REFERENCES ig_accounts(id) ON DELETE CASCADE,
  ADD CONSTRAINT fk_usage_conv FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL;

-- ---------- new tables ----------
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

CREATE TABLE webhook_events (
  id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  event_key    VARCHAR(191) NOT NULL UNIQUE,  -- built from Meta ids → duplicates are skipped
  payload      JSON NOT NULL,
  status       ENUM('pending','done','failed') NOT NULL DEFAULT 'pending',
  attempts     INT UNSIGNED NOT NULL DEFAULT 0,
  next_try_at  DATETIME NULL,
  error        TEXT NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  processed_at DATETIME NULL,
  INDEX idx_webhook_queue (status, next_try_at)
) ENGINE=InnoDB;
