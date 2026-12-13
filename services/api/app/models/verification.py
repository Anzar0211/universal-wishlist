from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"
    __table_args__ = (
        CheckConstraint(
            "email_snapshot = lower(btrim(email_snapshot)) AND length(email_snapshot) BETWEEN 1 AND 254",
            name="ck_verification_email",
        ),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_verification_digest"),
        CheckConstraint("expires_at > created_at", name="ck_verification_expiry"),
        CheckConstraint(
            "consumed_at IS NULL OR revoked_at IS NULL", name="ck_verification_terminal"
        ),
        Index("ix_verification_user", "user_id"),
        Index("ix_verification_expiry", "expires_at"),
        Index(
            "uq_verification_outstanding",
            "user_id",
            unique=True,
            postgresql_where=text("consumed_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    email_snapshot: Mapped[str] = mapped_column(String(254))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EmailOutbox(Base):
    # Event-invitation targets will be added by a forward migration with that feature.
    __tablename__ = "email_outbox"
    __table_args__ = (
        CheckConstraint(
            "message_type = 'email_verification'", name="ck_outbox_message_type"
        ),
        CheckConstraint(
            "status IN ('queued', 'sending', 'sent', 'failed', 'suppressed')",
            name="ck_outbox_status",
        ),
        CheckConstraint(
            "attempt_count BETWEEN 0 AND 3 AND send_window_attempts >= 0",
            name="ck_outbox_attempts",
        ),
        CheckConstraint(
            "(status IN ('queued', 'sending') AND encrypted_payload IS NOT NULL) OR "
            "(status IN ('sent', 'failed', 'suppressed') AND encrypted_payload IS NULL)",
            name="ck_outbox_payload",
        ),
        Index("ix_outbox_due", "status", "next_attempt_at"),
        Index("ix_outbox_lease", "lease_expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    message_type: Mapped[str] = mapped_column(
        String(30), server_default="email_verification"
    )
    verification_token_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_verification_tokens.id", ondelete="CASCADE"),
        unique=True,
    )
    encrypted_payload: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None] = mapped_column()
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(40))
    send_window_date: Mapped[date | None] = mapped_column(Date)
    send_window_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
