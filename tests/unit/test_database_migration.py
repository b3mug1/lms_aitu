from __future__ import annotations

import pytest

from app.core.database import create_engine_and_session_factory, init_db
from app.storage.models import (
    FeedbackRequestModel,
    MoodleUserAccountModel,
    RevokedBotUserModel,
    UserPreferenceModel,
)
from scripts.migrate_sqlite_to_postgres import migrate_database


def test_postgres_engine_configures_pool_pre_ping():
    engine, _ = create_engine_and_session_factory(
        "postgresql+asyncpg://user:pass@localhost:5432/moodle_db"
    )
    try:
        assert engine.pool._pre_ping is True
        assert engine.pool.size() == 10
    finally:
        engine.sync_engine.dispose()


@pytest.mark.asyncio
async def test_migrate_database_copies_all_rows_cleanly(tmp_path):
    source_url = f"sqlite+aiosqlite:///{(tmp_path / 'src.db').as_posix()}"
    target_url = f"sqlite+aiosqlite:///{(tmp_path / 'dst.db').as_posix()}"

    src_engine, src_factory = create_engine_and_session_factory(source_url)
    try:
        await init_db(src_engine)
        async with src_factory.begin() as session:
            session.add(
                MoodleUserAccountModel(
                    telegram_user_id=101,
                    encrypted_cookie="enc-cookie",
                    user_fullname="Test Student",
                )
            )
            session.add(
                UserPreferenceModel(
                    telegram_user_id=101,
                    language="kk",
                    settings_json='{"quiet_mode":"silent"}',
                )
            )
            session.add(
                FeedbackRequestModel(
                    telegram_user_id=101,
                    category="suggestion",
                    message="Keep it up",
                    status="new",
                )
            )
            session.add(
                RevokedBotUserModel(
                    telegram_user_id=202,
                    fullname="Blocked User",
                )
            )
    finally:
        await src_engine.dispose()

    counts = await migrate_database(source_url, target_url)
    assert counts["moodle_user_accounts"] == 1
    assert counts["user_preferences"] == 1
    assert counts["feedback_requests"] == 1
    assert counts["revoked_bot_users"] == 1

    dst_engine, dst_factory = create_engine_and_session_factory(target_url)
    try:
        async with dst_factory() as session:
            acc = await session.get(MoodleUserAccountModel, 101)
            assert acc is not None
            assert acc.user_fullname == "Test Student"
            rev = await session.get(RevokedBotUserModel, 202)
            assert rev is not None
            assert rev.fullname == "Blocked User"
    finally:
        await dst_engine.dispose()
