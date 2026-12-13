from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "email = lower(btrim(email))", name="ck_users_email_normalized"
        ),
        CheckConstraint("platform_role IN ('user', 'admin')", name="ck_users_role"),
        CheckConstraint(
            "length(btrim(display_name)) BETWEEN 1 AND 100", name="ck_users_name"
        ),
        CheckConstraint(
            "organization_name IS NULL OR "
            "length(btrim(organization_name)) BETWEEN 1 AND 150",
            name="ck_users_organization",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    display_name: Mapped[str] = mapped_column(String(100))
    organization_name: Mapped[str | None] = mapped_column(String(150))
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    platform_role: Mapped[str] = mapped_column(String(10), server_default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RefreshSession(Base):
    __tablename__ = "refresh_sessions"
    __table_args__ = (
        UniqueConstraint(
            "id", "family_id", "user_id", name="uq_refresh_family_identity"
        ),
        ForeignKeyConstraint(
            ["replaced_by_id", "family_id", "user_id"],
            [
                "refresh_sessions.id",
                "refresh_sessions.family_id",
                "refresh_sessions.user_id",
            ],
            name="fk_refresh_successor",
        ),
        CheckConstraint(
            "client_type IN ('web', 'mobile')", name="ck_refresh_transport"
        ),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_refresh_hash"),
        CheckConstraint(
            "(consumed_at IS NULL) = (replaced_by_id IS NULL)",
            name="ck_refresh_consumption",
        ),
        CheckConstraint(
            "replaced_by_id IS NULL OR replaced_by_id <> id",
            name="ck_refresh_successor",
        ),
        CheckConstraint(
            "(revoked_at IS NULL AND revocation_reason IS NULL) OR "
            "(revoked_at IS NOT NULL AND revocation_reason IS NOT NULL AND revocation_reason IN "
            "('logout', 'password_change', 'replay'))",
            name="ck_refresh_revocation",
        ),
        Index("ix_refresh_user", "user_id"),
        Index("ix_refresh_family", "family_id"),
        Index("ix_refresh_expiry", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    family_id: Mapped[UUID] = mapped_column()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    client_type: Mapped[str] = mapped_column(String(10))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_id: Mapped[UUID | None] = mapped_column(unique=True)
    revocation_reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
