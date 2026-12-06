"""Apply one SQL migration from db/migrations/ to the MySQL database in .env.

Usage:
  .venv\\Scripts\\python.exe scripts/dev/migrate.py db/migrations/2026-12-06_auth.sql
  .venv\\Scripts\\python.exe scripts/dev/migrate.py db/migrations/2026-12-06_auth.sql --dry-run

Refuses any file outside db/migrations/. Statements run one by one; on the first error it stops
and prints which statement failed (MySQL DDL auto-commits, so earlier ones stay applied).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
sys.path.insert(0, str(ROOT))


def statements(sql: str) -> list[str]:
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    return [s.strip() for s in body.split(";") if s.strip()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("--dry-run", action="store_true", help="only print the statements")
    args = parser.parse_args()

    path = (ROOT / args.file).resolve() if not Path(args.file).is_absolute() else Path(args.file).resolve()
    if path.parent != MIGRATIONS or path.suffix != ".sql" or not path.is_file():
        print(f"refused: only .sql files directly in {MIGRATIONS} ({path})")
        return 2

    stmts = statements(path.read_text(encoding="utf-8"))
    if args.dry_run:
        for i, s in enumerate(stmts, 1):
            print(f"-- [{i}]\n{s};\n")
        return 0

    import pymysql

    from core.config import settings

    conn = pymysql.connect(host=settings.db_host, port=settings.db_port, user=settings.db_user,
                           password=settings.db_password, database=settings.db_name, charset="utf8mb4")
    try:
        with conn.cursor() as cur:
            for i, s in enumerate(stmts, 1):
                try:
                    cur.execute(s)
                except pymysql.MySQLError as e:
                    conn.rollback()
                    print(f"FAILED at statement {i}/{len(stmts)}: {e}\n{s[:300]}")
                    return 1
        conn.commit()
    finally:
        conn.close()
    print(f"ok: {path.name}, {len(stmts)} statements applied to {settings.db_name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
