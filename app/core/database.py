from __future__ import annotations

from pathlib import Path

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for ORM models."""


def ensure_sqlite_parent_dir(database_url: str) -> None:
    """Create parent folder for file-based SQLite URLs if missing."""
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        db_path.parent.mkdir(parents=True, exist_ok=True)


def create_engine_and_session_factory(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Build async SQLAlchemy engine and session factory."""
    ensure_sqlite_parent_dir(database_url)
    url = make_url(database_url)
    engine_kwargs: dict[str, object] = {"echo": False, "future": True}
    if not url.drivername.startswith("sqlite"):
        engine_kwargs.update(
            {
                "pool_pre_ping": True,
                "pool_size": 10,
                "max_overflow": 20,
            }
        )
    engine = create_async_engine(database_url, **engine_kwargs)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":

        @event.listens_for(engine.sync_engine, "connect")
        def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA busy_timeout=5000")
            finally:
                cursor.close()

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    """Create database tables if they do not exist and ensure columns."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"]
                for column in inspect(sync_conn).get_columns("moodle_user_accounts")
            }
        )
        if "user_fullname" not in columns:
            await conn.execute(text("ALTER TABLE moodle_user_accounts ADD COLUMN user_fullname VARCHAR(255)"))
        if "user_group" not in columns:
            await conn.execute(text("ALTER TABLE moodle_user_accounts ADD COLUMN user_group VARCHAR(64)"))
        if "user_barcode" not in columns:
            await conn.execute(text("ALTER TABLE moodle_user_accounts ADD COLUMN user_barcode VARCHAR(64)"))
        if "expired_notified" not in columns:
            await conn.execute(
                text("ALTER TABLE moodle_user_accounts ADD COLUMN expired_notified BOOLEAN NOT NULL DEFAULT FALSE")
            )
        personal_columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"]
                for column in inspect(sync_conn).get_columns("personal_sync_states")
            }
        )
        if "pending_messages_json" not in personal_columns:
            await conn.execute(
                text("ALTER TABLE personal_sync_states ADD COLUMN pending_messages_json TEXT NOT NULL DEFAULT '[]'")
            )
        sync_columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("sync_state")
            }
        )
        for column in ("user_group", "user_barcode"):
            if column not in sync_columns:
                await conn.execute(text(f"ALTER TABLE sync_state ADD COLUMN {column} VARCHAR(64)"))
        for table_name, columns in (
            ("sync_state", sync_columns), ("personal_sync_states", personal_columns)
        ):
            for column in ("course_files_json", "attendance_json"):
                if column not in columns:
                    await conn.execute(
                        text(f"ALTER TABLE {table_name} ADD COLUMN {column} TEXT NOT NULL DEFAULT '{{}}'")
                    )
        device_columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("moodle_devices")
            }
        )
        if "pairing_message_id" not in device_columns:
            await conn.execute(text("ALTER TABLE moodle_devices ADD COLUMN pairing_message_id BIGINT"))
        if "snapshot_json" not in device_columns:
            add_column = "ADD COLUMN IF NOT EXISTS" if conn.dialect.name == "postgresql" else "ADD COLUMN"
            await conn.execute(text(f"ALTER TABLE moodle_devices {add_column} snapshot_json TEXT"))
