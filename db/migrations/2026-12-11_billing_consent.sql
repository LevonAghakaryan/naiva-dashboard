-- Schema v1.8 → v1.9 (billing: keep payment records, recurring-charge consent)
-- Run once:  .venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-11_billing_consent.sql
-- Nothing is deleted.
-- 1) Ameriabank terms 3.9: card transaction records are kept 3 years. Deleting a user no longer
--    deletes their payments: user_id becomes NULL, user_email keeps who paid.
-- 2) Terms 3.12.3 / 9.4.2: a recurring charge needs the cardholder's consent. Each first payment
--    stores when, from which IP and with which exact text the user agreed; the subscription points
--    to that payment (the evidence for every monthly charge after it).

SET NAMES utf8mb4;

ALTER TABLE payments DROP FOREIGN KEY fk_payments_user;

ALTER TABLE payments
  MODIFY user_id BIGINT UNSIGNED NULL,
  ADD COLUMN user_email VARCHAR(255) NULL AFTER user_id,
  ADD COLUMN consent_at DATETIME NULL AFTER card_mask,
  ADD COLUMN consent_ip VARCHAR(45) NULL AFTER consent_at,
  ADD COLUMN consent_text VARCHAR(500) NULL AFTER consent_ip;

UPDATE payments p JOIN users u ON u.id = p.user_id SET p.user_email = u.email WHERE p.user_email IS NULL;

ALTER TABLE payments
  ADD CONSTRAINT fk_payments_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL;

ALTER TABLE subscriptions
  ADD COLUMN consent_payment_id BIGINT UNSIGNED NULL AFTER card_mask,
  ADD CONSTRAINT fk_subscriptions_consent FOREIGN KEY (consent_payment_id) REFERENCES payments(id) ON DELETE SET NULL;
