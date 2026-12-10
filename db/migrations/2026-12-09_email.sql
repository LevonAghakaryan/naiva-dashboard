-- Schema v1.5 → v1.6 (email: verification after registration, password reset)
-- Run once:  .venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-09_email.sql
-- Nothing is deleted. Users that exist already are marked verified (they registered before this).

SET NAMES utf8mb4;

ALTER TABLE users
  ADD COLUMN email_verified_at DATETIME NULL AFTER email;

UPDATE users SET email_verified_at = NOW() WHERE email_verified_at IS NULL;

-- One-time links sent by email. Only the SHA-256 of the token is stored; used_at set = spent.
CREATE TABLE email_tokens (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  purpose    ENUM('verify','reset') NOT NULL,
  token_hash CHAR(64) NOT NULL,
  expires_at DATETIME NOT NULL,
  used_at    DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_email_tokens_hash (token_hash),
  KEY ix_email_tokens_user (user_id, purpose),
  CONSTRAINT fk_email_tokens_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
