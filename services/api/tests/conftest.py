import os
from uuid import uuid4

os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET"] = "test-only-secret-not-for-production-" + "a" * 32
os.environ["CORS_ORIGINS"] = '["http://testserver"]'
os.environ["EMAIL_DELIVERY_ENABLED"] = "false"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.session import database_url, get_db  # noqa: E402
from app.main import create_app  # noqa: E402

MOBILE = {"X-Client-Type": "mobile"}
WEB = {"Origin": "http://testserver", "X-CSRF-Protection": "1"}
PASSWORD = "a correct horse battery staple"


@pytest.fixture(scope="session")
def database():
    # Only our random schema is created/dropped. Existing application data is untouched.
    url = os.environ.get("TEST_DATABASE_URL") or database_url
    admin = create_engine(url)
    schema = "auth_test_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        url, connect_args={"options": f"-csearch_path={schema},public"}
    )
    try:
        config = Config("alembic.ini")
        config.attributes["version_table_schema"] = schema
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            command.upgrade(config, "head")
            command.downgrade(config, "base")
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def app(database):
    with database.begin() as connection:
        connection.execute(text("DELETE FROM refresh_sessions"))
        connection.execute(text("DELETE FROM users"))
    application = create_app()

    def override_db():
        with Session(database, expire_on_commit=False) as session:
            yield session

    application.dependency_overrides[get_db] = override_db
    return application


@pytest.fixture
def client(app):
    with TestClient(app, headers=MOBILE) as instance:
        yield instance


def register(client, email="person@example.com", **fields):
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": " Person ",
            **fields,
        },
    )


def login(client, email="person@example.com", password=PASSWORD, client_type="mobile"):
    return client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "client_type": client_type,
        },
    )
