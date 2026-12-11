-- Schema v1.7 → v1.8 (billing: plans, subscriptions, payments via a bank vPOS — Ameriabank first)
-- Run once:  .venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-11_billing.sql
-- Nothing is deleted. users.plan gets the 'start' value (Start / Pro / Business = the paid plans).

SET NAMES utf8mb4;

ALTER TABLE users
  MODIFY plan ENUM('free','start','pro','business') NOT NULL DEFAULT 'free';

-- Paid plans. Prices are only read on the server (the browser sends a plan code, never a price).
CREATE TABLE plans (
  code          VARCHAR(16) PRIMARY KEY,
  name          VARCHAR(40) NOT NULL,
  price_amd     DECIMAL(14,2) NOT NULL,
  period_months TINYINT UNSIGNED NOT NULL DEFAULT 1,
  sort_order    TINYINT UNSIGNED NOT NULL DEFAULT 0,
  is_active     TINYINT(1) NOT NULL DEFAULT 1
) ENGINE=InnoDB;

INSERT INTO plans (code, name, price_amd, period_months, sort_order) VALUES
  ('start',    'Start',    3000.00, 1, 1),
  ('pro',      'Pro',      6000.00, 1, 2),
  ('business', 'Business', 9000.00, 1, 3);

-- One subscription per user. card_holder_id = the saved card's id at the bank (binding), used for
-- the monthly charge; the card number itself is never stored, only the bank's mask (4083****7027).
CREATE TABLE subscriptions (
  id                    BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id               BIGINT UNSIGNED NOT NULL,
  plan_code             VARCHAR(16) NOT NULL,
  status                ENUM('active','past_due','canceled','expired') NOT NULL,
  current_period_start  DATETIME NOT NULL,
  current_period_end    DATETIME NOT NULL,
  cancel_at_period_end  TINYINT(1) NOT NULL DEFAULT 0,
  card_holder_id        VARCHAR(64) NULL,
  card_mask             VARCHAR(32) NULL,
  failed_attempts       TINYINT UNSIGNED NOT NULL DEFAULT 0,
  next_retry_at         DATETIME NULL,
  created_at            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_subscriptions_user (user_id),
  KEY ix_subscriptions_due (status, current_period_end),
  CONSTRAINT fk_subscriptions_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_subscriptions_plan FOREIGN KEY (plan_code) REFERENCES plans(code)
) ENGINE=InnoDB;

-- Every charge attempt: the first payment (initial, the user is on the bank's page) and the monthly
-- ones (renewal, charged from the saved card). provider_order_id = the OrderID sent to the bank.
CREATE TABLE payments (
  id                   BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id              BIGINT UNSIGNED NOT NULL,
  subscription_id      BIGINT UNSIGNED NULL,
  plan_code            VARCHAR(16) NOT NULL,
  kind                 ENUM('initial','renewal') NOT NULL,
  amount               DECIMAL(14,2) NOT NULL,
  currency             CHAR(3) NOT NULL DEFAULT 'AMD',
  status               ENUM('pending','paid','failed','canceled','refunded') NOT NULL DEFAULT 'pending',
  provider             VARCHAR(20) NOT NULL,
  provider_order_id    BIGINT UNSIGNED NULL,
  provider_payment_id  VARCHAR(64) NULL,
  card_holder_id       VARCHAR(64) NULL,
  card_mask            VARCHAR(32) NULL,
  error                VARCHAR(255) NULL,
  paid_at              DATETIME NULL,
  refunded_at          DATETIME NULL,
  created_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_payments_order (provider, provider_order_id),
  UNIQUE KEY uq_payments_provider_id (provider, provider_payment_id),
  KEY ix_payments_user (user_id, created_at),
  KEY ix_payments_status (status, created_at),
  CONSTRAINT fk_payments_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_payments_subscription FOREIGN KEY (subscription_id) REFERENCES subscriptions(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- Audit log + idempotency: event_key is unique, so the same thing (e.g. "payment 12 paid",
-- "renewal of subscription 3 for period X, attempt 1") is processed once, even by two processes.
CREATE TABLE payment_events (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  payment_id  BIGINT UNSIGNED NULL,
  event_key   VARCHAR(191) NOT NULL,
  type        VARCHAR(40) NOT NULL,
  payload     JSON NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_payment_events_key (event_key),
  KEY ix_payment_events_payment (payment_id),
  CONSTRAINT fk_payment_events_payment FOREIGN KEY (payment_id) REFERENCES payments(id) ON DELETE SET NULL
) ENGINE=InnoDB;
