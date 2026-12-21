"""Pytest fixtures for isolated Phase 1 testing (supports PostgreSQL or SQLite)."""

from __future__ import annotations

import os
import secrets
import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _resolve_test_db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    env_test_url = os.getenv("TEST_DATABASE_URL")
    if env_test_url:
        return env_test_url
    db_file = tmp_path_factory.mktemp("twiggy_test_db") / "test.sqlite3"
    return f"sqlite:///{db_file}"


@pytest.fixture(scope="session")
def test_db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    return _resolve_test_db_url(tmp_path_factory)


@pytest.fixture(scope="session")
def alembic_config(test_db_url: str) -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    os.environ["DATABASE_URL"] = test_db_url
    os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(32)
    os.environ["APP_ENV"] = "test"
    return cfg


@pytest.fixture(scope="session")
def migrated_engine(test_db_url: str, alembic_config: Config):
    from app.config import get_settings
    from app.database.connection import create_db_engine, get_engine, get_session_factory

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()

    command.upgrade(alembic_config, "head")
    engine = create_db_engine(test_db_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(migrated_engine) -> Generator[Session, None, None]:
    """Provide a clean session per test without touching any production database."""
    TestingSession = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def clean_db(migrated_engine) -> Generator[Session, None, None]:
    """Truncate tables after test so each test runs in isolation."""
    TestingSession = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.rollback()
        if migrated_engine.dialect.name == "postgresql":
            session.execute(
                text(
                    "TRUNCATE TABLE conversation_messages, conversations, "
                    "order_items, orders, confirmations, cart_items, carts, "
                    "dishes, restaurants, user_profiles, users CASCADE"
                )
            )
        else:
            for table in (
                "conversation_messages",
                "conversations",
                "order_items",
                "orders",
                "confirmations",
                "cart_items",
                "carts",
                "dishes",
                "restaurants",
                "user_profiles",
                "users",
            ):
                session.execute(text(f"DELETE FROM {table}"))
        session.commit()
        session.close()


@pytest.fixture(scope="module")
def seeded_engine(migrated_engine):
    """Ensure the isolated test DB has the full 120/3000 catalogue seeded once per module."""
    from scripts.seed_database import seed_from_directory

    TestingSession = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    with TestingSession() as session:
        seed_from_directory(session, BACKEND_ROOT / "data")
    return migrated_engine


@pytest.fixture()
def user_clean_db(seeded_engine) -> Generator[Session, None, None]:
    """Keep seeded catalogue intact while clearing user-owned tables after each test."""
    TestingSession = sessionmaker(
        bind=seeded_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.rollback()
        if seeded_engine.dialect.name == "postgresql":
            session.execute(
                text(
                    "TRUNCATE TABLE conversation_messages, conversations, "
                    "order_items, orders, confirmations, cart_items, carts, "
                    "user_profiles, users CASCADE"
                )
            )
        else:
            for table in (
                "conversation_messages",
                "conversations",
                "order_items",
                "orders",
                "confirmations",
                "cart_items",
                "carts",
                "user_profiles",
                "users",
            ):
                session.execute(text(f"DELETE FROM {table}"))
        session.commit()
        session.close()


@pytest.fixture()
def client(migrated_engine, test_db_url: str) -> Generator[TestClient, None, None]:
    from app.config import get_settings
    from app.database.connection import get_db, get_engine, get_session_factory
    from app.main import create_app

    os.environ["DATABASE_URL"] = test_db_url
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()

    app = create_app()
    TestingSession = sessionmaker(
        bind=migrated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
