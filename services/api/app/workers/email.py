"""Verification outbox worker: python -m app.workers.email [--once]."""

import argparse
import json
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from time import sleep
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import InvalidToken
from sqlalchemy import and_, or_, select

from app.core.config import settings
from app.core.security import refresh_digest
from app.db.session import SessionLocal
from app.models import EmailOutbox, EmailVerificationToken, User
from app.services.verification import (
    lock_delivery_budget,
    payload_cipher,
    send_budget_available,
)


def clear_claim(job):
    job.claim_token = None
    job.lease_expires_at = None


def terminate(job, status, code=None):
    job.status = status
    job.encrypted_payload = None
    job.last_error_code = code
    clear_claim(job)


def claim_job(factory):
    with factory() as db:
        now = datetime.now(UTC)
        job = db.scalar(
            select(EmailOutbox)
            .where(
                or_(
                    and_(
                        EmailOutbox.status == "queued",
                        EmailOutbox.next_attempt_at <= now,
                    ),
                    and_(
                        EmailOutbox.status == "sending",
                        EmailOutbox.lease_expires_at <= now,
                    ),
                )
            )
            .order_by(EmailOutbox.created_at, EmailOutbox.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            return None
        if job.attempt_count >= 3:
            terminate(job, "failed", "ATTEMPTS_EXHAUSTED")
            db.commit()
            return (job.id, None)
        job.status = "sending"
        job.claim_token = uuid4()
        job.claimed_at = now
        job.lease_expires_at = now + timedelta(minutes=5)
        result = job.id, job.claim_token
        db.commit()
        return result


def prepare_message(factory, job_id, claim):
    # The claim transaction is already committed; never hold an outbox lock then
    # acquire a user lock. All business revalidation is user -> token -> outbox.
    with factory() as db:
        lock_delivery_budget(db)
        token_id = db.scalar(
            select(EmailOutbox.verification_token_id).where(EmailOutbox.id == job_id)
        )
        user_id = db.scalar(
            select(EmailVerificationToken.user_id).where(
                EmailVerificationToken.id == token_id
            )
        )
        if user_id is None:
            return None
        user = db.scalar(
            select(User).where(User.id == user_id).with_for_update(key_share=True)
        )
        if user is None:
            return None
        token = db.scalar(
            select(EmailVerificationToken)
            .where(EmailVerificationToken.id == token_id)
            .with_for_update()
        )
        job = db.scalar(
            select(EmailOutbox).where(EmailOutbox.id == job_id).with_for_update()
        )
        now = datetime.now(UTC)
        if (
            job is None
            or job.status != "sending"
            or job.claim_token != claim
            or job.lease_expires_at <= now
        ):
            return None
        if (
            token is None
            or token.email_snapshot != user.email
            or user.email_verified_at is not None
            or token.revoked_at
            or token.consumed_at
            or token.expires_at <= now
        ):
            terminate(job, "suppressed", "VERIFICATION_INVALIDATED")
            db.commit()
            return None
        if not send_budget_available(db, reserve=1, include_reservations=False):
            job.status = "queued"
            job.last_error_code = "EMAIL_QUOTA_EXCEEDED"
            job.next_attempt_at = datetime.combine(
                now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC
            )
            clear_claim(job)
            db.commit()
            return None
        try:
            payload = json.loads(
                payload_cipher().decrypt(job.encrypted_payload.encode())
            )
            if (
                payload["job_id"] != str(job.id)
                or payload["token_id"] != str(token.id)
                or payload["recipient"] != user.email
                or refresh_digest(payload["token"]) != token.token_hash
            ):
                raise ValueError("Payload binding failed")
        except (InvalidToken, ValueError, TypeError, KeyError, AttributeError):
            terminate(job, "failed", "INVALID_PAYLOAD")
            db.commit()
            return None
        message = EmailMessage()
        message["From"] = settings.email_from
        message["To"] = user.email
        message["Subject"] = "Verify your email for Universal Wishlist"
        message["Message-ID"] = f"<{job.id}@{urlsplit(settings.web_base_url).hostname}>"
        link = (
            settings.web_base_url.rstrip("/")
            + "/verify-email#token="
            + payload["token"]
        )
        message.set_content(
            "You requested email verification for Universal Wishlist.\n\n"
            f"Open this link and explicitly confirm verification:\n{link}\n\n"
            f"This link expires at {token.expires_at.astimezone(UTC).isoformat()}.\n"
            "If you did not request this, ignore this email.\n"
        )
        # Count a reserved network attempt before sending; a crash is conservatively
        # charged, preventing retries from exceeding the configured budget.
        if job.send_window_date != now.date():
            job.send_window_date = now.date()
            job.send_window_attempts = 0
        job.send_window_attempts += 1
        job.attempt_count += 1
        db.commit()
        return message


def send_smtp(message):
    context = ssl.create_default_context()
    if settings.smtp_security == "tls":
        connection = smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=10, context=context
        )
    else:
        connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
    with connection:
        if settings.smtp_security == "starttls":
            connection.starttls(context=context)
        if settings.smtp_username:
            connection.login(
                settings.smtp_username, settings.smtp_password.get_secret_value()
            )
        rejected = connection.send_message(message)
        if rejected:
            raise smtplib.SMTPRecipientsRefused(rejected)


def complete_job(factory, job_id, claim, *, failed=False):
    with factory() as db:
        job = db.scalar(
            select(EmailOutbox).where(EmailOutbox.id == job_id).with_for_update()
        )
        now = datetime.now(UTC)
        if (
            job is None
            or job.status != "sending"
            or job.claim_token != claim
            or job.lease_expires_at <= now
        ):
            return  # Resend/confirmation or lease recovery invalidated this claim.
        if not failed:
            terminate(job, "sent")
            job.sent_at = now
        elif job.attempt_count >= 3:
            terminate(job, "failed", "SMTP_DELIVERY_FAILED")
        else:
            job.status = "queued"
            job.last_error_code = "SMTP_DELIVERY_FAILED"
            job.next_attempt_at = now + timedelta(
                seconds=60 * 2 ** (job.attempt_count - 1)
            )
            clear_claim(job)
        db.commit()


def process_one(factory=SessionLocal, sender=send_smtp) -> bool:
    if not settings.email_delivery_enabled:
        return False
    claimed = claim_job(factory)
    if claimed is None:
        return False
    job_id, claim = claimed
    if claim is None:
        return True
    message = prepare_message(factory, job_id, claim)
    if message is not None:
        try:
            sender(message)
        except (OSError, smtplib.SMTPException):
            complete_job(factory, job_id, claim, failed=True)
        else:
            complete_job(factory, job_id, claim)
    return True


def main():
    parser = argparse.ArgumentParser(description="Deliver queued verification emails")
    parser.add_argument(
        "--once", action="store_true", help="Process at most one due job"
    )
    args = parser.parse_args()
    if not settings.email_delivery_enabled:
        parser.exit(
            1, "Email delivery is disabled; configure SMTP and enable it first.\n"
        )
    while True:
        worked = process_one()
        if args.once:
            return
        if not worked:
            sleep(2)


if __name__ == "__main__":
    main()
