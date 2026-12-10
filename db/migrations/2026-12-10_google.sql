-- Schema v1.6 → v1.7 («Sign in with Google»)
-- Run once:  .venv\Scripts\python.exe scripts\dev\migrate.py db/migrations/2026-12-10_google.sql
-- Nothing is changed in existing rows: one new empty column.

SET NAMES utf8mb4;

-- Google's permanent account id ("sub" of the ID token). NULL = Google isn't linked.
ALTER TABLE users
  ADD COLUMN google_sub VARCHAR(255) NULL AFTER email_verified_at,
  ADD UNIQUE KEY uq_users_google_sub (google_sub);
