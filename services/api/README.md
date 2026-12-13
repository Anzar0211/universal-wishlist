# FastAPI backend

Implemented: registration, login, rotating refresh sessions/replay detection, logout,
password change, current profile, and reusable current-user/owner/admin authorization.
Email verification adds generic registration/resend responses, expiring single-use
tokens, verified-email state, and an encrypted verification-only outbox/SMTP worker.
Business routes are under `/api/v1`; `/health` and `/ready` remain unversioned.
Wishlist, events, recommendations, UI integration, and deployment are later milestones.

## Local setup

From the repository root, copy `.env.example` to `.env` only if it does not already
exist. Keep your existing database password. Set `JWT_SECRET` to a random value:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
docker compose up -d db
cd services/api
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
alembic upgrade head
fastapi dev app/main.py
```

Paste the generated value into the ignored root `.env`. Never commit it. The secret
is required even for development; there is no shared/default signing secret. For a
physical phone use `fastapi dev app/main.py --host 0.0.0.0` and the computer's LAN URL.

`ENVIRONMENT=development` uses an HttpOnly `wishlist_refresh_dev` cookie scoped to
`/api/v1/auth`, SameSite=Lax. `ENVIRONMENT=production` requires HTTPS browser origins
and uses the Secure `__Secure-wishlist_refresh` cookie without a Domain attribute.
`CORS_ORIGINS` is a JSON array of exact origins, such as `["http://localhost:3000"]`.

## Client authentication

Web auth POST requests require `Content-Type: application/json`, an allowed Origin,
and `X-CSRF-Protection: 1`. Use browser `credentials: "include"`. Login body includes
`client_type: "web"`; refresh/logout use an empty JSON object. Refresh tokens appear
only in the HttpOnly cookie. Store access tokens in memory and send them as Bearer
tokens for protected requests. Never copy refresh cookies into a JSON body.

Native mobile auth POST requests use `X-Client-Type: mobile`, JSON, and no browser
Origin, Fetch Metadata headers, or cookies. Login body includes `client_type: "mobile"`;
the response includes `refresh_token`, which belongs in secure device storage.
Refresh/logout send `{"refresh_token": "..."}`. The header selects transport, not
authorization; valid credentials/tokens are still required. Swagger Try it out needs
these headers; it is not an alternate login bypass.

Access tokens last at most 15 minutes. A refresh family expires absolutely after 30
days; rotation does not extend it. Serialize client refresh operations across requests
and browser tabs. Replaying a consumed token revokes the family, including the newest
successor; a lost rotation response may therefore require login again. Logout revokes
the current device's family and clears the browser cookie. Password change revokes
all families. Existing access tokens can remain valid until their 15-minute expiry.

Profiles accept only display name and optional self-declared organization name.
Public registration cannot set roles. Admin dependencies load the current role from
PostgreSQL; no admin dashboard or public role-edit endpoint is introduced here.

## Email verification

Registration now returns `202` with the same generic acknowledgment for new/existing
accounts. It returns no user ID or session and never changes an existing account.
Login, refresh, and GET/PATCH `/users/me` include nullable `email_verified_at`.
Unverified users can log in and use personal features; verification never creates a
session. The forward migration leaves every existing account unverified.

- `POST /api/v1/auth/email-verification/resend`: JSON `email`; generic `202` for
  unknown, verified, cooldown/quota-suppressed, and eligible accounts alike.
- `POST /api/v1/auth/email-verification/confirm`: JSON `token`; `204` on single-use
  success, `400 INVALID_VERIFICATION_TOKEN` for unknown/consumed/revoked/wrong-email
  tokens, `410 VERIFICATION_TOKEN_EXPIRED` for otherwise-valid expired tokens.
- Both require the same browser/mobile transport headers described above, without
  requiring login. An explicit confirmation POST is needed; GET does not verify.
- `GET /api/v1/capabilities` reports globally enabled verification; invitation sending
  remains false until that feature is implemented. It exposes no account-specific status.

Tokens last 60 minutes. Issuance is limited to one per 60 seconds and three per hour
per user/email. Registration and resend each default to five requests/hour/IP; confirm
defaults to ten/minute/IP. Public rate limiting counts account branches alike. Pending
tokens survive a suppressed/failed resend; successful resend revokes the predecessor.
Public responses have a shared minimum processing floor, not a constant-time guarantee.
The existing per-process IP limiter still needs production proxy/edge validation.

Email is disabled by default. Set the root `.env` SMTP variables from `.env.example`,
use a verified sender, generate a separate Fernet key, and explicitly enable delivery
only after provider activation. Production requires TLS SMTP and HTTPS `WEB_BASE_URL`.
Keep the encryption key stable across worker restarts and outside the database; never
print or commit decrypted outbox content. Run the worker from `services/api`:

```bash
python -m app.workers.email --once
# Or continuously under process supervision:
python -m app.workers.email
```

The worker uses bounded retries/backoff, claim leases, conservative daily send-budget
accounting, current token/user revalidation, and clears encrypted payloads on terminal
states. SMTP success means provider acceptance, not guaranteed inbox receipt. A crash
after sending may duplicate an email; single-use confirmation remains enforced.

The `/verify-email#token=...` frontend confirmation page and invitation-bound registration
are later integration work. Registration supplied with an `invitation_token` currently
fails closed with `404 INVITATION_INVALID`, without creating an account, until actual
invitation validation exists. It never silently ignores that context. Email-bound
invitation acceptance/creation will require verified email when event APIs are implemented;
no event handling or auto-join is introduced in this auth milestone.

## Checks and integration tests

From `services/api` with the virtual environment active:

```bash
python -m ruff check .
python -m ruff format --check .
python -m pip check
python -m pytest -q
```

Tests require real PostgreSQL with pgvector and schema-creation permission. They use
a random `auth_test_<uuid>` schema, exercise actual Alembic upgrade/downgrade and
independent concurrent connections, and remove only that schema afterward. They do
not truncate or migrate the existing application schema. `TEST_DATABASE_URL` can
point to a dedicated test database; it must use the SQLAlchemy `postgresql+psycopg`
driver. CI supplies an isolated PostgreSQL service. Abruptly killing pytest can leave
a test schema behind; normal cleanup removes it even after assertion failures.

The authentication request limiter is a bounded per-process guard keyed by direct
client IP and endpoint. It does not trust arbitrary forwarded headers. Before release,
configure trusted proxy forwarding and edge rate limits; multiple API workers do not
share these in-memory buckets. Real deployed HTTPS/browser cookie tests, frontend/mobile
secure storage integration, sender activation, and hosting allocation remain unvalidated.
