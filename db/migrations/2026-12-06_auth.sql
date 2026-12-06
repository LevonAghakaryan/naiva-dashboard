-- Schema v1.4 → v1.5 (Auth: registration, login by username or email, JWT, TOTP 2FA)
-- Run once on an existing database:  mysql -u root -p creatorly < db/migrations/2026-12-06_auth.sql
-- Nothing is deleted. Existing users (Instagram-connected, demo) get username = user<id>.

SET NAMES utf8mb4;

ALTER TABLE users
  ADD COLUMN username            VARCHAR(32) NULL AFTER id,
  ADD COLUMN is_active           TINYINT(1)  NOT NULL DEFAULT 1 AFTER timezone,
  ADD COLUMN role                ENUM('user','moderator','admin') NOT NULL DEFAULT 'user' AFTER is_active,
  ADD COLUMN token_version       INT         NOT NULL DEFAULT 0 AFTER role,
  ADD COLUMN totp_secret         TEXT        NULL AFTER token_version,
  ADD COLUMN totp_enabled        TINYINT(1)  NOT NULL DEFAULT 0 AFTER totp_secret,
  ADD COLUMN totp_last_used_step INT         NULL AFTER totp_enabled;

UPDATE users SET username = CONCAT('user', id) WHERE username IS NULL;
UPDATE users SET email = LOWER(email);

ALTER TABLE users
  MODIFY username VARCHAR(32) NOT NULL,
  ADD UNIQUE KEY uq_users_username (username);

CREATE TABLE backup_codes (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT UNSIGNED NOT NULL,
  code_hash  VARCHAR(255) NOT NULL,
  used_at    DATETIME NULL,
  KEY ix_backup_codes_user (user_id),
  CONSTRAINT fk_backup_codes_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
