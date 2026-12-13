# Initial database ERD

Status: target MVP schema. The vector extension, users, and refresh sessions have
implemented migrations; the remaining tables below are future work. Authentication
integration tests exercise migration upgrade/downgrade and database constraints.
The auth extension implements users.email_verified_at, email_verification_tokens,
and a verification-only email_outbox in forward migration fee2381c2362. Existing
accounts remain unverified and refresh-session schema is unchanged. Invitation binding
and the future shared invitation target remain planned; the ERD shows that full target.
Related: [architecture](architecture.md), [API contracts](api-contracts.md).

## Relationships

```mermaid
erDiagram
    USERS ||--o{ REFRESH_SESSIONS : authenticates
    USERS ||--o{ EMAIL_VERIFICATION_TOKENS : verifies_email
    EMAIL_VERIFICATION_TOKENS ||--o| EMAIL_OUTBOX : queues_verification
    USERS o|--o{ PRODUCTS : submits_privately
    USERS ||--o{ SAVED_ITEMS : saves
    USERS ||--o{ COLLECTIONS : owns
    USERS ||--o| USER_PREFERENCES : configures
    PRODUCTS ||--o{ SAVED_ITEMS : referenced_by
    PRODUCTS ||--o| PRODUCT_EMBEDDINGS : embeds
    COLLECTIONS ||--o{ COLLECTION_ITEMS : contains
    SAVED_ITEMS ||--o{ COLLECTION_ITEMS : belongs_to
    USERS ||--o{ EVENTS : hosts
    USERS ||--o{ EVENT_MEMBERSHIPS : joins
    EVENTS ||--|{ EVENT_MEMBERSHIPS : includes_host
    EVENTS ||--o{ EVENT_INVITATIONS : invites
    EVENT_MEMBERSHIPS o|--o{ EVENT_INVITATIONS : claims
    EVENTS ||--o| EVENT_DRAWS : drawn_once
    EVENT_DRAWS ||--|{ EVENT_ASSIGNMENTS : assigns
    EVENT_MEMBERSHIPS ||--o{ EVENT_ASSIGNMENTS : gives_in
    EVENT_MEMBERSHIPS ||--o{ EVENT_ASSIGNMENTS : receives_in
    EVENT_MEMBERSHIPS ||--o{ EVENT_WISHLIST_SHARES : shares
    SAVED_ITEMS ||--o{ EVENT_WISHLIST_SHARES : selected_for
    EVENTS ||--o{ EVENT_WISHLIST_SHARES : scopes
    EVENT_INVITATIONS ||--o| EMAIL_OUTBOX : queues
    EVENT_INVITATIONS o|--o{ EVENT_INVITATIONS : replaces
    USERS ||--o{ NOTIFICATIONS : receives
    EVENTS ||--o{ NOTIFICATIONS : concerns

    USERS {
        uuid id PK
        text email UK
        timestamptz email_verified_at
        text password_hash
        text display_name
        text platform_role
        text organization_name
        timestamptz created_at
        timestamptz updated_at
    }
    REFRESH_SESSIONS {
        uuid id PK
        uuid user_id FK
        uuid family_id
        text token_hash UK
        text client_type
        timestamptz expires_at
        timestamptz revoked_at
        timestamptz consumed_at
        uuid replaced_by_id FK
        text revocation_reason
        timestamptz created_at
    }
    EMAIL_VERIFICATION_TOKENS {
        uuid id PK
        uuid user_id FK
        text email_snapshot
        text token_hash UK
        timestamptz expires_at
        timestamptz consumed_at
        timestamptz revoked_at
        timestamptz created_at
    }
    PRODUCTS {
        uuid id PK
        uuid owner_user_id FK
        text source_url
        text canonical_url
        text platform
        text title
        text description
        text brand
        text category
        text image_url
        numeric price
        char currency
        text visibility
        text catalog_status
        text source_kind
        text source_reference
        text license_reference
        text seed_batch_id
        jsonb attribution
        timestamptz permission_expires_at
        timestamptz source_checked_at
        timestamptz price_observed_at
        text embedding_input_hash
        timestamptz publication_consent_at
        timestamptz catalog_approved_at
        timestamptz created_at
        timestamptz updated_at
    }
    SAVED_ITEMS {
        uuid id PK
        uuid user_id FK
        uuid product_id FK
        text notes
        timestamptz created_at
        timestamptz updated_at
    }
    COLLECTIONS {
        uuid id PK
        uuid user_id FK
        text name
        text description
        timestamptz created_at
        timestamptz updated_at
    }
    COLLECTION_ITEMS {
        uuid collection_id PK, FK
        uuid saved_item_id PK, FK
        uuid user_id FK
        timestamptz created_at
    }
    USER_PREFERENCES {
        uuid user_id PK, FK
        jsonb categories
        jsonb brands
        numeric budget_min
        numeric budget_max
        char currency
        timestamptz updated_at
    }
    PRODUCT_EMBEDDINGS {
        uuid product_id PK, FK
        vector embedding
        text model_name
        text model_revision
        text input_hash
        text status
        integer attempt_count
        timestamptz claimed_at
        uuid claim_token
        timestamptz lease_expires_at
        text claimed_input_hash
        text last_error_code
        timestamptz updated_at
    }
    EVENTS {
        uuid id PK
        uuid host_user_id FK
        text name
        text description
        numeric gift_budget
        char currency
        timestamptz signup_deadline
        timestamptz exchange_at
        text status
        timestamptz created_at
        timestamptz updated_at
    }
    EVENT_MEMBERSHIPS {
        uuid id PK
        uuid event_id FK
        uuid user_id FK
        boolean participates
        text status
        timestamptz joined_at
        timestamptz updated_at
    }
    EVENT_INVITATIONS {
        uuid id PK
        uuid event_id FK
        text token_hash UK
        text invitation_type
        text recipient_email
        uuid idempotency_key
        text request_hash
        uuid replaces_invitation_id FK
        uuid accepted_by_member_id FK
        timestamptz expires_at
        timestamptz accepted_at
        timestamptz revoked_at
        timestamptz created_at
    }
    EVENT_DRAWS {
        uuid id PK
        uuid event_id FK, UK
        integer participant_count
        timestamptz drawn_at
    }
    EVENT_ASSIGNMENTS {
        uuid draw_id PK, FK
        uuid event_id FK
        uuid giver_member_id PK, FK
        uuid recipient_member_id FK
    }
    EVENT_WISHLIST_SHARES {
        uuid id PK
        uuid event_id FK
        uuid member_id FK
        uuid user_id FK
        uuid saved_item_id FK
        timestamptz created_at
    }
    EMAIL_OUTBOX {
        uuid id PK
        text message_type
        uuid invitation_id FK, UK
        uuid verification_token_id FK, UK
        text encrypted_payload
        text status
        integer attempt_count
        timestamptz next_attempt_at
        timestamptz claimed_at
        uuid claim_token
        timestamptz lease_expires_at
        timestamptz sent_at
        date send_window_date
        integer send_window_attempts
        text last_error_code
        timestamptz created_at
        timestamptz updated_at
    }
    NOTIFICATIONS {
        uuid id PK
        uuid user_id FK
        uuid event_id FK
        text type
        text dedupe_key
        text message
        timestamptz read_at
        timestamptz created_at
    }
```

## Types, constraints, and indexes

### Verified-email additions (implemented for auth)

- Add nullable users.email_verified_at with no default verification of existing rows.
  Keep the unique normalized account email; verification is proof of that current
  address, not an independent client-writable boolean. Existing profile PATCH cannot
  edit email or verified state. Use identical trim/lowercase validation for account
  emails, recipient_email, and email_snapshot; do not apply provider alias rules.
- email_verification_tokens has UUID PK, user FK with ON DELETE CASCADE, normalized
  immutable email_snapshot, unique SHA-256 token digest, and UTC lifecycle timestamps.
  Check email_snapshot = lower(btrim(email_snapshot)), length 1–254, and digest format
  of 64 lowercase hexadecimal characters; generated plaintext has at least 256 bits entropy.
  Check expires_at > created_at and forbid simultaneous consumed_at/revoked_at.
  Initial lifetime is 60 minutes. Index user_id, expiry, and one outstanding token per
  user via a partial unique index WHERE consumed_at IS NULL AND revoked_at IS NULL.
  Do not put now() in the partial predicate: issuance revokes expired outstanding rows
  before inserting the next one, under the same user lock.
  A migration trigger rejects changes to token user/email/digest/creation/expiry identity;
  only consumption and revocation timestamps may be updated through its lifecycle.
- Digest lookup before locking may only identify the user. Confirmation locks that
  user FOR NO KEY UPDATE, then verification row, refreshes ORM state, and checks
  actual current email, expiry using a fresh clock, unused/unrevoked state, and digest.
  Atomically consume the token and set email_verified_at. Exactly one concurrent
  confirmer succeeds; replay cannot change verified state or create a session/member.
- Issuance/resend takes provider quota advisory lock if required, then user lock, then
  token rows in ID order; revoke old outstanding tokens and insert replacement/outbox
  together. Queue/config/quota failure must preserve any still-valid predecessor.
  An unchanged public 202 response hides unknown/already-verified/rate-suppressed
  account branches. New registration may persist an unverified user without a token
  when sending is globally unavailable, with the same public response; later resend
  starts issuance. Do not overwrite existing account credentials on duplicate signup.
- Verification token issuance and confirmation never consume event invitations.
  Register with invitation_token does only non-locking/non-consuming token/type/email
  validation and cannot reserve capacity or guarantee the invitation remains usable.
  Acceptance later revalidates everything under its own locks. This avoids acquiring
  user locks after invitation/event locks during registration.
- Future email change is not an MVP endpoint. It must lock user, reset email_verified_at,
  revoke every outstanding verification token, suppress old verification mail, and revoke
  refresh families with a future email_change reason. Already consumed/revoked records
  cannot be revived if the address is later changed back. Token email_snapshot must
  always match the locked current email; app/service validation covers this cross-table
  invariant rather than a CHECK that reads users. Refresh rotation/transport is unchanged.

### Existing wishlist/auth constraints

- Use UUID primary keys, timezone-aware timestamps, and `NUMERIC(14,2)` for prices
  and budgets. Store currency as a validated three-letter code. Keep unknown values null.
- Email is normalized before insert and has a unique index. Never store plaintext
  passwords or refresh tokens. Hash refresh tokens with a cryptographic digest of
  securely generated high-entropy tokens; use Argon2id specifically for passwords.
- `users.platform_role IN ('user', 'admin')`, default `user`. An app-admin role does
  not grant event host or recipient-read permissions. Event roles are derived from
  host ownership and active membership; there is no global host role or stored
  event-role field that can drift from ownership.
- `users.organization_name` is nullable, trimmed, and 1–150 characters when set.
  It is a self-declared profile label, not a foreign key or tenant boundary. There is
  no organizations table or organization RBAC in this milestone. Admin label counts
  group by `lower(trim(organization_name))`, exclude null/empty values, and display
  the minimum trimmed spelling within each group. Index this normalized expression
  if user-list/grouping performance requires it.
- Index refresh sessions by user, family, and expiry. Keep rotated token hashes until
  the family expires so reuse detection remains possible. Rotation/revocation is transactional.
- Each refresh row represents one token version. All versions in a device family keep
  the same absolute expiry, user, and transport. `consumed_at` and `replaced_by_id`
  are either both null or both set; successor is a same-user/same-family self-reference
  enforced with `UNIQUE(id, family_id, user_id)` plus the composite foreign key.
  Forbid self-successors and multiple predecessors pointing at the same successor.
  `revocation_reason` is nullable until revocation, then `logout`, `password_change`,
  or `replay`; consumption is tracked separately from revocation.
  Rotation/replay/logout/password-change acquire the user's `FOR NO KEY UPDATE` row
  lock before inspecting token state. A consumed token causes family revocation;
  commit this security side effect before returning 401 rather than rolling it back
  with the error. Logout revokes all rows in that family; password change all user families.
- Products use `visibility IN ('private', 'catalog')`; private products require an owner.
  `source_kind IN ('manual', 'metadata', 'licensed_import')`. New user rows default to private.
  Catalog rows require recorded approval and source permission information; publishing a
  user contribution additionally requires consent. An import can have a null owner.
- `catalog_status IN ('not_listed', 'active', 'withdrawn')`, default not_listed.
  Private rows must be not_listed. Catalog rows are active or withdrawn; active
  requires approval and a nonempty permission/license evidence reference. Discovery
  and new catalog saves additionally check permission expiry at query time. Embedding
  status is independent: a private product may have a ready vector without approval.
- `seed_batch_id` references an immutable versioned seed manifest artifact, not a new
  ingestion subsystem/table. The artifact records source/version/record identities,
  permission evidence, allowed fields, attribution rules, review date, and optional expiry.
  Use existing canonical URL uniqueness for idempotent reimport. Product-specific
  rights exceptions and public attribution are stored on the product; restricted evidence
  references are not returned to clients. `attribution` is a validated array of public
  text/source/license entries, not a place to store correspondence or credentials.
- Source URLs have `source_checked_at`; permitted price observations use
  `price_observed_at`. Unknown prices remain null. Permission withdrawal excludes
  catalog metadata/vectors from candidate/profile use; existing saved references remain
  as unavailable projections until an operator-approved replacement is available.
- Use a partial unique index on `(owner_user_id, canonical_url)` for private products
  and a separate partial unique index on `canonical_url` for catalog products.
  This deduplicates within each visibility scope without leaking private submissions.
  Promotion must reconcile an existing catalog URL transactionally rather than violate uniqueness.
- `price >= 0`; non-null price requires currency. Budgets are nonnegative, require
  currency when present, and satisfy `budget_min <= budget_max` when both exist.
- Saved items have `UNIQUE(user_id, product_id)` and an index on `(user_id, created_at, id)`.
  The API additionally rejects a canonical listing already saved across private/catalog
  scopes; serialize saves for a user using a transaction-scoped user-row lock to avoid races.
- Collection names are trimmed; use `UNIQUE(user_id, lower(name))` as a unique expression
  index. Index `(user_id, created_at, id)` for collection lists.
- Collection membership has composite primary key `(collection_id, saved_item_id)`.
  Add `UNIQUE(id, user_id)` to collections and saved items, then composite foreign keys
  `(collection_id, user_id)` and `(saved_item_id, user_id)` to enforce matching owners
  at the database layer. Index `saved_item_id` for removal and reverse lookup.
- Preferences are one row per user, created at registration or lazily on first update.
  Store validated arrays of strings in JSONB; apply shape and size validation in API schemas.
- Embeddings use pgvector `vector(384)`. One active model per product in the MVP;
  a future model change replaces/rebuilds the row after recording its new revision.
  `status IN ('pending', 'processing', 'ready', 'failed')`; ready requires a non-null
  vector, input hash, and model revision. Index pending/processing status and claim time.
  Guard completion with the claimed input hash so an edit during processing cannot
  publish an outdated vector. Do not return internal error text to clients.
- Product `embedding_input_hash` tracks current normalized embedding text; edits update
  it and mark the embedding pending in the same transaction. Each worker claim stores
  `claim_token`, `claimed_input_hash`, and `lease_expires_at` before releasing the row
  lock for inference. Completion requires the active claim token, unexpired lease,
  matching current product hash, and configured model revision; stale completion is
  discarded. Reclaim an expired processing lease with a new token. Ready rows require
  `input_hash = products.embedding_input_hash`, enforced in reads/service logic because
  a CHECK cannot compare tables. Private and catalog records both use this lifecycle;
  embedding worker selection must not filter exclusively to catalog visibility.
- Add product indexes for catalog visibility/category/platform as queries require.
  Start keyword search with parameterized case-insensitive matching. Add search and
  vector indexes based on measured query plans rather than guessing catalog scale.

## Event constraints and transaction boundaries

- Events have exactly one `host_user_id`, an active membership for that user created
  in the same transaction, `gift_budget > 0`, required currency, and
  `exchange_at > signup_deadline`. Status is `open`, `closed`, `drawn`, `completed`,
  or `cancelled`. Enforce transitions in the service under an event-row lock; simple
  CHECK constraints cannot enforce a prior state or a cross-table host membership.
- Index events by host and status; memberships by `(user_id, status, event_id)`.
  Memberships have `UNIQUE(event_id, user_id)`, status `active`, `withdrawn`, or
  `removed`, and a `participates` flag independent of host ownership. The host defaults
  to nonparticipating. Keep inactive membership tombstones so invitations cannot
  reactivate a removed/withdrawn user accidentally.
- Enforce at most 100 active members and at least three active opted-in participants
  when closing/drawing. Capacity, signup deadline, and participation checks run inside
  the event lock; a COUNT without this serialization is insufficient under concurrency.
  No roster or participation mutation after closing or the signup deadline.
- Invitation tokens are high-entropy random values stored only as cryptographic digests.
  Each invitation permits one acceptance; `accepted_by_member_id` and `accepted_at`
  must either both be null or both non-null. An accepted token is retained for
  auditing/replay rejection. All consumed tokens reject subsequent accept attempts,
  including the same user; recovery reads existing membership through the event list.
  `revoked_at` blocks acceptance, not existing membership.
  Expiry cannot exceed signup deadline on creation; acceptance always checks the
  current deadline too. Index `(event_id, expires_at)` and unique `token_hash`.
- Required invitation_type IN ('email_bound', 'shareable_link'), with no default.
  CHECK email_bound has a nonempty normalized recipient_email, idempotency_key,
  and request_hash; shareable_link has all three null. There is no separate delivery_method.
  Type and recipient_email are immutable: enforce via a migration-defined BEFORE UPDATE
  guard as well as immutable API schemas. Do not permit an email-to-link fallback update.
  Add a partial unique index `(event_id, idempotency_key)` for email_bound rows so
  repeated create/resend requests cannot enqueue another invitation.
  The same key with a different request hash is a conflict; compare under the event lock.
- Add `UNIQUE(id, event_id)` on invitations and a composite self-reference
  `(replaces_invitation_id, event_id)` for a failed email invitation's replacement.
  Resend revokes the original and inserts a fresh invitation/outbox pair atomically;
  first resolve an existing idempotency key so retries return the existing replacement.
  Normal worker retries use the original invitation and do not issue a new token.
- Add `UNIQUE(id, event_id)` on memberships and use a composite foreign key
  `(accepted_by_member_id, event_id)` so invitation acceptance references the same event.
  Leave the default MATCH SIMPLE behavior so an unaccepted nullable member is valid.
- Invitation acceptance and roster/state transitions lock the event before invitation
  or membership rows; acceptance additionally locks the authenticated user FOR NO KEY
  UPDATE before the event. Under that lock reload current email/email_verified_at.
  For email_bound require verified email equality; shareable_link has no email-specific
  gate. Existing JWT claims/cached user state cannot satisfy this invariant. All failures
  roll back without consumption or membership/notification writes. An already-active
  member can consume a valid unused invitation without another capacity slot; removed
  members cannot reactivate. Sharing mutations first lock the wishlist owner's user row
  `FOR NO KEY UPDATE`, then the event, then referenced saved-item/product rows.
  Check deadlines using a fresh server/database clock after obtaining locks, not a
  transaction-start timestamp that can predate a long lock wait. Revalidate state,
  token validity, membership, and capacity inside the lock before writing.
- Draws have `UNIQUE(event_id)`, preventing more than one draw per event. Assignments
  have primary key `(draw_id, giver_member_id)`, unique `(draw_id, recipient_member_id)`,
  and `CHECK(giver_member_id <> recipient_member_id)`.
- Add `UNIQUE(id, event_id)` on draws and composite foreign keys
  `(draw_id, event_id)`, `(giver_member_id, event_id)`, and
  `(recipient_member_id, event_id)` to enforce that all assignment participants belong
  to the draw's event. The ERD shows logical references; migrations must implement
  these composite references, not just independent UUID foreign keys.
- Uniqueness alone cannot guarantee full roster coverage. Under the event lock,
  snapshot all active opted-in member IDs, generate a derangement with a secure
  random source, and verify giver and recipient sets both equal the snapshot and row
  count equals participant count. Insert the draw/assignments and update event status
  atomically. On failure roll back all writes. Never expose partial draws.
- Participant eligibility is frozen at close. Assignments are immutable and never
  regenerated by retry; database uniqueness plus the event lock handles concurrent
  draw requests. Do not store shuffle seeds or put assignment data in audit logs.
- Shares have `UNIQUE(event_id, member_id, saved_item_id)` and at most 100 items per
  member/event, enforced under the event lock. Add `UNIQUE(id, event_id, user_id)`
  on memberships and a composite foreign key `(member_id, event_id, user_id)`;
  also reference saved items through `(saved_item_id, user_id)` to enforce ownership.
  Index `(event_id, member_id, created_at, id)` for recipient-wishlist pagination.
- Event wishlist cards are a dashboard projection of events and their existing
  `event_wishlist_shares`, not a special collection type. A shared saved item can
  belong to any personal collection or none. Sharing operations never insert/update
  `collections` or `collection_items`. Collection membership changes do not change
  event shares. Each event's share row and permission check is independent, including
  when the same saved item is shared in several events; unsharing one event does
  not remove another event's row. Existing saved-item deletion cascades still apply.
- A share row does not grant general access to a private product. Recipient-wishlist
  reads must verify drawn/nonterminal event state, active caller membership, caller's
  assignment, recipient's active membership, and the currently existing share.
  Serialize authorization and projection reads against membership/share revocation
  with an event-row shared lock in a transaction; mutations take an exclusive lock.
  Owners may read their own selections before draw. No host/admin override is allowed.

### Lock order for indirect sharing changes

The existing saved-item delete cascade and product-edit endpoints are part of this
protocol, not exceptions. Use this order where the operation needs these locks:

1. Wishlist-owner or email-host user row, `FOR NO KEY UPDATE` (never acquire it after
   an event lock). This is compatible with FK key-share checks performed when creating
   memberships/notifications. Do not upgrade it to `FOR UPDATE` casually.
2. All affected event rows in ascending UUID order, exclusive for mutations and shared
   for authorized recipient reads. Event-only actions can begin at this step.
3. Invitation/membership, saved-item/product rows in fixed table/UUID order; keep
   transactions short and never make network/inference calls while holding them.

Every share/unshare takes the owner lock first. Saved-item deletion or private-product
editing takes the same owner lock before discovering affected event shares, so a new
share cannot appear between discovery and acquiring sorted event locks. Then delete
or edit under those event locks; cascades occur inside the transaction. Recipient
reads acquire a shared event lock and load authorization plus projection inside that
transaction. Any response already read at a valid serialization point may complete
after revocation; subsequent reads must not expose the revoked share. Catalog withdrawal
also requires query-time eligibility and consistent catalog-row reads; it grants no
access to a private row. Retain constraints as a second layer, not a substitute for locks.

Under PostgreSQL READ COMMITTED, take locks and re-read predicates in the same
transaction; use separate test connections/barriers to verify the protocol. Handle
deadlock/serialization failures with bounded transaction retries only where business
idempotency is defined. Capacity and complete-draw coverage remain service invariants
under these locks, not cross-table CHECK constraints. Migrations must reject cross-event
assignments, duplicate recipients, and cross-owner shares independently of API code.

## Email outbox, notifications, and dashboard queries

- Reuse email_outbox for two message_type values: event_invitation and email_verification.
  This is the target shared schema. The implemented verification stage has no invitation_id
  column, requires verification_token_id, and allows only message_type=email_verification;
  add the invitation target and replace the CHECK in the later event forward migration.
  Invitation_id and verification_token_id are nullable FKs with separate unique indexes.
  CHECK exactly one target exists and matches message_type: event_invitation requires
  invitation_id only; email_verification requires verification_token_id only. Verification
  targets have ON DELETE CASCADE. An invitation outbox target must be email_bound,
  enforced on insertion under the invitation lock; a CHECK cannot query another table.
  Insert each job in the same transaction as its invitation or verification token.
  Status is `queued`, `sending`, `sent`,
  `failed`, or `suppressed`; attempts are nonnegative, with at most three automatic
  attempts including reclaimed stale sends. Index `(status, next_attempt_at)` and
  processing claim time for due-job lookup and recovery.
- `claim_token` and `lease_expires_at` identify the active delivery lease. Processing
  completion updates are conditional on that token and a live lease; stale workers
  cannot overwrite a reclaimed job. Expired leases receive a new token on recovery.
- Queued/sending jobs require an authenticated-encrypted payload containing the
  invitation or verification link and needed template data. Keep its key in server configuration,
  never in PostgreSQL or client bundles. Invitation records contain only token hashes;
  verification token records also contain only digests; the encrypted outbox copy is
  the explicit short-lived exception needed for asynchronous delivery, never plaintext.
  Clear the payload when sent, finally failed, or suppressed. Store generic failure
  codes only; do not retain provider error bodies, plaintext tokens, or rendered emails.
- Delivery workers use row claims with leases and check invitation acceptance,
  expiry, revocation, event status, and current signup deadline before provider submission.
  Commit the sending claim before the network call so network latency does not hold
  database locks. Reconcile results by claim identity/time; a stale worker cannot
  overwrite a newer claim. Use the job UUID as a stable provider/message identifier
  where supported. A crash after SMTP acceptance can duplicate a send; `sent_at`
  means provider acceptance only. A manual replacement gets a new job and token.
  Verification messages instead check the token/user's current email, verified state,
  revocation/consumption, and expiry; they need no event. Claim transaction commits
  before business validation, and no later user/event lock is acquired while retaining
  a prior outbox row lock. Business validation uses the documented user-first order;
  stale/invalid jobs are suppressed with payload cleanup. No locks cover network calls.
- Per-host/per-recipient limits require an event creation actor. The current single-host
  model derives that actor from `events.host_user_id`; index invitation creation time
  and normalized recipient email for rate-limit lookups. Enforce both limits transactionally
  using a host-user `FOR NO KEY UPDATE` lock followed by the event lock on create/resend; other event
  operations need no host-user lock and must not acquire it after an event lock.
- Also serialize the global daily provider-send admission budget with a transaction
  advisory lock scoped to provider/day, acquired before any user/event lock when needed.
  Calculate reservations from existing outbox rows; reserve retry headroom instead of
  adding a separate queue/rate-limit infrastructure. Quota checks and reservations must
  persist send_window_date/send_window_attempts per job so retries crossing a UTC day
  do not lose same-day send accounting. Admission reserves remaining retry attempts;
  actual worker submissions increment counters before network I/O, conservatively
  charging crashes. Pre-send quota deferrals consume no attempt. The verification-only
  stage can use the configured shared budget; reserve verification capacity when the
  event-invitation admission policy is introduced.
  Quota checks and reservations must
  account for jobs spanning reset boundaries and provider consumption outside this app.
  Provider throttling/quota defers a job via `next_attempt_at` without an immediate retry
  loop. A pre-send budget deferral consumes no send attempt; an actual provider call
  does. Recheck invitation validity when a deferred job becomes due. Global admission
  invitation admission failure creates neither an invitation nor a job; separate explicit
  general-link creation remains available, never a conversion of the rejected bound invite.
  Reserve a configurable share of the shared allowance for verification. Do not
  automatically offer a bearer token for a failed email_bound job: only a separate
  host-confirmed shareable_link creation has general-link semantics. Replacements
  retain the same immutable invitation_type/recipient_email and revoke the predecessor.
- Notifications have `UNIQUE(user_id, dedupe_key)` and type
  `INVITATION_ACCEPTED`, `DRAW_READY`, or `EVENT_CANCELLED`. Derive dedupe keys
  from type plus accepted membership ID, draw ID, or cancelled event ID respectively.
  Insert in the same transaction as the triggering action, treating a duplicate key
  as an already-generated notification. Same-user invitation retries create no new alert.
- Notification text is generic and contains no assignment identity, token, email,
  private item, or private note. Index `(user_id, created_at, id)` and unread rows
  `(user_id) WHERE read_at IS NULL`. Mark read with a server timestamp and clear
  it for mark-unread; updates are always scoped to the authenticated user.
- A notification does not grant access to its event. Resolve permissions when opened;
  cancelled/completed events or inactive memberships cannot expose an old assignment.
  Delete a user's notifications when that user is actually deleted. Event hard deletion
  is outside the MVP; notification event references remain valid through cancellation.
- The dashboard uses aggregate queries and paginated joins over existing users,
  memberships, products, saved items, and events. No analytics table, activity tracking,
  organization-entity table, or assignment query is necessary. Count memberships/events
  separately before joining user summaries to avoid inflated totals from fan-out joins.
  Resolve admin role from the current user row on every request. Audit reads to a
  restricted log sink using actor, route template, and time, not result content.
  Detailed analytics, grouping, and event-role drilldowns are deferrable; the minimum
  user list requires only the user table and no new reporting infrastructure.

## Deletion and authorization

- User deletion cascades sessions, preferences, saved items, collections, and collection memberships.
  Private products and their embeddings are removed; approved catalog contributions
  can remain with owner attribution cleared, subject to the documented retention policy.
  Implement private-product cleanup and catalog-owner clearing explicitly in the account
  deletion transaction; a simple unconditional product cascade would be incorrect.
  These are wishlist cleanup rules, not a public account-deletion endpoint. Event
  references use restrictive deletion: block hard deletion while host/member records
  remain. A later account-erasure implementation needs an explicit event-retention
  and anonymization policy; never silently destroy a live draw by cascading user deletion.
- Deleting a collection or saved item cascades its memberships only. Do not delete a
  product merely because a user removes a saved item. Delete orphan private products
  later through explicit cleanup if needed.
- Deleting a product cascades its embedding. Restrict product deletion while saved-item
  references exist; operator deletion needs an explicit data-retention decision.
- Foreign keys do not make a private product readable. The service must enforce
  owner-or-approved-catalog visibility on reads and saves. All user queries are scoped
  to the authenticated user; clients never choose an owner ID. The event wishlist
  projection is the explicit, limited exception described above.
- Removing or withdrawing an open-event member updates membership status and deletes
  their shares transactionally; do not physically delete that membership. Deleting a
  saved item cascades its shares. Members cannot leave or be removed once signup is
  frozen; cancellation is the MVP recovery path for a roster problem after closing.
- Cancellation and completion preserve event, draw, and assignment records while
  disabling assignment/shared-wishlist access. They do not clear catalog products or
  personal wishlists. There is no public hard-delete event endpoint in this milestone.

## Planned migration order

1. Existing `0af0758f86b3`: enable vector extension.
2. Existing 95f98a3bde87: users and rotating refresh sessions; do not rewrite its history.
3. Implemented forward migration fee2381c2362: nullable users.email_verified_at (existing rows null),
   email_verification_tokens, and the shared outbox initially supporting verification.
   Add the event-invitation target FK/check when event_invitations exists. Verification
   issuance/sending now precedes email-bound invitation rollout; it cannot wait until
   the old late email-only milestone.
4. Products, saved items, collections, and memberships when implementing wishlist features.
5. Preferences and embedding state, permission-cleared seed import, and recommendations.
6. Events → memberships → shareable_link invitations → explicit wishlist shares.
7. Draws and assignments, with same-event constraints and concurrency tests.
8. Email_bound invitations (immutable type/email, checks/indexes/update guard) and
   invitation outbox target → notifications after the link-and-draw flow works.

The full ERD describes the target schema, not a requirement to create all tables in
the first migration. Verification uses its own forward schema change; older migrations
are unchanged. Refresh_sessions needs no change for verification
alone; email_change revocation reason is added only if future account email editing ships.
Event invitation tables/targets are not implemented yet, so no invitation data backfill is needed.
If earlier proposed delivery_method rows are ever deployed before this revision lands,
migrate email to email_bound only with a valid recipient, link to shareable_link, revoke
unbound/ambiguous email invites, and preserve token hashes. Never generalize old email
invites to bypass verification. Check target immutability guards after any backfill.

Review every generated migration, including partial/expression indexes, pgvector
column imports, checks, and composite foreign keys. Test migrations against an empty
PostgreSQL database as well as upgrades from the preceding revision. The existing
extension migration intentionally preserves the database-wide extension on downgrade.

## Integration acceptance

Run tests against real PostgreSQL/pgvector with independent connections and forced
overlap, not SQLite or sequential mocks. Prove private vectors cannot become discovery
candidates, withdrawn/expired entries cannot rank, and stale embeddings cannot publish.
Race two users accepting one invite, the last event slot, join versus close, two draws,
and reads versus unshare/delete/edit/cancel. Assert no partial draws, exact giver/recipient
coverage, canonical saved-listing exclusion, and rejection of invalid composite FKs.
Run migrations from an empty database and from each prior revision. Also verify refresh
rotation/replay/logout commits and stale worker lease rejection. Passing documentation
checks does not establish any of these runtime properties.

Verification/invitation tests additionally race two confirmations, resend versus confirm,
user-email reset versus verification/acceptance, and two acceptance attempts with one
token. Exactly one verification can consume; at most one new member consumes an invite.
Mismatch/unverified/expired/revoked/full/closed failures must leave it unused. Prove the
new outbox exact-one-target CHECK/FKs, active-token unique index, normalized recipient
CHECK and immutable type/email guard. General links remain eligible without verification.
No runtime tests or migrations are implemented by these documentation changes.
