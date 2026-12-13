import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from conftest import MOBILE, WEB, login, register
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.security import refresh_digest
from app.models import EmailOutbox, EmailVerificationToken, RefreshSession, User
from app.services import verification
from app.workers import email as worker

ACK = {
    "status": "accepted",
    "message": "If applicable, check your email or sign in to continue.",
}
CONFIRM = "/api/v1/auth/email-verification/confirm"
RESEND = "/api/v1/auth/email-verification/resend"


@pytest.fixture
def mail_enabled(monkeypatch):
    # No real provider/network use: tests inject a capture sender into the worker.
    for key, value in {
        "email_delivery_enabled": True,
        "email_payload_encryption_key": SecretStr(Fernet.generate_key().decode()),
        "smtp_host": "localhost",
        "smtp_security": "none",
        "email_from": "verify@example.com",
        "web_base_url": "https://app.example.com",
        "email_daily_send_budget": 250,
    }.items():
        monkeypatch.setattr(settings, key, value)


def payload(database, email="person@example.com"):
    with Session(database) as db:
        job = db.scalar(
            select(EmailOutbox)
            .join(EmailVerificationToken)
            .where(EmailVerificationToken.email_snapshot == email)
            .order_by(EmailVerificationToken.created_at.desc())
            .limit(1)
        )
        assert job is not None and job.encrypted_payload
        value = json.loads(
            verification.payload_cipher().decrypt(job.encrypted_payload.encode())
        )
        assert value["token"] not in job.encrypted_payload
        return value


def advance(monkeypatch, seconds=61):
    future = verification.now_utc() + timedelta(seconds=seconds)
    monkeypatch.setattr(verification, "now_utc", lambda: future)


def test_registration_uniform_and_duplicate_is_noop(client, database, mail_enabled):
    new = register(client, organization_name="Original")
    assert new.status_code == 202 and new.json() == ACK
    original = payload(database)
    duplicate = register(
        client, password="an entirely different password", display_name="Changed"
    )
    assert duplicate.status_code == 202 and duplicate.json() == ACK
    assert payload(database) == original
    assert login(client).status_code == 200
    assert login(client, password="an entirely different password").status_code == 401
    state = login(client).json()["user"]
    assert (
        state["organization_name"] == "Original" and state["display_name"] == "Person"
    )
    assert state["email_verified_at"] is None
    assert "set-cookie" not in new.headers
    assert original["token"] not in new.text
    with Session(database) as db:
        assert db.scalar(select(func.count()).select_from(EmailVerificationToken)) == 1
        row = db.get(EmailVerificationToken, UUID(original["token_id"]))
        assert row.token_hash == refresh_digest(original["token"])
        assert (row.expires_at - row.created_at).total_seconds() == 3600


def test_confirm_is_bound_single_use_and_updates_all_auth_responses(
    client, database, mail_enabled
):
    register(client)
    value = payload(database)
    before = login(client).json()
    response = client.post(CONFIRM, json={"token": value["token"]})
    assert response.status_code == 204 and response.content == b""
    assert (
        "set-cookie" not in response.headers
        and response.headers["cache-control"] == "no-store"
    )
    headers = {"Authorization": "Bearer " + before["access_token"]}
    assert client.get("/api/v1/users/me", headers=headers).json()["email_verified_at"]
    assert client.patch(
        "/api/v1/users/me", headers=headers, json={"display_name": "Verified"}
    ).json()["email_verified_at"]
    assert login(client).json()["user"]["email_verified_at"]
    rotated = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": before["refresh_token"]}
    )
    assert rotated.status_code == 200 and rotated.json()["user"]["email_verified_at"]
    assert (
        client.post(CONFIRM, json={"token": value["token"]}).json()["error"]["code"]
        == "INVALID_VERIFICATION_TOKEN"
    )
    with Session(database) as db:
        token = db.get(EmailVerificationToken, UUID(value["token_id"]))
        user = db.get(User, token.user_id)
        assert token.consumed_at == user.email_verified_at and token.revoked_at is None
        job = db.get(EmailOutbox, UUID(value["job_id"]))
        assert job.status == "suppressed" and job.encrypted_payload is None


def test_expiry_and_unknown_revoked_snapshot_mismatch(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    old = payload(database)
    assert client.post(CONFIRM, json={"token": "x" * 64}).status_code == 400
    advance(monkeypatch)
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    current = payload(database)
    assert client.post(CONFIRM, json={"token": old["token"]}).status_code == 400
    with database.begin() as db:
        db.execute(text("UPDATE users SET email='changed@example.com'"))
    assert client.post(CONFIRM, json={"token": current["token"]}).status_code == 400
    with database.begin() as db:
        db.execute(text("UPDATE users SET email='person@example.com'"))
    advance(monkeypatch, 3601)
    expired = client.post(CONFIRM, json={"token": current["token"]})
    assert (
        expired.status_code == 410
        and expired.json()["error"]["code"] == "VERIFICATION_TOKEN_EXPIRED"
    )
    with Session(database) as db:
        assert db.scalar(select(User.email_verified_at)) is None


def test_resend_cooldown_unknown_verified_and_disabled_are_uniform(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    first = payload(database)
    for email in ["missing@example.com", "person@example.com"]:
        response = client.post(RESEND, json={"email": email})
        assert response.status_code == 202 and response.json() == ACK
    assert payload(database) == first
    assert client.post(CONFIRM, json={"token": first["token"]}).status_code == 204
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    duplicate = register(client)
    assert duplicate.status_code == 202 and duplicate.json() == ACK
    monkeypatch.setattr(settings, "email_delivery_enabled", False)
    assert register(client, email="disabled@example.com").json() == ACK
    assert client.post(RESEND, json={"email": "disabled@example.com"}).json() == ACK
    with Session(database) as db:
        assert db.scalar(select(func.count()).select_from(EmailVerificationToken)) == 1
        assert (
            db.scalar(
                select(User).where(User.email == "disabled@example.com")
            ).email_verified_at
            is None
        )


def test_quota_and_queue_failure_preserve_predecessor(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    original = payload(database)
    advance(monkeypatch)
    monkeypatch.setattr(settings, "email_daily_send_budget", 3)
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    assert payload(database) == original
    monkeypatch.setattr(settings, "email_daily_send_budget", 250)
    original_cipher = verification.payload_cipher

    class FailingCipher:
        def encrypt(self, value):
            raise ValueError("simulated queue failure")

    monkeypatch.setattr(verification, "payload_cipher", lambda: FailingCipher())
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    assert register(client, email="queue-failed@example.com").json() == ACK
    monkeypatch.setattr(verification, "payload_cipher", original_cipher)
    assert payload(database) == original
    assert client.post(CONFIRM, json={"token": original["token"]}).status_code == 204
    assert login(client, email="queue-failed@example.com").status_code == 200


def test_successful_resend_revokes_and_suppresses_old(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    old = payload(database)
    advance(monkeypatch)
    assert (
        client.post(RESEND, json={"email": " PERSON@example.com "}).status_code == 202
    )
    new = payload(database)
    assert new["token"] != old["token"]
    with Session(database) as db:
        assert db.get(EmailVerificationToken, UUID(old["token_id"])).revoked_at
        old_job = db.get(EmailOutbox, UUID(old["job_id"]))
        assert old_job.status == "suppressed" and old_job.encrypted_payload is None
    assert client.post(CONFIRM, json={"token": old["token"]}).status_code == 400
    assert client.post(CONFIRM, json={"token": new["token"]}).status_code == 204


def race(app, operations):
    barrier = Barrier(len(operations))

    def run(operation):
        with TestClient(app, headers=MOBILE) as client:
            barrier.wait(timeout=10)
            return operation(client)

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(run, operations))


def test_concurrent_confirmation_consumes_once(app, client, database, mail_enabled):
    register(client)
    raw = payload(database)["token"]
    responses = race(app, [lambda c: c.post(CONFIRM, json={"token": raw})] * 2)
    assert sorted(r.status_code for r in responses) == [204, 400]
    with Session(database) as db:
        assert db.scalar(select(func.count()).select_from(RefreshSession)) == 0


def test_concurrent_resend_issues_one_replacement(
    app, client, database, mail_enabled, monkeypatch
):
    register(client)
    old = payload(database)
    advance(monkeypatch)
    responses = race(
        app, [lambda c: c.post(RESEND, json={"email": "person@example.com"})] * 2
    )
    assert all(r.status_code == 202 and r.json() == ACK for r in responses)
    with Session(database) as db:
        tokens = list(db.scalars(select(EmailVerificationToken)))
        assert len(tokens) == 2
        assert sum(t.revoked_at is None and t.consumed_at is None for t in tokens) == 1
    assert client.post(CONFIRM, json={"token": old["token"]}).status_code == 400
    assert (
        client.post(CONFIRM, json={"token": payload(database)["token"]}).status_code
        == 204
    )


def test_resend_vs_confirmation_has_serial_outcome(
    app, client, database, mail_enabled, monkeypatch
):
    register(client)
    old = payload(database)
    advance(monkeypatch)
    results = race(
        app,
        [
            lambda c: c.post(CONFIRM, json={"token": old["token"]}),
            lambda c: c.post(RESEND, json={"email": "person@example.com"}),
        ],
    )
    assert results[1].status_code == 202 and results[0].status_code in [204, 400]
    with Session(database) as db:
        user = db.scalar(select(User))
        active = list(
            db.scalars(
                select(EmailVerificationToken).where(
                    EmailVerificationToken.consumed_at.is_(None),
                    EmailVerificationToken.revoked_at.is_(None),
                )
            )
        )
        if results[0].status_code == 204:
            assert user.email_verified_at and not active
        else:
            assert user.email_verified_at is None and len(active) == 1


def test_limits_public_responses_and_forbidden_fields(
    app, client, database, mail_enabled, monkeypatch
):
    monkeypatch.setattr(settings, "verification_resend_ip_hourly_limit", 2)
    register(client)
    for email in ["person@example.com", "missing@example.com"]:
        assert client.post(RESEND, json={"email": email}).json() == ACK
    limited = client.post(RESEND, json={"email": "another@example.com"})
    assert limited.status_code == 429 and limited.headers["retry-after"] == "3600"
    token = payload(database)["token"]
    response = client.post(CONFIRM, json={"token": token, "email_verified_at": "yes"})
    assert response.status_code == 422 and token not in response.text
    assert client.get(CONFIRM).status_code == 405
    access = login(client).json()["access_token"]
    for body in [
        {"email": "substitute@example.com"},
        {"email_verified_at": "2026-01-01T00:00:00Z"},
    ]:
        assert (
            client.patch(
                "/api/v1/users/me",
                headers={"Authorization": "Bearer " + access},
                json=body,
            ).status_code
            == 422
        )
    with TestClient(app) as browser:
        assert browser.post(CONFIRM, json={"token": token}).status_code == 403
        assert (
            browser.post(CONFIRM, headers=WEB, json={"token": token}).status_code == 204
        )


def test_invitation_context_fails_closed_until_invitation_feature(client, database):
    response = register(client, invitation_token="x" * 64)
    assert (
        response.status_code == 404
        and response.json()["error"]["code"] == "INVITATION_INVALID"
    )
    with Session(database) as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_worker_sends_encrypted_job_and_clears_payload(client, database, mail_enabled):
    register(client)
    value = payload(database)
    captured = []
    factory = sessionmaker(database, expire_on_commit=False)
    assert worker.process_one(factory, captured.append)
    assert len(captured) == 1
    assert captured[0]["To"] == "person@example.com"
    assert "/verify-email#token=" + value["token"] in captured[0].get_content()
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(value["job_id"]))
        assert job.status == "sent" and job.encrypted_payload is None and job.sent_at
        assert db.scalar(select(User.email_verified_at)) is None
    assert client.post(CONFIRM, json={"token": value["token"]}).status_code == 204


def test_worker_failure_retry_and_stale_claim(client, database, mail_enabled):
    register(client)
    value = payload(database)
    factory = sessionmaker(database, expire_on_commit=False)

    def fail(message):
        raise OSError("private provider details must not be stored")

    assert worker.process_one(factory, fail)
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(value["job_id"]))
        assert job.status == "queued" and job.attempt_count == 1
        assert job.last_error_code == "SMTP_DELIVERY_FAILED" and job.encrypted_payload
        assert job.next_attempt_at > datetime.now(UTC)
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    job_id, claim = worker.claim_job(factory)
    with Session(database) as db:
        job = db.get(EmailOutbox, job_id)
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    _, new_claim = worker.claim_job(factory)
    assert new_claim != claim
    worker.complete_job(factory, job_id, claim)
    with Session(database) as db:
        assert db.get(EmailOutbox, job_id).status == "sending"
    assert client.post(CONFIRM, json={"token": value["token"]}).status_code == 204
    assert worker.prepare_message(factory, job_id, new_claim) is None


def test_database_snapshot_immutability_and_one_outstanding(
    client, database, mail_enabled
):
    register(client)
    value = payload(database)
    with Session(database) as db:
        token = db.get(EmailVerificationToken, UUID(value["token_id"]))
        token.email_snapshot = "changed@example.com"
        with pytest.raises(IntegrityError):
            db.commit()
    with Session(database) as db:
        original = db.get(EmailVerificationToken, UUID(value["token_id"]))
        db.add(
            EmailVerificationToken(
                user_id=original.user_id,
                email_snapshot=original.email_snapshot,
                token_hash=refresh_digest("another" * 10),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()


def test_forward_migration_preserves_existing_unverified_accounts(database):
    # A separate schema tests the forward path with pre-verification user data.
    schema = "verification_upgrade_" + uuid4().hex
    user_id = uuid4()
    with database.connect() as connection:
        previous = connection.scalar(text("SELECT current_schema()"))
        connection.commit()
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET search_path TO "{schema}", public'))
        connection.commit()
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        config.attributes["version_table_schema"] = schema
        try:
            command.upgrade(config, "95f98a3bde87")
            connection.execute(
                text(
                    "INSERT INTO users (id,email,password_hash,display_name) VALUES (:id,'legacy@example.com','existing-hash','Legacy')"
                ),
                {"id": user_id},
            )
            connection.commit()
            command.upgrade(config, "head")
            row = connection.execute(
                text("SELECT password_hash,email_verified_at FROM users WHERE id=:id"),
                {"id": user_id},
            ).one()
            assert (
                row.password_hash == "existing-hash" and row.email_verified_at is None
            )
            connection.commit()
        finally:
            connection.rollback()
            connection.execute(text(f'SET search_path TO "{previous}", public'))
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            connection.commit()


def test_outbox_insert_failure_rolls_back_resend_revocation(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    original = payload(database)
    advance(monkeypatch)

    def fail_insert(mapper, connection, target):
        raise IntegrityError("simulated outbox insert", {}, Exception("unavailable"))

    event.listen(EmailOutbox, "before_insert", fail_insert)
    try:
        response = client.post(RESEND, json={"email": "person@example.com"})
        assert response.status_code == 202 and response.json() == ACK
    finally:
        event.remove(EmailOutbox, "before_insert", fail_insert)
    with Session(database) as db:
        row = db.get(EmailVerificationToken, UUID(original["token_id"]))
        assert row.revoked_at is None and row.consumed_at is None
        assert db.scalar(select(func.count()).select_from(EmailVerificationToken)) == 1
    assert payload(database) == original
    assert client.post(CONFIRM, json={"token": original["token"]}).status_code == 204


def test_hourly_suppression_preserves_latest_token(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    for _ in range(2):
        advance(monkeypatch)
        assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    third = payload(database)
    advance(monkeypatch)
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    assert payload(database) == third
    assert client.post(CONFIRM, json={"token": third["token"]}).status_code == 204


def test_confirmation_does_not_verify_the_logged_in_wrong_account(
    app, client, database, mail_enabled
):
    register(client)
    alice_token = payload(database)["token"]
    register(client, email="bob@example.com")
    bob = login(client, email="bob@example.com").json()
    response = client.post(
        CONFIRM,
        json={"token": alice_token},
        headers={"Authorization": "Bearer " + bob["access_token"]},
    )
    assert response.status_code == 204
    current = client.get(
        "/api/v1/users/me", headers={"Authorization": "Bearer " + bob["access_token"]}
    ).json()
    assert (
        current["email"] == "bob@example.com" and current["email_verified_at"] is None
    )
    assert login(client).json()["user"]["email_verified_at"]


def test_worker_expires_and_rejects_misbound_payload(
    client, database, mail_enabled, monkeypatch
):
    past = datetime.now(UTC) - timedelta(hours=2)
    monkeypatch.setattr(verification, "now_utc", lambda: past)
    register(client)
    old = payload(database)
    factory = sessionmaker(database, expire_on_commit=False)
    captured = []
    assert worker.process_one(factory, captured.append)
    assert not captured
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(old["job_id"]))
        assert job.status == "suppressed" and job.encrypted_payload is None
    monkeypatch.setattr(verification, "now_utc", lambda: datetime.now(UTC))
    assert client.post(RESEND, json={"email": "person@example.com"}).json() == ACK
    current = payload(database)
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(current["job_id"]))
        current["recipient"] = "attacker@example.com"
        job.encrypted_payload = (
            verification.payload_cipher().encrypt(json.dumps(current).encode()).decode()
        )
        db.commit()
    assert worker.process_one(factory, captured.append)
    assert not captured
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(current["job_id"]))
        assert job.status == "failed" and job.last_error_code == "INVALID_PAYLOAD"
        assert job.encrypted_payload is None


def test_worker_bounds_retries_and_daily_budget(
    client, database, mail_enabled, monkeypatch
):
    register(client)
    value = payload(database)
    factory = sessionmaker(database, expire_on_commit=False)

    def fail(message):
        raise OSError("provider private detail")

    for attempt in range(3):
        assert worker.process_one(factory, fail)
        with Session(database) as db:
            job = db.get(EmailOutbox, UUID(value["job_id"]))
            assert job.attempt_count == attempt + 1
            if attempt < 2:
                job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
                db.commit()
            else:
                assert job.status == "failed" and job.encrypted_payload is None
    register(client, email="later@example.com")
    later = payload(database, "later@example.com")
    monkeypatch.setattr(settings, "email_daily_send_budget", 3)
    captured = []
    assert worker.process_one(factory, captured.append)
    assert not captured
    with Session(database) as db:
        job = db.get(EmailOutbox, UUID(later["job_id"]))
        assert job.status == "queued" and job.attempt_count == 0
        assert job.last_error_code == "EMAIL_QUOTA_EXCEEDED" and job.encrypted_payload
