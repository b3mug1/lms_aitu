"""Copy all application tables and rows from SQLite to PostgreSQL safely."""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import func, select, text

import app.storage.models  # noqa: F401  # Register all ORM models on Base.metadata
from app.core.database import Base, create_engine_and_session_factory, init_db


async def migrate_database(source_url: str, target_url: str, *, truncate_target: bool = False) -> dict[str, int]:
    """Copy all rows table-by-table from source_url to target_url and verify row counts."""
    source_engine, _ = create_engine_and_session_factory(source_url)
    target_engine, _ = create_engine_and_session_factory(target_url)
    counts: dict[str, int] = {}
    try:
        await init_db(target_engine)
        async with source_engine.connect() as src_conn, target_engine.begin() as dst_conn:
            is_postgres = target_engine.dialect.name == "postgresql"
            if truncate_target:
                for table in reversed(Base.metadata.sorted_tables):
                    await dst_conn.execute(table.delete())

            for table in Base.metadata.sorted_tables:
                rows = (await src_conn.execute(select(table))).mappings().all()
                existing_count = (
                    await dst_conn.execute(select(func.count()).select_from(table))
                ).scalar_one()
                if existing_count and not truncate_target:
                    raise RuntimeError(
                        f"Target table '{table.name}' already has {existing_count} rows; pass --truncate to replace."
                    )
                if rows:
                    payload = [dict(row) for row in rows]
                    for start in range(0, len(payload), 500):
                        await dst_conn.execute(table.insert(), payload[start : start + 500])

                if is_postgres:
                    pk_cols = list(table.primary_key.columns)
                    if len(pk_cols) == 1 and pk_cols[0].autoincrement is True:
                        pk_name = pk_cols[0].name
                        await dst_conn.execute(
                            text(
                                "SELECT setval("
                                "pg_get_serial_sequence(:tbl, :col), "
                                f"COALESCE((SELECT MAX({pk_name}) FROM {table.name}), 1), "
                                f"EXISTS (SELECT 1 FROM {table.name})"
                                ")"
                            ),
                            {"tbl": table.name, "col": pk_name},
                        )

                copied_count = (
                    await dst_conn.execute(select(func.count()).select_from(table))
                ).scalar_one()
                if copied_count != len(rows):
                    raise RuntimeError(
                        f"Row count mismatch for '{table.name}': source={len(rows)}, target={copied_count}"
                    )
                counts[table.name] = copied_count
    finally:
        await source_engine.dispose()
        await target_engine.dispose()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate Moodle Notifier DB from SQLite to PostgreSQL.")
    parser.add_argument("--source", required=True, help="Source SQLAlchemy async URL (e.g. sqlite+aiosqlite:///data/lms_notifier.db)")
    parser.add_argument("--target", required=True, help="Target SQLAlchemy async URL (e.g. postgresql+asyncpg://...)")
    parser.add_argument("--truncate", action="store_true", help="Clear target tables before copying")
    args = parser.parse_args(argv)

    counts = asyncio.run(migrate_database(args.source, args.target, truncate_target=args.truncate))
    for table_name, count in counts.items():
        print(f"{table_name}: {count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
