# Initial REST API contracts

Status: MVP contracts for web and mobile. Authentication and current-user profile
routes, plus unversioned `GET /health` and `GET /ready`, are implemented locally.
Other routes below are planned; production HTTPS/browser acceptance is still pending.
Revision status: verified-email auth is implemented locally. Registration/resend now
return generic 202; login/refresh/profile expose nullable email_verified_at. A verification
outbox and SMTP worker are implemented, disabled until configured. All event invitation
behavior and frontend confirmation/resume below remain planned; no actual provider
delivery or production browser acceptance is claimed.
Related: [architecture](architecture.md), [database ERD](database-erd.md).

## Conventions

- Business routes use `/api/v1`. Protected routes require `Authorization: Bearer <access_token>`.
- IDs are UUID strings; timestamps are ISO 8601 UTC; prices are decimal strings or
  `null`, never binary floating-point amounts. Currency is an uppercase ISO 4217 code.
- Unknown price and zero price are different values. Prices are saved metadata snapshots,
  not guaranteed current offers. Source links open the original store.
- Lists use `page` (default `1`) and `page_size` (default `20`, maximum `100`).
  Response: `{"items": [], "page": 1, "page_size": 20, "total": 0}`.
- Reject unsupported filters and unknown write fields. PATCH updates supplied fields
  only; explicit `null` clears a nullable field.
- Return `401` for missing/invalid authentication and `404` for missing or inaccessible
  resources. Ownership checks include every referenced collection/product/item ID.
- Planned error format: `{"error": {"code": "VALIDATION_ERROR", "message": "Invalid request", "fields": []}}`.
  Validation entries contain field paths and messages, never submitted passwords/tokens.
  Use `409` for conflicts, `422` for validation/extraction failure, `429` for rate limits,
  and `503` for unavailable dependencies. Implemented v1 errors use this envelope;
  health/readiness retain their existing unversioned format.

## Authentication

| Method | Path                    | Request                                                                               | Success                                          |
| ------ | ----------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------ |
| POST   | `/auth/register`        | `email`, `password`, `display_name`, optional `organization_name`, `invitation_token` | `202`, generic enrollment acknowledgment         |
| POST   | `/auth/login`           | `email`, `password`, `client_type: web or mobile`                                     | `200`, token response                            |
| POST   | `/auth/refresh`         | Web: cookie; mobile: `refresh_token`                                                  | `200`, rotated token response                    |
| POST   | `/auth/logout`          | Web: cookie; mobile: `refresh_token`                                                  | `204`, revoke session; clear web cookie          |
| GET    | `/users/me`             | Access token                                                                          | `200`, current user                              |
| PATCH  | `/users/me`             | Optional `display_name`, `organization_name`                                          | `200`, updated user                              |
| POST   | `/auth/change-password` | Access token, `current_password`, `new_password`                                      | `204`, revoke all refresh sessions; log in again |

User object: `id`, `email`, `display_name`, `organization_name`, `created_at`, `updated_at`,
`email_verified_at` (UTC timestamp or null, server-controlled).
Organization name is optional, trimmed, 1–150 characters when set; `null` clears it.
It is self-declared, grants no permissions, and is not verified organization membership.
Ordinary event rosters/assignment responses exclude email and organization name.
The current-user response additionally includes server-controlled `platform_role`
(`user` or `admin`). Registration and profile PATCH never accept role fields. Event
host/participant roles are resolved for each event, not granted through registration.
Normalize email and enforce uniqueness. Passwords: 12–128 characters, no silent
truncation, no composition rules; hash with Argon2id. Display name: 1–100 characters.
Login failures return generic `401 INVALID_CREDENTIALS`.

### Registration and verification contract

Use the same normalization for accounts, invitation recipients, verification snapshots,
and requests: validated email, surrounding whitespace removed, then lowercase the full
address, matching the current account policy. Do not strip plus tags or dots or apply
provider-specific alias rules. Email editing is not accepted by `/users/me`.

Registration validates the existing field limits; optional `invitation_token` is a secret
string of 40–256 characters. If supplied, validate the invitation without consuming it.
For `email_bound`, submitted normalized email must equal recipient_email or return
`403 INVITATION_EMAIL_MISMATCH`, even if the form was prefilled/locked. Invalid,
expired, revoked, or used context uses the invitation errors below before account creation.
The general signup page can omit invitation_token; a different account created there
still cannot accept an email-bound invitation. Login accepts only its normal credentials
and client_type, not an invitation or client verification flag; pending context stays in
the client. Successful login/refresh includes current email_verified_at but never treats
a stale JWT/profile snapshot as proof for invitation acceptance.

Until event invitation validation is implemented, supplying invitation_token fails
closed with `404 INVITATION_INVALID` and creates no account; it is never silently
ignored. The token/email checks above describe the later invitation-aware flow.

For syntactically valid new/existing email signup without invitation context, response is always
`202 {"status":"accepted","message":"If applicable, check your email or sign in to continue."}`.
Do not return user IDs, tokens, verification state, delivery status, or existence hints.
Create a new unverified account; never modify an existing account/password/profile or
automatically sign in. If verification sending is configured and budget permits, atomically
create the new user's verification token/outbox job too. If globally unavailable, retain
the unverified account and the same 202 response; capabilities/UI explain that email
verification is unavailable, and later resend can issue a token. Existing-account signup
is a generic no-op; it must not revoke a valid token. Keep work/timing comparable.

| Method | Path                               | Authentication / request                                              | Success                                               |
| ------ | ---------------------------------- | --------------------------------------------------------------------- | ----------------------------------------------------- |
| POST   | `/auth/email-verification/confirm` | Token possession; no login required; JSON `token` (40–256 characters) | `204`, token consumed and bound user's email verified |
| POST   | `/auth/email-verification/resend`  | Public; JSON `email` (validated, maximum 254 characters)              | `202`, same generic acknowledgment as registration    |

Confirmation checks SHA-256 digest, user/email binding, fresh expiry, revocation, and
consumption under user-then-token locks. Only the locked token's user/email is verified;
no user ID/email/verified flag is accepted in the body. Unknown, consumed, revoked, or
email-snapshot-mismatched tokens return `400 INVALID_VERIFICATION_TOKEN`; an otherwise
valid expired token returns `410 VERIFICATION_TOKEN_EXPIRED`. Success commits
email_verified_at and consumed_at atomically, creates no session/membership, and never
returns user/account details. Concurrent confirmation has exactly one 204; subsequent
attempts are invalid. The UI refetches `/users/me` for its current session and switches
accounts if necessary. Opening a verification GET page alone performs no confirmation.

Verification lifetime: 60 minutes. Resend for an existing unverified email, when eligible,
atomically revokes old outstanding tokens and enqueues one replacement. Unknown or
already-verified emails receive the same 202 with no job. Cooldown/quota suppression
also receives that response and preserves old tokens; do not expose account-specific
429 or SMTP state. Initial configurable limits: registration 5/hour/IP; resend 5/hour/IP,
one issue per 60 seconds/email and 3/hour/user-email; confirmation 10/minute/IP. Public
IP limits return `429 RATE_LIMITED` with Retry-After independent of account existence;
count known/unknown addresses identically at the public boundary. Shared provider budget
reserves verification capacity; no public response reveals account-specific delivery.

Browser POSTs use existing JSON/Origin/CSRF requirements; native requests use the
existing X-Client-Type transport. All token responses/errors are no-store, with request
body logging disabled/redacted. Mail links use `/verify-email#token=<secret>` and require
an explicit confirm action. Tokens exist only as digests in verification records, with
the short-lived encrypted outbox exception. No token appears in logs or errors.

Unverified users may log in, use personal features, and accept eligible shareable links.
Email-bound acceptance and creation require current verified email state. Future email
changes reset verification, revoke outstanding verification tokens and refresh families,
and suppress old verification mail; old invitation recipients stay unchanged. This will
require adding `email_change` to refresh revocation reasons if that feature is implemented.

Token response: `access_token`, `token_type: bearer`, `expires_in` (seconds), `user`.
Mobile additionally receives `refresh_token`; web receives it only as an HttpOnly
cookie. Initial lifetimes: access 15 minutes, refresh 30 days. Refresh rotates the
token and invalidates its predecessor; reuse revokes the session family. Password
change invalidates refresh sessions; already issued access tokens expire within 15 minutes.

Production web and API share one HTTPS origin: `/` is Next.js and `/api/v1/` proxies
to FastAPI. Set `__Secure-wishlist_refresh` with Secure, HttpOnly, SameSite=Lax,
Path `/api/v1/auth`, no Domain attribute, and Max-Age equal to remaining refresh-family
lifetime. The initial 30-day family expiry is absolute; rotation does not extend it.
Local HTTP development uses `wishlist_refresh_dev` without Secure, with an explicit
environment setting; it must never weaken production behavior. Web access tokens stay
in memory, mobile refresh tokens in secure device storage, neither in browser localStorage.

Browser auth POSTs (including register/login/refresh/logout) require JSON,
`X-CSRF-Protection: 1`, and an exact configured Origin; reject missing/null/disallowed
origins with `403 CSRF_REJECTED`. Return `415` for non-JSON bodies. Cookie-bearing
requests cannot bypass these checks by claiming `client_type=mobile`. Native requests
use explicit body-token transport without cookies; do not treat an arbitrary client type
as a permission grant. Credentialed local CORS uses exact origins, never `*`; production
same-origin proxy headers are accepted only from trusted infrastructure.
Native auth POSTs explicitly send `X-Client-Type: mobile` with no Origin, Cookie, or
Sec-Fetch headers; login JSON must also select `client_type: "mobile"`. Browser auth
uses the allowed Origin and CSRF header instead. Swagger requests need the same headers.
Mobile login/refresh never sets a browser refresh cookie. Browser credentialed requests
cannot opt out of CSRF validation by changing a JSON field or sending an old cookie.

Refresh atomically consumes the predecessor and creates its successor. Concurrent
reuse follows the same family-revocation policy as replay; clients must coordinate
refresh across requests/browser tabs and must not blindly retry a timed-out rotation.
Refresh after expiry/revocation/replay returns `401 INVALID_REFRESH_TOKEN`. Logout
revokes the whole current device family, clears client access state, and expires the
cookie using the exact original name/path/domain scope. It is idempotent for absent
or expired sessions after CSRF/transport validation. Logout does not log out other
devices or immediately invalidate already-issued access JWTs; their maximum remaining
lifetime is 15 minutes. Password change revokes all families. Production acceptance
requires browser tests for these behaviors through the real HTTPS proxy, not only
API tests. Local authentication tests cover these API/cookie rules; real deployed
browser acceptance and client token storage integration remain pending.

## Collections

| Method | Path                                      | Request                           | Success                              |
| ------ | ----------------------------------------- | --------------------------------- | ------------------------------------ |
| GET    | `/collections`                            | Pagination                        | `200`, collection list               |
| POST   | `/collections`                            | `name`, optional `description`    | `201`, collection                    |
| GET    | `/collections/{id}`                       | —                                 | `200`, collection                    |
| PATCH  | `/collections/{id}`                       | `name` and/or `description`       | `200`, collection                    |
| DELETE | `/collections/{id}`                       | —                                 | `204`                                |
| GET    | `/collections/{id}/items`                 | Pagination and saved-item filters | `200`, saved-item list               |
| PUT    | `/collections/{id}/items/{saved_item_id}` | Empty body                        | `204`, idempotent membership add     |
| DELETE | `/collections/{id}/items/{saved_item_id}` | —                                 | `204`, idempotent membership removal |

Collection object: `id`, `name`, `description`, `item_count`, `created_at`, `updated_at`.
Name: trimmed, 1–100 characters, case-insensitively unique per owner; description:
maximum 1,000 characters. Deleting a collection removes memberships and preserves
saved items. One saved item may belong to several collections.

## Metadata preview and products

`POST /products/extract` is protected. Body: `{"url": "https://store.example/product"}`.
Success `200`: `{"product": <ProductDraft>, "extraction_status": "complete or partial", "missing_fields": [], "warnings": []}`.
It creates no database product. Unsupported/blocked/unavailable sources return
`422 EXTRACTION_UNAVAILABLE` with a message to enter metadata manually. Do not
return upstream HTML or internal network details. Apply fetch controls in architecture.md.

ProductDraft fields:

| Field         | Rule                                                                            |
| ------------- | ------------------------------------------------------------------------------- |
| `source_url`  | Required HTTP(S) URL, maximum 2,048 characters; no embedded credentials         |
| `title`       | Required on save, 1–300 characters; may be absent in a partial preview          |
| `description` | Optional, maximum 5,000 characters                                              |
| `brand`       | Optional, maximum 100 characters                                                |
| `category`    | Optional catalog category slug, maximum 100 characters                          |
| `image_url`   | Optional HTTP(S) URL, maximum 2,048 characters; no embedded credentials         |
| `price`       | Optional nonnegative decimal string, up to 12 digits before and 2 after decimal |
| `currency`    | Required when price is supplied; optional otherwise                             |

Server derives `platform` from the source URL and controls provenance, visibility,
and embedding status. Render text as text, not raw HTML. An image URL is never
fetched by the backend without the same network protections as metadata extraction.

| Method | Path             | Behavior                                                                        |
| ------ | ---------------- | ------------------------------------------------------------------------------- |
| GET    | `/products`      | Protected; paginated eligible catalog products only                             |
| GET    | `/products/{id}` | Protected; catalog product or owner's private product                           |
| PATCH  | `/products/{id}` | Owner's private product only; editable draft fields excluding source URL; `200` |

Editing searchable product metadata queues re-embedding. Public catalog edits are
operator-controlled. Product responses contain `id`, draft fields, `platform`,
`visibility`, `availability`, `price_observed_at`, `created_at`, `updated_at`; exclude
owner identity and private ingestion details. Price observation time is nullable and
is server-controlled rather than a user-supplied assurance of freshness.
Catalog responses additionally include `attribution` entries with `text`, optional
`source_url`, and optional `license_url` as required by source permissions. Private
evidence paths and source correspondence never appear in responses. Visibility,
catalog status, approval, seed batch, and attribution are never client-writable draft fields.

General catalog listing/detail/new-save access requires catalog visibility, active
catalog status, approval, and unexpired permission. Existing saved references to a
withdrawn catalog row remain, but return `product: {"id": "<uuid>", "availability":
"unavailable"}` rather than redistributing withdrawn metadata. Normal product projections
use `availability: "active"`. Event shared-item lists omit unavailable catalog products.
Owner-private product access is independent of global catalog approval. Product edits
and saved-item deletion follow the ERD's owner/event lock order, including share cascades.

## Saved items

| Method | Path                | Behavior                                                          |
| ------ | ------------------- | ----------------------------------------------------------------- |
| GET    | `/saved-items`      | `200`, current user's paginated saved items                       |
| POST   | `/saved-items`      | Save accessible `product_id` OR a `product` draft; `201`          |
| GET    | `/saved-items/{id}` | `200`, owner's saved item                                         |
| PATCH  | `/saved-items/{id}` | Update optional private `notes` (maximum 2,000 characters); `200` |
| DELETE | `/saved-items/{id}` | `204`; delete memberships, preserve catalog product               |

Save request permits optional `notes` and `collection_ids` (maximum 50 unique IDs).
Exactly one of `product_id` and `product` is required. Repeated saves of the same
listing for one user return `409 ALREADY_SAVED` with the existing saved-item ID.
Resolve private draft canonical URLs within the owner scope; never reveal another
user's private submission. Validate all collection IDs before writing; the save and
memberships commit atomically.

Saved-item object: `id`, `product` (product response), `notes`, `collection_ids`,
`created_at`, `updated_at`. Private notes are never included in product responses.

Shared filters for saved items and catalog lists: `q` (maximum 200 characters),
`category`, `brand`, `platform`, `min_price`, `max_price`, `currency`, and `sort`.
Search `q` matches title, description, and brand case-insensitively. Default sort:
`newest`; alternatives: `price_asc`, `price_desc`, `title_asc`. Use ID tie-breakers;
put unknown prices last. Price bounds require currency and exclude unknown or
different-currency prices. Reject `min_price > max_price`. Collection lists additionally
scope results to the requested collection. Saved-item lists accept `collection_id`.

## Preferences and recommendations

`GET /users/me/preferences` returns categories, brands, budget bounds, and currency.
`PATCH /users/me/preferences` updates `categories`, `brands`, `budget_min`,
`budget_max`, and `currency`. Arrays hold up to 50 unique strings; default arrays are
empty and budgets are null. Validate budgets like price filters, including merged
existing state on PATCH. Success: `200` with the full preferences object.

`GET /recommendations` is protected. Parameters: `limit` (default 20, maximum 50),
optional `category`, `brand`, `platform`, `min_price`, `max_price`, `currency`.
Response:

```json
{
  "strategy": "personalized",
  "items": [
    {
      "product": {
        "id": "<uuid>",
        "title": "<real catalog product>",
        "source_url": "<original store URL>"
      },
      "score": 0.84,
      "reason_codes": ["SIMILAR_TO_SAVED_ITEMS", "MATCHES_CATEGORY"]
    }
  ]
}
```

The abbreviated product above uses the full product response in implementation.
Scores are ranking values in `[0, 1]`, not purchase probabilities. Use the ranking
policy in architecture.md. All results reference real, eligible, accessible catalog
rows with active catalog status, approval, valid permission, and ready embeddings
matching current metadata and configured model revision. Apply this predicate in the
query before ranking. Exclude saved canonical URLs as well as product IDs. Never
synthesize URLs, prices, or products. Private products may generate embeddings and
influence only their owner's profile; they are never candidates for another user.
Do not include withdrawn/permission-expired catalog vectors in user profiles either.
Fallback strategy is `catalog_fallback`, with `score: null` and
`reason_codes: ["CATALOG_DISCOVERY"]`. No eligible products returns `200` with
`items: []`. Every response additionally includes `empty_reason`, null for nonempty
results. Empty reasons are `NO_ELIGIBLE_CATALOG` (no active permission-approved catalog
rows), `CATALOG_EMBEDDINGS_PENDING` (such rows exist but none has a current ready
embedding), or `NO_MATCHING_PRODUCTS` (ready rows exist but filters/saved-listing
exclusion remove all). These report catalog state only, never another user's private
product/job counts. Embedding failures do not prevent saving or owner wishlist browsing.
Seed import is an operator CLI, not an unauthenticated ingestion endpoint. Its release
gate is permission evidence, 100 real listings in five categories, checked source URLs,
and current ready embeddings; empty fallback is not evidence the seeded MVP is complete.

## Runtime capabilities

`GET /capabilities` is unauthenticated and returns only public runtime flags, initially
`email_invitations_enabled` and `email_verification_enabled` (booleans). True requires validated sender configuration and
completed activation; it does not guarantee inbox delivery or remaining provider quota.
No hostnames, keys, account identifiers, or private job counts are exposed. Return
`Cache-Control: no-store`. Clients explain globally unavailable verification/delivery
without exposing individual account state. A host may explicitly choose a separate
general link when email is unavailable, never downgrade an email-bound invitation;
create/resend still enforce all checks independently.

## Event authorization and lifecycle

All event routes below use `/api/v1` and are protected except the explicitly public
invitation preview. An app admin has no implicit
host, assignment, or event-wishlist access. Only the current event host can perform
host operations; membership and ownership are read from the database on every request.
Return `404` for outsiders; return `403 HOST_REQUIRED` or `403 PARTICIPATION_REQUIRED`
for a known active member lacking the required event permission.

States: `open -> closed -> drawn -> completed`; host cancellation can move open,
closed, or drawn to `cancelled`. Terminal events are read-only. No reopen or redraw.
All roster mutations require open status and server time before signup deadline.
An elapsed deadline blocks joining even if the host has not explicitly closed signup.
Only a closed event can be drawn. At most 100 active memberships; at least three
active memberships with `participates: true` are required to close and draw.

### Event management

| Method | Path                          | Request / permission                                                          | Success                         |
| ------ | ----------------------------- | ----------------------------------------------------------------------------- | ------------------------------- |
| POST   | `/events`                     | Any user: event settings and optional `participates` (default false for host) | `201`, event and own membership |
| GET    | `/events`                     | Own active memberships; optional `status`, pagination                         | `200`, event list               |
| GET    | `/events/{event_id}`          | Active member                                                                 | `200`, event and own membership |
| PATCH  | `/events/{event_id}`          | Host, open only; editable settings                                            | `200`, event                    |
| POST   | `/events/{event_id}/close`    | Host; freeze eligible roster                                                  | `200`, closed event             |
| POST   | `/events/{event_id}/cancel`   | Host; nonterminal                                                             | `200`, cancelled event          |
| POST   | `/events/{event_id}/complete` | Host; drawn only                                                              | `200`, completed event          |

Settings: `name` (trimmed, 1–100 characters), optional `description` (up to 1,000),
`gift_budget` (required positive decimal string), `currency` (required three-letter code),
`signup_deadline`, `exchange_at` (UTC timestamps). On create, deadline must be in the
future and exchange must follow it. PATCH validates merged settings and requires open
status plus server time before the current signup deadline; otherwise return
`409 EVENT_LOCKED`. An elapsed deadline cannot be extended to reopen signup.

Event response: `id`, settings, `status`, host `{id, display_name}`, `member_count`,
`participant_count`, `drawn_at`, `created_at`, `updated_at`. Own membership contains
`id`, `role` (`host` or `participant`), `participates`, `status`, `joined_at`.
Role is derived from `events.host_user_id`; the host can also participate without
acquiring a second membership. Creating an event creates its host membership atomically.

### Membership and invitation links

| Method | Path                                             | Request / permission                           | Success                                                                                 |
| ------ | ------------------------------------------------ | ---------------------------------------------- | --------------------------------------------------------------------------------------- |
| GET    | `/events/{event_id}/members`                     | Active member; pagination                      | `200`, roster projections                                                               |
| PATCH  | `/events/{event_id}/members/me`                  | Self; `participates` boolean, open signup only | `200`, own membership                                                                   |
| DELETE | `/events/{event_id}/members/me`                  | Non-host self, open signup only                | `204`, withdraw and remove shares                                                       |
| DELETE | `/events/{event_id}/members/{member_id}`         | Host; non-host target, open signup only        | `204`, mark removed and remove shares                                                   |
| POST   | `/events/{event_id}/invitations`                 | Host, open signup; delivery options below      | `201` link invitation or `202` queued email                                             |
| GET    | `/events/{event_id}/invitations`                 | Host; pagination                               | `200`, invitation metadata, no tokens                                                   |
| DELETE | `/events/{event_id}/invitations/{invitation_id}` | Host; revoke an unused invitation              | `204`, idempotent                                                                       |
| POST   | `/invitations/preview`                           | Optional auth; JSON `token`                    | `200`, limited summary and account action, no consumption                               |
| POST   | `/invitations/accept`                            | Required auth; JSON `token`                    | `201` new membership or `200` existing active membership; consumes a valid unused token |

Roster projections: membership `id`, `display_name`, computed `role`, `participates`,
`joined_at`. Exclude emails, assignments, shared-item counts, and wishlist contents.
Active hosts can see withdrawn/removed membership metadata via an optional
`include_inactive=true`; other members cannot. Host membership cannot withdraw,
be removed, or transfer ownership in the MVP.

Use exactly one discriminator: required `invitation_type: email_bound | shareable_link`.
Email-bound invites require immutable normalized recipient_email and verified matching
user email at acceptance; possession alone is insufficient. Shareable links have no
recipient_email and retain eligibility without an email-verification requirement. Type
cannot change after creation. No delivery_method field remains. Email availability or
verification failure must never convert an email-bound invitation to a general link.

Both routes take a secret token string of 40–256 characters, never a token in a query
parameter. Expiry defaults to signup_deadline and cannot exceed it. General links are
`<WEB_BASE_URL>/join#token=<token>`. Email-bound links add `&email=<URL-encoded invited
email>` to that fragment solely to support a locked signup prefill. The email/token
fragment is untrusted input; signup and acceptance enforce the stored recipient on
the backend. Remove fragments after capture, disable analytics/third-party scripts on
join/verify pages, use no-referrer, and do not nest the invitation into a verification URL.

Preview is public for a valid token, rate-limited, POST-only, and no-store. Response:
`invitation_type`, `expires_at`, limited `event` (`name`, `host_display_name`, `gift_budget`,
`currency`, `signup_deadline`, `exchange_at`, `signup_open`), `recipient_email_hint`
(masked for email-bound, null for general links), and `next_action`. Anonymous valid
preview returns `login_or_signup`; authenticated next_action is `switch_account`,
`verify_email`, or `accept` according to the caller's own current database state.
Never return has_account, email-exists, user IDs, full recipient email, roster, notes,
assignments, member lists, or token digests. A matching authenticated user already sees
their own full email through `/users/me`; preview does not need to disclose it separately.
Masked hints reveal at most the first local/domain characters and no account state.
The client must offer both login and signup without inferring which exists.

Acceptance resolves the digest without locking only to locate the event, then locks
the authenticated user FOR NO KEY UPDATE, event, invitation, and membership in that
order. Reload current user email/email_verified_at and all token/state predicates after
locking; do not trust an earlier ORM instance or JWT email claim. For email_bound,
reject mismatch before checking verification; general links skip both email-specific
checks. Then enforce signup status/deadline, capacity, active membership eligibility,
and single-use state. New membership plus invitation consumption commit together.
An already-active member can consume a valid unused invitation and receive 200 without
another membership/capacity slot; all consumed tokens subsequently return 409, including
same-user retries. Recover a lost successful response through GET /events. Withdrawal
or removal is not reactivated. Any failed acceptance rolls back without consumption
or membership/notification creation. Revocation never removes an existing membership.

| Condition                                             | HTTP / error code                                          |
| ----------------------------------------------------- | ---------------------------------------------------------- |
| No valid authentication on accept                     | `401` / existing authentication error                      |
| Unknown or malformed token                            | `404 INVITATION_INVALID` (schema-invalid type/length: 422) |
| Known revoked token                                   | `410 INVITATION_REVOKED`                                   |
| Known expired token                                   | `410 INVITATION_EXPIRED`                                   |
| Known consumed token                                  | `409 INVITATION_ALREADY_USED`                              |
| Valid email-bound token, different current user email | `403 INVITATION_EMAIL_MISMATCH`                            |
| Matching email but unverified                         | `403 EMAIL_VERIFICATION_REQUIRED`                          |
| Closed/non-open event or signup deadline reached      | `409 EVENT_LOCKED`                                         |
| No room for a new member                              | `409 EVENT_FULL`                                           |
| Withdrawn/removed membership                          | `409 MEMBERSHIP_INACTIVE`                                  |

For known tokens, check revoked → expired → consumed before eligibility errors; do
not return event/account details in errors. Preview and invitation-bound registration
use the same invalid/revoked/expired/used errors without consuming anything. Public
preview 30/minute/IP and accept 10/minute/user are initial configurable limits, backed
by public IP abuse protection too. Preserve all event/share/assignment authorization.

### Invitation resume in Next.js and Expo

Persist only pending token/type/expiry, optional untrusted email prefill, and the fixed
join route: web same-tab sessionStorage, Expo secure storage. Retain it through login,
signup, verification, and intentional account switching; do not persist arbitrary return
URLs or put tokens into auth request URLs. Clear expired/discarded/successful context.
Verification-required and wrong-account states retain context; show the current account
and masked invitation hint, offer switch account, and never claim email was verified
from the form. Email-bound signup locks the delivered invited-email prefill and sends
invitation_token; if prefill is absent, ask the user for the invited address and validate it.

After explicit verification in the same or another browser tab, refetch `/users/me` on
focus/return and refetch preview. Confirming another user's token must not mark the
current session verified. On mobile, the mailbox link can confirm on web; the mobile
app retains pending context and refetches on foreground. Offer explicit Accept only
when eligible, never auto-join on login/signup/verification. Display expired, used,
revoked, mismatch, verification-required, and success states without exposing private
event contents. Successful acceptance navigates to the separate Secret Santa card/section;
event_wishlist_shares and personal collection boundaries are unchanged.

### Invitation email delivery

Creation body: required `invitation_type`, optional expires_at. For email_bound require
normalized recipient_email (maximum 254 characters) and Idempotency-Key; it is the
immutable identity binding, not just a delivery destination. The host must have a
verified current email or receive `403 EMAIL_VERIFICATION_REQUIRED`. For shareable_link,
recipient_email is forbidden (even null), no email job is created, and no verified-host
requirement is added. Reject delivery_method and unknown input fields with 422.
One request creates one invitation; a host sending several addresses submits individual
requests and receives separate statuses. Limit to 100 created invitations per host per
hour and 5 email invitations per normalized recipient/event per hour, including replacements;
these initial limits are configurable, enforced server-side, and return `429` when exceeded.
Additionally enforce an application-wide daily email-send budget below the current
provider account quota, reserving capacity for retries. Admission returns
`429 EMAIL_QUOTA_EXCEEDED` with Retry-After if there is no delivery budget; create no
new invitation/job and retain user input. A separate general-link creation requires an
explicit host choice explaining its broader access; never silently convert or reuse
the email-bound token. General invitations
remain subject to their own abuse limit but do not consume email quota. Never hardcode
a provider marketing allowance as guaranteed account capacity.

For email-bound creation require `Idempotency-Key` (a client-generated UUID). Store a unique
event/key and canonical request hash. The same key/body returns the original queued
invitation response without creating/sending another; reuse with a different body returns
`409 IDEMPOTENCY_CONFLICT`. Keep this record for the event lifetime. The link creation
response contains `id`, `invitation_type: shareable_link`, `expires_at`, `token`, `invite_url`.
The email response contains `id`, `invitation_type: email_bound`, `expires_at`,
`recipient_email`, `delivery_status`, `delivery_job_id`, without token/link.
Both responses and host invitation lists use no-store caching. Lists expose recipient
email only to the host, never ordinary members or the admin dashboard.

Email returns `202` after the invitation and encrypted outbox payload commit, not after
delivery. Status is `queued`, `sending`, `sent`, `failed`, or `suppressed`; expose generic
failure codes only, never SMTP credentials/provider response bodies. `sent` means provider
acceptance, not inbox receipt. The host polls the existing invitation-list route for status.
If sending is disabled/misconfigured, return `503 EMAIL_UNAVAILABLE` without creating
an invitation; the UI retains addresses and may offer separate explicit general-link
creation with its access warning, never an automatic fallback or same-token downgrade.

`POST /events/{event_id}/invitations/{invitation_id}/resend` requires host permission,
verified host email, open signup, an unaccepted/unrevoked/unexpired email_bound invitation in final `failed` state,
and a fresh Idempotency-Key. Atomically revoke the failed invitation and create a
replacement invitation with a fresh token and email job for the same address/expiry.
Return `202` with replacement metadata. A retry with the same key returns the same
replacement before revalidating the now-revoked original. Other states return
`409 INVITATION_NOT_RESENDABLE`. Automatic worker retries reuse the same token/job
and are capped at three attempts with backoff; the explicit resend issues a new token.

Workers clear encrypted link payloads on sent/final failure/suppression, recover stale
claims, and skip invitations that are revoked, expired, accepted, or no longer open.
Worker quota exhaustion/provider throttling keeps the job queued with
`last_error_code: EMAIL_QUOTA_EXCEEDED` or `EMAIL_RATE_LIMITED` and an appropriate
next attempt time; do not exhaust three immediate retries. Admission deferral consumes
no send attempt; a provider network submission does. Before resuming after a quota
reset, recheck expiry/event state and suppress invalid invitations. Host-list delivery
metadata includes these generic codes and `next_attempt_at`, without encrypted payloads.
Check validity immediately before provider submission; a concurrent revoke can still
deliver an unusable email. A crash after provider acceptance may cause duplicate mail;
the single-use invitation remains safe and no exactly-once delivery is promised.
Invitation messages contain only the event name, host display name, budget/currency,
signup and exchange dates, and email-bound join link with signup prefill. Verification
messages are the only additional account email: explain the signup/resend request,
bound address, expiry, and explicit verification action; advise ignoring unsolicited
requests. No assignments, private wishlist contents, reminder campaigns, or other
notification emails are included. Both message types share the existing outbox/provider.

### Event wishlist sharing

Dashboard event wishlist cards/sections are visually separate from personal collections.
Use `GET /events` for the cards, `GET /saved-items` (including each item's
`collection_ids`) for the selection picker, and the event-specific wishlist routes
below for selections. Users may choose saved items from any collection or items with
empty `collection_ids`. Sharing does not create/change a collection or collection
membership. Personal collection moves do not alter shares. The same saved item may
be selected independently in multiple events; every request checks that event's
membership and sharing permissions. This UI requirement needs no new API routes.

| Method | Path                                          | Permission                                    | Success                                   |
| ------ | --------------------------------------------- | --------------------------------------------- | ----------------------------------------- |
| GET    | `/events/{event_id}/wishlist`                 | Self, active opted-in member                  | `200`, own explicitly shared item list    |
| PUT    | `/events/{event_id}/wishlist/{saved_item_id}` | Self-owned saved item, active opted-in member | `204`, idempotent share                   |
| DELETE | `/events/{event_id}/wishlist/{saved_item_id}` | Same ownership check                          | `204`, idempotent unshare                 |
| GET    | `/events/{event_id}/my-assignment/wishlist`   | Assigned giver, drawn event only              | `200`, recipient's currently shared items |

Own sharing operations are allowed in open, closed, and drawn events. Completion or
cancellation disables these operations and assignment/wishlist reads with
`409 EVENT_NOT_ACTIVE`. Maximum 100 shared items per member per event. Sharing grants
access only through the event-specific recipient endpoint; general `/products/{id}`
and `/saved-items/{id}` access rules remain unchanged. Never automatically share a collection.

The recipient wishlist uses the standard paginated envelope. Each item contains
`share_id`, `title`, `description`, `brand`, `category`, `image_url`, `source_url`, `platform`,
`price`, and `currency`; descriptions are optional product text, not private notes.
Do not return saved-item IDs, product owner IDs, notes, or collection memberships.
All shared product content must satisfy owner-or-assigned-giver access on every read.
Hosts have no recipient-wishlist override. A giver can still follow the source URL;
sharing does not make the underlying private listing generally accessible or catalog-eligible.
Return `Cache-Control: no-store`; edits/revocations affect subsequent reads, not already
seen information. Deleting a saved item or removing a membership removes its shares.

### Draw and assignment privacy

| Method | Path                               | Permission                                          | Success                                             |
| ------ | ---------------------------------- | --------------------------------------------------- | --------------------------------------------------- |
| POST   | `/events/{event_id}/draw`          | Host; closed event, at least three opted-in members | `201`, draw summary; repeated committed draw `200`  |
| GET    | `/events/{event_id}/draw`          | Host only                                           | `200`, draw summary; `409 DRAW_NOT_RUN` before draw |
| GET    | `/events/{event_id}/my-assignment` | Active opted-in member; drawn event                 | `200`, own recipient only                           |

Draw summary: `id`, `event_id`, `participant_count`, `drawn_at`; no assignment map.
Assignment response: `event_id`, `draw_id`, recipient `{display_name}`, event
`gift_budget`, `currency`, `exchange_at`, and the event-scoped wishlist path. A host
who opted in can call the same endpoint for their own recipient only.

Drawing validates a frozen eligible roster, uses secure shuffling with rejection of
self-matches (maximum 100 attempts), and saves all assignments and drawn state atomically.
On generation failure return `503 DRAW_GENERATION_FAILED` without partial writes.
Every eligible member gives once and receives once; odd counts and mutual assignments
are supported. Exclusions and redraws are deferred. Repeated/concurrent draw requests
return the existing summary once committed; never replace assignments. Terminal events
reject POST draw with `409 EVENT_NOT_ACTIVE`, even if a summary remains readable by the host.

Before a draw return `409 DRAW_NOT_RUN` for an eligible member's assignment request;
for a nonparticipating member return `403 PARTICIPATION_REQUIRED`. Cancelled/completed
events return `409 EVENT_NOT_ACTIVE`. There is no endpoint to retrieve a participant's
giver or the full map, including for hosts/admins. Assignment responses are no-store
and excluded from request/response logging. Lock membership, sharing, and event-state
mutations consistently so revocation cannot race into unauthorized reads/writes.

## In-app notifications

| Method | Path                          | Behavior                                                                                     |
| ------ | ----------------------------- | -------------------------------------------------------------------------------------------- |
| GET    | `/notifications`              | Own notifications; pagination, optional `unread_only=true`; newest first with ID tie-breaker |
| GET    | `/notifications/unread-count` | `200 {"count": 0}`, own unread count                                                         |
| PATCH  | `/notifications/{id}`         | Body `is_read` boolean; `200`, updated own notification                                      |
| POST   | `/notifications/read-all`     | Empty body; mark own rows present at statement time read; `204`                              |

Notification object: `id`, `type`, `event_id`, `message`, `created_at`, `read_at`.
Server-generated types/messages: `INVITATION_ACCEPTED` (host: "Someone joined your
event"), `DRAW_READY` (each opted-in participant: "Your assignment is ready"), and
`EVENT_CANCELLED` (active members: "This event was cancelled"). Create rows in the
business transaction with a per-user unique deduplication key. Never accept arbitrary
notification bodies from clients or include recipient identities, tokens, or private content.
Unowned IDs return `404`; marking already-read/unread state is idempotent. All responses
are no-store. Notification click destinations resolve event state and permissions afresh.

Clients fetch on opening/foregrounding and poll every 60 seconds only while foregrounded
and authenticated. No WebSockets, background delivery, push tokens, Android push,
browser push, or notification email delivery is included.

## Read-only platform administration

The minimum dashboard target is the user list below. Overview analytics, organization
grouping, hosted/participating counts, and event-role drilldowns are explicitly optional
and may be deferred to protect the 14-day core flow. The corresponding optional routes
are not advertised/registered until implemented; do not return fabricated report data.

The dashboard is web-only. Every `/admin/*` request requires a valid access token plus
a current database `platform_role=admin`; a stale token role or UI state is insufficient.
Return `403 ADMIN_REQUIRED` to authenticated non-admins and `401` to unauthenticated
callers. Admin role does not grant event access through ordinary event endpoints.

| Method | Path                                 | Response                                                                                  |
| ------ | ------------------------------------ | ----------------------------------------------------------------------------------------- |
| GET    | `/admin/overview`                    | Optional: usage-count object defined below                                                |
| GET    | `/admin/users`                       | Paginated registered-user projections; optional `q`, `platform_role`, `organization_name` |
| GET    | `/admin/users/{user_id}/event-roles` | Optional: paginated event-role projections for that user                                  |
| GET    | `/admin/organizations`               | Optional: paginated self-declared organization-label counts; optional `q`                 |

Overview: `total_users`, `new_users_last_7_days`, `users_by_platform_role`,
`total_saved_items`, `catalog_product_count`, `total_events`, `events_by_status`,
`organization_label_count`, `generated_at`. Seven-day counts use server UTC and
registered timestamps, not inferred activity. Usage means stored counts here; page
views, session tracking, and analytics pipelines are deferred.

Admin user projection: `id`, `email`, `display_name`, `organization_name`,
`platform_role`, `created_at`. Optional reporting adds `hosted_event_count` and
`participating_event_count`; omit these fields until supported.
Hosted count includes events owned in any state; participating count includes active
opted-in memberships in any state. Roles detail includes `event_id`, `event_name`,
`event_status`, computed `role`, `participates`, and `membership_status`; never assignments.
Do not flatten host/participant into platform roles. User list `q` matches display name
or email (maximum 200 characters); role is an exact enum filter, organization filter
matches trimmed name case-insensitively. Order users by registration descending plus ID.

Organization projection: `organization_name`, `registered_user_count`. Group using
`lower(trim(organization_name))`, omit null/empty labels, and choose the minimum trimmed
spelling as the representative display name. `q` matches labels case-insensitively;
order by normalized label. These are self-reported labels, not verified organizations.
The profile label does not scope events or grant organization-wide permissions.

Dashboard routes are read-only, paginated where applicable, no-store, and audited to
restricted structured logs using actor ID, route template, and timestamp; never log
returned user lists, search values, tokens, assignment maps, or private wishlists.
No admin write/delete/role-management endpoints or account impersonation are included.
Provision initial app admins through restricted operational tooling. Do not add
assignment, recipient wishlist, invitation-token, or email-outbox inspection to this dashboard.

## Verification revision: compatibility and implementation boundary

Implemented auth changes and remaining invitation contracts:

- Implemented POST /auth/register changed from 201/UserResponse and duplicate-email
  409 to uniform 202; OpenAPI and backend registration tests are updated. Future clients
  must not expect a user ID, token, or account-existence signal from signup.
- Login, refresh, GET/PATCH /users/me responses add nullable email_verified_at; it is
  server-controlled and does not grant invitation permission through cached claims.
- Proposed invitation creation replaces delivery_method with required invitation_type;
  recipient_email becomes immutable identity binding for email_bound, absent for links.
- Proposed preview becomes optional-auth, account-safe, and supports pre-login UX.
- Proposed acceptance removes same-user consumed-token idempotent success and the
  unused-token no-consumption shortcut for existing active members. State-specific
  INVITATION_EXPIRED/REVOKED/ALREADY_USED errors replace the previous catch-all.
- Implemented email_outbox initially supports verification only, with a required unique
  verification_token_id and message_type constrained to email_verification. Forward
  event migrations will add the nullable invitation target and exact-one-target CHECK.
  Capabilities report email_verification_enabled and false for email_invitations_enabled;
  enabling verification requires validated SMTP configuration and explicit operator enablement.

The proposed defaults and remaining product decisions are listed in architecture.md.
Integration acceptance must cover matching verified, mismatched, and matching-unverified
users; forged signup email; general links; used/expired/revoked tokens; last-slot and
same-token races; single-use verification, resend races and future email reset; uniform
public responses; and web/mobile resume. Use real PostgreSQL for race-sensitive tests.
Existing auth rotation/cookie/CSRF and private wishlist/assignment authorization must
remain intact. None of these new tests is implemented or claimed passing by this revision.

## Health endpoints already implemented

- `GET /health`: `200 {"status": "ok"}`; process liveness.
- `GET /ready`: `200 {"status": "ready"}` when database and vector extension are available;
  otherwise `503` using the current FastAPI `detail` response format.
- `/docs` and `/openapi.json` describe implemented endpoints only. Keep the future
  generated OpenAPI schema consistent with this contract as features are introduced.
