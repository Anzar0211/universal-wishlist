from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Annotated
from uuid import uuid4

import jwt
import pytest
from conftest import MOBILE, PASSWORD, WEB, login, register
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, settings
from app.core.dependencies import CurrentUser, require_admin, require_owner
from app.core.security import refresh_digest
from app.models import RefreshSession, User


def test_register_normalization_profile_and_no_secrets(client, database):
    response = register(client, email="PERSON@example.com", organization_name=" Team ")
    assert response.status_code == 202
    user = login(client).json()["user"]
    assert user["email"] == "person@example.com"
    assert user["display_name"] == "Person"
    assert user["organization_name"] == "Team"
    assert user["platform_role"] == "user"
    assert "password" not in response.text
    with Session(database) as db:
        assert db.get(User, user["id"]).password_hash.startswith("$argon2id$")
    assert register(client).status_code == 202
    token = login(client).json()
    assert "organization_name" in token["user"]
    headers = {"Authorization": "Bearer " + token["access_token"]}
    assert client.get("/api/v1/users/me", headers=headers).json()["id"] == user["id"]
    updated = client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"organization_name": None, "display_name": " New "},
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "New"
    assert updated.json()["organization_name"] is None
    for body in (
        {"display_name": None},
        {"display_name": " "},
        {"platform_role": "admin"},
    ):
        assert (
            client.patch("/api/v1/users/me", headers=headers, json=body).status_code
            == 422
        )


def test_role_injection_validation_does_not_echo_secrets(client):
    response = register(client, password="tiny-secret", platform_role="admin")
    assert response.status_code == 422
    assert "tiny-secret" not in response.text
    assert "admin" not in response.text
    assert register(client, organization_name=" ").status_code == 422


def test_login_errors_and_access_validation(client):
    register(client)
    assert (
        login(client, password="wrong").json()
        == login(client, email="missing@example.com").json()
    )
    assert client.get("/api/v1/users/me").status_code == 401
    token = login(client).json()["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["type"] == "access"
    assert claims["exp"] - claims["iat"] == 900
    assert (
        client.get(
            "/api/v1/users/me",
            headers={"Authorization": "Bearer " + token + "tampered"},
        ).status_code
        == 401
    )
    for changes in (
        {"aud": "wrong"},
        {"iss": "wrong"},
        {"exp": 1},
        {"type": "refresh"},
        {"sub": "not-a-uuid"},
    ):
        invalid = jwt.encode(
            {**claims, **changes},
            settings.jwt_secret.get_secret_value(),
            algorithm="HS256",
        )
        assert (
            client.get(
                "/api/v1/users/me", headers={"Authorization": "Bearer " + invalid}
            ).status_code
            == 401
        )


def test_rotation_replay_and_family_isolation(client, database):
    register(client)
    first = login(client).json()
    other_device = login(client).json()
    rotated = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refresh_token"] != first["refresh_token"]
    with Session(database) as db:
        old = db.scalar(
            select(RefreshSession).where(
                RefreshSession.token_hash == refresh_digest(first["refresh_token"])
            )
        )
        successor = db.get(RefreshSession, old.replaced_by_id)
        assert old.consumed_at and successor.expires_at == old.expires_at
        assert old.token_hash != first["refresh_token"]
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": second["refresh_token"]}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": other_device["refresh_token"]},
        ).status_code
        == 200
    )


def test_logout_and_password_change(client):
    register(client)
    first, second = login(client).json(), login(client).json()
    assert (
        client.post(
            "/api/v1/auth/logout", json={"refresh_token": first["refresh_token"]}
        ).status_code
        == 204
    )
    assert (
        client.post(
            "/api/v1/auth/logout", json={"refresh_token": first["refresh_token"]}
        ).status_code
        == 204
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
        ).status_code
        == 401
    )
    headers = {"Authorization": "Bearer " + second["access_token"]}
    assert (
        client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"current_password": "wrong", "new_password": "a new long password"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"current_password": PASSWORD, "new_password": "a new long password"},
        ).status_code
        == 204
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": second["refresh_token"]}
        ).status_code
        == 401
    )
    assert login(client).status_code == 401
    assert login(client, password="a new long password").status_code == 200
    # Access tokens remain valid for their documented maximum 15-minute lifetime.
    assert client.get("/api/v1/users/me", headers=headers).status_code == 200


def test_expired_unknown_and_absent_tokens(client, database):
    register(client)
    token = login(client).json()["refresh_token"]
    with Session(database) as db:
        row = db.scalar(
            select(RefreshSession).where(
                RefreshSession.token_hash == refresh_digest(token)
            )
        )
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    for body in ({}, {"refresh_token": token}, {"refresh_token": "x" * 64}):
        assert client.post("/api/v1/auth/refresh", json=body).status_code == 401
    assert client.post("/api/v1/auth/logout", json={}).status_code == 204


def test_web_cookie_rotation_and_csrf(app):
    with TestClient(app, headers=WEB) as client:
        register(client)
        response = login(client, client_type="web")
        assert response.status_code == 200
        assert "refresh_token" not in response.json()
        assert response.json()["user"]["organization_name"] is None
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert "Path=/api/v1/auth" in cookie and "Domain=" not in cookie
        assert response.headers["cache-control"] == "no-store"
        old = client.cookies.get(settings.cookie_name)
        assert client.post("/api/v1/auth/refresh", json={}).status_code == 200
        assert client.cookies.get(settings.cookie_name) != old
        assert (
            client.post(
                "/api/v1/auth/refresh", json={"refresh_token": "x" * 64}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://attacker.example"},
                json={},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/refresh", headers={"X-CSRF-Protection": ""}, json={}
            ).status_code
            == 403
        )
        assert client.post("/api/v1/auth/logout", json={}).status_code == 204
        assert (
            "Max-Age=0"
            in client.post("/api/v1/auth/logout", json={}).headers["set-cookie"]
        )
        assert client.post("/api/v1/auth/refresh", json={}).status_code == 401


def test_csrf_missing_null_origin_forms_and_transport_bypass(app):
    with TestClient(app) as client:
        body = {
            "email": "person@example.com",
            "password": PASSWORD,
            "client_type": "web",
        }
        assert client.post("/api/v1/auth/login", json=body).status_code == 403
        for origin in (
            "null",
            "https://attacker.example",
            "http://testserver.evil.example",
        ):
            assert (
                client.post(
                    "/api/v1/auth/login",
                    headers={"Origin": origin, "X-CSRF-Protection": "1"},
                    json=body,
                ).status_code
                == 403
            )
        assert (
            client.post("/api/v1/auth/login", headers=WEB, data=body).status_code == 415
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                headers={**MOBILE, "Origin": "https://attacker.example"},
                json={**body, "client_type": "mobile"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                headers={**MOBILE, "Cookie": "wishlist_refresh_dev=old"},
                json={**body, "client_type": "mobile"},
            ).status_code
            == 403
        )


def test_production_cookie_scope_and_clear(app, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "cors_origins", ["https://app.example.test"])
    headers = {"Origin": "https://app.example.test", "X-CSRF-Protection": "1"}
    with TestClient(
        app, base_url="https://app.example.test", headers=headers
    ) as client:
        register(client)
        response = login(client, client_type="web")
        cookie = response.headers["set-cookie"]
        assert "__Secure-wishlist_refresh=" in cookie and "Secure" in cookie
        assert "Domain=" not in cookie
        assert client.post("/api/v1/auth/refresh", json={}).status_code == 200
        cleared = client.post("/api/v1/auth/logout", json={}).headers["set-cookie"]
        assert (
            "__Secure-wishlist_refresh=" in cleared and "Path=/api/v1/auth" in cleared
        )
        assert client.post("/api/v1/auth/refresh", json={}).status_code == 401


def test_cors_and_rate_limit(app):
    with TestClient(app) as client:
        response = client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": "http://testserver",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-CSRF-Protection,Content-Type",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "http://testserver"
        assert response.headers["access-control-allow-credentials"] == "true"
        bad = client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in bad.headers
        for _ in range(10):
            assert (
                client.post(
                    "/api/v1/auth/login",
                    headers=MOBILE,
                    json={
                        "email": "unknown@example.com",
                        "password": "wrong",
                        "client_type": "mobile",
                    },
                ).status_code
                == 401
            )
        limited = client.post(
            "/api/v1/auth/login",
            headers=MOBILE,
            json={
                "email": "unknown@example.com",
                "password": "wrong",
                "client_type": "mobile",
            },
        )
        assert limited.status_code == 429 and "retry-after" in limited.headers


def test_owner_and_admin_dependencies_read_current_database_role(app, client, database):
    @app.get("/api/v1/test/admin")
    def admin(user: Annotated[User, Depends(require_admin)]):
        return {"id": str(user.id)}

    @app.get("/api/v1/test/owner/{owner_id}")
    def owner(owner_id: str, user: CurrentUser):
        from uuid import UUID

        require_owner(UUID(owner_id), user)
        return {"ok": True}

    assert register(client).status_code == 202
    user = login(client).json()["user"]
    headers = {"Authorization": "Bearer " + login(client).json()["access_token"]}
    assert client.get("/api/v1/test/admin", headers=headers).status_code == 403
    assert (
        client.get("/api/v1/test/owner/" + user["id"], headers=headers).status_code
        == 200
    )
    assert (
        client.get("/api/v1/test/owner/" + str(uuid4()), headers=headers).status_code
        == 404
    )
    with database.begin() as connection:
        connection.execute(text("UPDATE users SET platform_role='admin'"))
    assert client.get("/api/v1/test/admin", headers=headers).status_code == 200
    with database.begin() as connection:
        connection.execute(text("UPDATE users SET platform_role='user'"))
    assert client.get("/api/v1/test/admin", headers=headers).status_code == 403


def test_concurrent_refresh_replay_is_committed(app, client, database):
    register(client)
    raw = login(client).json()["refresh_token"]
    barrier = Barrier(2)

    def refresh():
        with TestClient(app, headers=MOBILE) as instance:
            barrier.wait(timeout=10)
            return instance.post("/api/v1/auth/refresh", json={"refresh_token": raw})

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: refresh(), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 401]
    successor = next(
        r.json()["refresh_token"] for r in responses if r.status_code == 200
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": successor}
        ).status_code
        == 401
    )
    with Session(database) as db:
        assert all(row.revoked_at for row in db.scalars(select(RefreshSession)))


def test_database_constraints_and_migration_applied(client, database):
    register(client)
    login(client)
    with Session(database) as db:
        version = db.scalar(text("SELECT version_num FROM alembic_version"))
        assert version != "0af0758f86b3"
        row = db.scalar(select(RefreshSession))
        row.replaced_by_id = row.id
        row.consumed_at = datetime.now(UTC)
        with pytest.raises(IntegrityError):
            db.commit()


def test_configuration_rejects_unsafe_production_settings():
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            jwt_secret="short",
            postgres_db="db",
            postgres_user="user",
            postgres_password="pass",
        )
    with pytest.raises(ValueError):
        Settings(environment="production", cors_origins=["http://localhost:3000"])


def test_concurrent_registration_has_one_normalized_account(app, database):
    barrier = Barrier(2)

    def create(email):
        with TestClient(app, headers=MOBILE) as instance:
            barrier.wait(timeout=10)
            return register(instance, email=email)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(create, ["PERSON@example.com", "person@example.com"])
        )
    assert [r.status_code for r in results] == [202, 202]
    assert results[0].json() == results[1].json()
    with Session(database) as db:
        assert len(list(db.scalars(select(User)))) == 1


@pytest.mark.parametrize("violation", ["revocation", "cross_family", "consumed_pair"])
def test_refresh_constraints_reject_invalid_state(client, database, violation):
    register(client)
    login(client)
    login(client)
    with Session(database) as db:
        rows = list(db.scalars(select(RefreshSession)))
        first, second = rows
        if violation == "revocation":
            first.revoked_at = datetime.now(UTC)
        elif violation == "cross_family":
            first.consumed_at = datetime.now(UTC)
            first.replaced_by_id = second.id
        else:
            first.consumed_at = datetime.now(UTC)
        with pytest.raises(IntegrityError):
            db.commit()


def test_health_and_versioned_openapi(client):
    assert client.get("/health").json() == {"status": "ok"}
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/auth/login" in paths and "/api/v1/users/me" in paths


def test_transport_mismatch_and_missing_secret_claim(client):
    register(client)
    mismatch = login(client, client_type="web")
    assert mismatch.status_code == 400
    assert "set-cookie" not in mismatch.headers
    token = login(client).json()["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})
    del claims["exp"]
    invalid = jwt.encode(
        claims, settings.jwt_secret.get_secret_value(), algorithm="HS256"
    )
    assert (
        client.get(
            "/api/v1/users/me", headers={"Authorization": "Bearer " + invalid}
        ).status_code
        == 401
    )
