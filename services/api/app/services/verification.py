import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import case, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import APIError
from app.core.security import refresh_digest
from app.models import EmailOutbox, EmailVerificationToken, User
from app.services.auth import lock_user


def now_utc():
    return datetime.now(UTC)


def payload_cipher() -> Fernet:
    return Fernet(settings.email_payload_encryption_key.get_secret_value().encode())


def lock_delivery_budget(db: Session) -> None:
    # One namespace/day, always before user/token/job locks. No network under locks.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :day)"),
        {
            "namespace": 578112,
            "day": now_utc().date().toordinal(),
        },
    )


def send_budget_available(db: Session, *, reserve=0, include_reservations=True) -> bool:
    today = now_utc().date()
    used = db.scalar(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (
                            EmailOutbox.send_window_date == today,
                            EmailOutbox.send_window_attempts,
                        ),
                        else_=0,
                    )
                ),
                0,
            )
        )
    )
    reserved = db.scalar(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (
                            EmailOutbox.status.in_(["queued", "sending"]),
                            3 - EmailOutbox.attempt_count,
                        ),
                        else_=0,
                    )
                ),
                0,
            )
        )
    )
    return (
        used + (reserved if include_reservations else 0) + reserve
        <= settings.email_daily_send_budget
    )


def suppress_jobs(db: Session, token_ids) -> None:
    if not token_ids:
        return
    db.execute(
        update(EmailOutbox)
        .where(
            EmailOutbox.verification_token_id.in_(token_ids),
            EmailOutbox.status.in_(["queued", "sending"]),
        )
        .values(
            status="suppressed",
            encrypted_payload=None,
            claim_token=None,
            lease_expires_at=None,
            last_error_code="VERIFICATION_INVALIDATED",
        )
    )


def enqueue_for_user(db: Session, user: User) -> bool:
    """Caller owns delivery-budget and user locks; all changes share its transaction."""
    if not settings.email_delivery_enabled or user.email_verified_at is not None:
        return False
    now = now_utc()
    recent = list(
        db.scalars(
            select(EmailVerificationToken.created_at)
            .where(
                EmailVerificationToken.user_id == user.id,
                EmailVerificationToken.email_snapshot == user.email,
                EmailVerificationToken.created_at > now - timedelta(hours=1),
            )
            .order_by(EmailVerificationToken.created_at.desc())
        )
    )
    if recent and (
        (now - recent[0]).total_seconds() < settings.verification_cooldown_seconds
        or len(recent) >= settings.verification_hourly_limit
    ):
        return False
    if not send_budget_available(db, reserve=3):
        return False
    # Encrypt before touching predecessors: a queue/encryption failure cannot revoke
    # an existing usable token. DB errors roll back token + outbox + revocations together.
    raw = secrets.token_urlsafe(48)
    token_id, job_id = uuid4(), uuid4()
    payload = (
        payload_cipher()
        .encrypt(
            json.dumps(
                {
                    "job_id": str(job_id),
                    "token_id": str(token_id),
                    "recipient": user.email,
                    "token": raw,
                }
            ).encode()
        )
        .decode()
    )
    outstanding = list(
        db.scalars(
            select(EmailVerificationToken)
            .where(
                EmailVerificationToken.user_id == user.id,
                EmailVerificationToken.consumed_at.is_(None),
                EmailVerificationToken.revoked_at.is_(None),
            )
            .order_by(EmailVerificationToken.id)
            .with_for_update()
        )
    )
    for old in outstanding:
        old.revoked_at = now
    suppress_jobs(db, [old.id for old in outstanding])
    db.flush()  # Release the partial outstanding-token key before inserting replacement.
    db.add(
        EmailVerificationToken(
            id=token_id,
            user_id=user.id,
            email_snapshot=user.email,
            token_hash=refresh_digest(raw),
            created_at=now,
            expires_at=now + timedelta(seconds=settings.verification_lifetime_seconds),
        )
    )
    db.flush()
    db.add(
        EmailOutbox(
            id=job_id,
            verification_token_id=token_id,
            message_type="email_verification",
            encrypted_payload=payload,
            status="queued",
            attempt_count=0,
            send_window_attempts=0,
            created_at=now,
            next_attempt_at=now,
        )
    )
    db.flush()
    return True


def try_enqueue(db: Session, user: User) -> bool:
    try:
        with db.begin_nested():
            return enqueue_for_user(db, user)
    except (SQLAlchemyError, ValueError, TypeError):
        # Savepoint rollback preserves credentials and any valid predecessor. Public
        # enrollment responses must not reveal account-specific queue failure.
        logging.getLogger(__name__).warning("verification_queue_unavailable")
        return False


def resend(db: Session, email: str) -> None:
    if settings.email_delivery_enabled:
        lock_delivery_budget(db)
    user_id = db.scalar(select(User.id).where(User.email == email))
    if user_id is not None:
        user = lock_user(db, user_id)
        try_enqueue(db, user)
    db.commit()


def confirm(db: Session, raw: str) -> None:
    digest = refresh_digest(raw)
    identity = db.execute(
        select(EmailVerificationToken.id, EmailVerificationToken.user_id).where(
            EmailVerificationToken.token_hash == digest
        )
    ).first()
    if identity is None:
        raise APIError(
            400, "INVALID_VERIFICATION_TOKEN", "Verification link is not valid"
        )
    user = lock_user(db, identity.user_id)
    row = db.scalar(
        select(EmailVerificationToken)
        .where(
            EmailVerificationToken.id == identity.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        row is None
        or row.token_hash != digest
        or row.email_snapshot != user.email
        or row.consumed_at is not None
        or row.revoked_at is not None
        or user.email_verified_at is not None
    ):
        raise APIError(
            400, "INVALID_VERIFICATION_TOKEN", "Verification link is not valid"
        )
    now = now_utc()  # Read after waiting for locks, not before.
    if row.expires_at <= now:
        raise APIError(
            410, "VERIFICATION_TOKEN_EXPIRED", "Verification link has expired"
        )
    row.consumed_at = now
    user.email_verified_at = now
    suppress_jobs(db, [row.id])
    db.commit()
