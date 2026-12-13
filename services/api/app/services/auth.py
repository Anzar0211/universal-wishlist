import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import APIError
from app.core.security import (
    dummy_hash,
    password_hasher,
    refresh_digest,
    verify_password,
)
from app.models import RefreshSession, User
from app.schemas.auth import Register


def lock_user(db: Session, user_id: UUID) -> User:
    return db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()


def register(db: Session, data: Register) -> None:
    from app.services.verification import lock_delivery_budget, try_enqueue

    # Comparable password work for existing and new accounts. Duplicate registration
    # never changes credentials, profile, verification state, or outstanding tokens.
    hashed = password_hasher.hash(data.password.get_secret_value())
    if settings.email_delivery_enabled:
        lock_delivery_budget(db)
    user_id = db.scalar(
        insert(User)
        .values(
            email=str(data.email),
            display_name=data.display_name,
            organization_name=data.organization_name,
            password_hash=hashed,
        )
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    if user_id is not None:
        user = lock_user(db, user_id)
        try_enqueue(db, user)
    db.commit()


def issue_refresh(db: Session, user: User, transport: str, *, previous=None):
    raw = secrets.token_urlsafe(48)
    row = RefreshSession(
        id=uuid4(),
        user_id=user.id,
        family_id=previous.family_id if previous else uuid4(),
        token_hash=refresh_digest(raw),
        client_type=transport,
        expires_at=previous.expires_at
        if previous
        else datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
    )
    db.add(row)
    db.flush()  # Successor must exist before its predecessor references it.
    return raw, row


def login(db: Session, email: str, password: str, transport: str):
    user = db.scalar(select(User).where(User.email == email.lower()))
    if (
        not verify_password(user.password_hash if user else dummy_hash, password)
        or user is None
    ):
        raise APIError(401, "INVALID_CREDENTIALS", "Email or password is incorrect")
    # Password change may have raced verification; reload and verify under the user lock.
    checked_hash = user.password_hash
    user = lock_user(db, user.id)
    if user.password_hash != checked_hash and not verify_password(
        user.password_hash, password
    ):
        raise APIError(401, "INVALID_CREDENTIALS", "Email or password is incorrect")
    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = password_hasher.hash(password)
    raw, session = issue_refresh(db, user, transport)
    db.commit()
    return user, raw, session


def revoke(db: Session, user_id: UUID, reason: str, family_id=None):
    statement = update(RefreshSession).where(
        RefreshSession.user_id == user_id, RefreshSession.revoked_at.is_(None)
    )
    if family_id is not None:
        statement = statement.where(RefreshSession.family_id == family_id)
    db.execute(statement.values(revoked_at=datetime.now(UTC), revocation_reason=reason))


def resolve_refresh(db: Session, raw: str, transport: str):
    row = db.scalar(
        select(RefreshSession).where(RefreshSession.token_hash == refresh_digest(raw))
    )
    if row is None:
        return None, None
    user = lock_user(db, row.user_id)
    # Re-read after acquiring the lock: READ COMMITTED alone doesn't refresh ORM state.
    db.refresh(row)
    if row.client_type != transport:
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Session is not valid")
    return user, row


def rotate(db: Session, raw: str, transport: str):
    user, row = resolve_refresh(db, raw, transport)
    now = datetime.now(UTC)
    if row is not None and row.consumed_at is not None:
        revoke(db, row.user_id, "replay", row.family_id)
        db.commit()  # Persist replay detection even though the HTTP result is 401.
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Session is not valid")
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Session is not valid")
    token, successor = issue_refresh(db, user, transport, previous=row)
    row.consumed_at = now
    row.replaced_by_id = successor.id
    db.commit()
    return user, token, successor


def logout(db: Session, raw: str | None, transport: str):
    if raw is not None:
        user, row = resolve_refresh(db, raw, transport)
        if row is not None:
            revoke(db, user.id, "logout", row.family_id)
            db.commit()


def change_password(db: Session, user: User, current: str, new: str):
    user = lock_user(db, user.id)
    if not verify_password(user.password_hash, current):
        raise APIError(401, "INVALID_CREDENTIALS", "Current password is incorrect")
    user.password_hash = password_hasher.hash(new)
    revoke(db, user.id, "password_change")
    db.commit()
