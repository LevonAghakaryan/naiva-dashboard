-- Security (2026-12-24): refresh token rotation + passkeys
-- Run once:  .venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-24_security.sql
-- Only new tables; nothing existing is changed or deleted.

SET NAMES utf8mb4;

-- Every issued refresh token. A used one coming back = stolen → its family (login session) is revoked.
CREATE TABLE refresh_tokens (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id     BIGINT UNSIGNED NOT NULL,
  family      VARCHAR(32) NOT NULL,
  jti_hash    CHAR(64) NOT NULL,
  expires_at  DATETIME NOT NULL,
  used_at     DATETIME NULL,
  revoked_at  DATETIME NULL,
  ip          VARCHAR(45) NULL,
  user_agent  VARCHAR(255) NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_refresh_tokens_jti (jti_hash),
  KEY ix_refresh_tokens_user (user_id),
  KEY ix_refresh_tokens_family (family),
  CONSTRAINT fk_refresh_tokens_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- WebAuthn credentials (passkeys).
CREATE TABLE passkeys (
  id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id        BIGINT UNSIGNED NOT NULL,
  credential_id  VARCHAR(512) NOT NULL,
  public_key     BLOB NOT NULL,
  sign_count     BIGINT NOT NULL DEFAULT 0,
  transports     VARCHAR(255) NULL,
  name           VARCHAR(64) NOT NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_used_at   DATETIME NULL,
  UNIQUE KEY uq_passkeys_credential (credential_id),
  KEY ix_passkeys_user (user_id),
  CONSTRAINT fk_passkeys_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
