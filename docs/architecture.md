# Wishlist + Secret Santa MVP architecture

Status: MVP design with the backend authentication milestone implemented locally.
Implemented: Next.js/Expo starters, health/readiness, PostgreSQL/pgvector, user and
refresh-session models/migrations, auth/profile APIs, server-side authorization
dependencies, authentication integration tests, and a GitHub Actions workflow.
Wishlist, catalog, events, client auth screens, and deployment validation remain planned.
Verified-email auth is now implemented locally: generic 202 registration/resend,
single-use verification tokens, nullable verified state, and an encrypted verification
outbox/SMTP worker. Migration fee2381c2362 extends the existing auth schema without
verifying existing users. Invitation handling and frontend confirmation/resume remain
planned; SMTP/provider delivery and production browser behavior are not validated.
See [backend setup](../services/api/README.md) for runnable commands and current limits.

Related documents: [API contracts](api-contracts.md), [database ERD](database-erd.md).

## Scope

Users save shopping links, supply or extract product metadata, organize private
collections, search their saved items, and discover real catalog products through
recommendations. Buying opens the original store URL. No checkout, payments,
orders, browser extensions, or automatic price tracking are included.

The 14-day MVP also lets a host create a Secret Santa event, distribute invitation
links, collect participants, and draw private giver-to-recipient assignments. Members
explicitly choose saved items to share with their assigned giver. Support groups through
events; organization accounts and organization-wide roles are deferred.

Keep both clients simple. Invitations support host-distributed links and invitation
emails sent from the app. Include a polled in-app notification inbox on web/mobile
and, after core acceptance tests pass, a minimal read-only web admin user list with
roles and self-declared organization names. Detailed usage analytics, organization
grouping, and event-role drilldowns are deferrable. Email is limited to invitations and
account email-verification messages; phone push,
browser push, live sockets, exclusion rules, redraws, host transfers, organization
management, and admin editing tools are outside this milestone. Metadata extraction
is limited to a small set of permitted sources, with manual saving always available.

## System boundaries

```mermaid
flowchart LR
    Web[Next.js web] --> API[FastAPI REST API]
    Mobile[Expo mobile] --> API
    API --> DB[(PostgreSQL and pgvector)]
    API --> Extraction[Permitted metadata extraction]
    API --> Events[Event authorization and private draw service]
    Events --> DB
    Delivery[Email delivery worker] --> DB
    Delivery --> Mail[Configured SMTP or email provider]
    Worker[CPU embedding worker] --> DB
    Worker --> Model[Local Sentence Transformer]
    Web --> Store[Original shopping website]
    Mobile --> Store
```

| Location                    | Responsibility                                               |
| --------------------------- | ------------------------------------------------------------ |
| `apps/web`                  | Next.js UI; browser authentication and API client            |
| `apps/mobile`               | Expo UI; Android build, secure token storage, and API client |
| `services/api/app/routers`  | HTTP routes and authorization dependencies                   |
| `services/api/app/schemas`  | Validated request and response models                        |
| `services/api/app/services` | Wishlist, extraction, catalog, and recommendation logic      |
| `services/api/app/models`   | SQLAlchemy entities and constraints                          |
| `services/api/app/core`     | Configuration, authentication, and shared error handling     |
| `services/api/app/db`       | Engine, request-scoped sessions, and model metadata          |
| `services/api/migrations`   | Reviewed Alembic migrations                                  |

Both clients call the same API. FastAPI owns business rules and database access.
Use synchronous SQLAlchemy/Psycopg initially, with blocking routes implemented as
normal `def` handlers. Keep CPU embedding work outside request handlers.
Add event, invitation, sharing, and draw services under the same backend; no separate
Secret Santa service or frontend-only permission enforcement is needed.
This is one modular monolith and one backend codebase: API, embedding worker, and
email worker are process entry points sharing models and services. Do not introduce
microservices, Kubernetes, Kafka, extra vector databases, or paid AI APIs.

## Roles and event lifecycle

| Role        | Scope         | Allowed actions                                                                                 |
| ----------- | ------------- | ----------------------------------------------------------------------------------------------- |
| App admin   | Platform      | Read-only web dashboard for users, roles, organization labels and usage; no event-host override |
| Host        | One event     | Edit settings, invite/revoke, manage signup, close signup, draw, cancel, complete               |
| Participant | Joined events | Manage own participation and shared items; view own recipient after draw                        |

Users have a platform role (`user` or `admin`). Event role is derived from event
ownership and active membership, not a global `host` flag or a client-supplied claim.
The host is an active event member and may opt into the draw; hosting alone does not
make them a participant. A user can host one event and participate in another.
App-admin role does not bypass recipient or shared-wishlist authorization. Database
operators can technically access stored assignments; privacy here is enforced by the
application and restricted, audited operational access, not end-to-end encryption.

Lifecycle: `open -> closed -> drawn -> completed`; cancellation moves any nonterminal
state to `cancelled`. No reopening, redraw, host transfer, or reopening completed events.
Joining and roster changes require `open` plus a server time before `signup_deadline`.
The deadline stops signups automatically; closing is an explicit host action and can
happen early. The host must close before drawing. Budget, currency, and dates are
editable only while open and before the current signup deadline. Exchange time must
follow signup deadline. Limit events to 100 active members and require at least three
opted-in participants to close signup and draw.

## Invitations, sharing, and private assignments

1. Creating an event atomically creates its host membership. Set gift budget, currency,
   signup deadline, and exchange date; the host chooses whether to participate.
2. Use one canonical discriminator, `invitation_type`: `shareable_link` creates a
   general link with no recipient email; `email_bound` requires an immutable normalized
   `recipient_email` and email-outbox delivery. There is no separate delivery_method.
   General links require eligible authentication but do not require verified email.
   Email-bound acceptance additionally requires the current database user email to
   match the invitation recipient and `email_verified_at` to be non-null. A forwarded
   link cannot authorize a different account. Neither type grants organization-wide rights.
   Store only the invitation digest in its token record; the outbox has the existing
   short-lived encrypted-payload exception, never plaintext tokens. Preserve single-use,
   expiry, revocation, event capacity, and signup lifecycle rules for both types.
3. Invite links open a web join page, using a URL fragment for the token. A valid-token
   unauthenticated preview exposes only a limited event summary and invitation type,
   with no roster, assignments, complete recipient email, or account-existence signal.
   Email links may carry the invited email in the fragment solely for signup prefill;
   backend registration and acceptance validate it against the immutable invitation.
   Exchange tokens through POST bodies; never put tokens or emails in server URL logs,
   analytics, error messages, or referrers. Remove fragments after capturing context.
   Configure this page without third-party scripts and with `Referrer-Policy: no-referrer`.
   Native deep links are deferred; emailed links open the web join page, and mobile
   also supports manual token entry.
4. Each participating member explicitly selects individual saved items for this event.
   No collection or private wishlist is automatically shared. Before the draw only
   the owner can view those selections; afterward only the owner and their assigned
   giver can read the event-scoped product projection. Hosts cannot browse them.
5. Closing freezes the roster. Drawing locks the event row, checks status and eligible
   count, and creates the draw and all assignments in one transaction. Join/leave,
   removal, closing, cancelling, and draw operations acquire the same event lock.
6. Use a cryptographically secure shuffle and reject permutations with self-assignments.
   Retry up to 100 times, then fail without writing a draw. Each giver has exactly one
   recipient and each recipient one giver. Odd counts work; mutual assignments are
   allowed. There are no partner exclusions in this release.
7. A committed draw is immutable. Repeating the draw request returns its existing
   summary without rerandomizing. Participants see their recipient, never their giver
   or the complete assignment map. The host sees counts and draw status only, plus
   their own recipient if they opted in. Never log assignment maps or shuffle seeds.
8. Shared selections can be edited or revoked after drawing until completion/cancellation;
   this does not change assignments. Apply revocation on each read and use no-store
   responses; previously seen details cannot be recalled from a giver's memory or purchases.
   Cancellation/completion disables further assignment and shared-wishlist reads.

Shared items expose title, optional product description, image URL, store URL, brand, category, price, and currency;
never expose owner notes, email, unrelated collection names, or unshared items. Sharing
does not promote a private product to the global catalog or grant direct product-API
access. The event service is the only additional path to a private product projection.
Removing a saved item removes its event shares. Removing/withdrawing an open-event
member removes shares; invitations cannot silently reactivate a removed member.

## Verified email ownership and invitation resume

Registration creates an unverified user; migration leaves all existing users unverified
unless verified ownership was independently established (no such evidence currently
exists). Successful password login remains available for unverified users, including
personal wishlists and eligible general-link joining. Email-bound joining and sending
email-bound invitations require verification. Neither a matching JWT email claim nor
a client-supplied verification flag is sufficient: re-read the current user row.

Use a dedicated `email_verification_tokens` table: a cryptographically random token
with at least 256 bits of entropy, SHA-256 digest, user ID, normalized email snapshot,
creation/expiry, consumption, and revocation timestamps. Initial lifetime is 60 minutes.
Confirmation is an explicit POST, never a GET side effect from an email scanner. A
valid token proves only its bound user's current email; it does not create a session,
accept an invitation, change roles, or verify a different logged-in account. Consumption
and setting `email_verified_at` commit atomically under user-then-token locks. A reused,
revoked, wrong-email, or expired token cannot verify anything.

Resend atomically revokes old live verification tokens and creates a replacement plus
outbox row when delivery is configured and quota/cooldown permit. Preserve existing
valid tokens when resend cannot enqueue. Public registration/resend responses are
generic and do not reveal existing accounts, verified state, or account-specific
throttling. Provider unavailability is a global capability, not an account lookup signal.
Existing accounts' passwords/profile/verification state are never overwritten by signup.
Details and concrete limits are in the API contract. Verification delivery shares the
existing worker/provider quota, with reserved capacity so event invitations cannot
starve account verification. No new mail infrastructure or paid service is introduced.

User email editing remains outside the MVP profile API. A future email-change feature
must lock the user, reset verified state, revoke all outstanding verification tokens
and suppress their mail jobs, revoke refresh families, and require ownership proof of
the new email. Pending email-bound invitations do not follow account email changes;
their recipient stays immutable. Compare verification email snapshots to the locked
current email, even if an old link has not expired. Changing an email away and back
must not revive revoked tokens. Refresh-session transport/rotation and CSRF remain as
documented; verification is not a new login or refresh mechanism.

Next.js/Expo resume flow:

1. Capture invitation token, type, expiry, optional untrusted email prefill, and the
   fixed local join destination. Web uses same-tab sessionStorage with a bounded TTL;
   Expo uses secure local storage. Do not store JWTs there or accept arbitrary return URLs.
2. Preview before login. For email-bound signup, prefill/lock the email from the delivered
   fragment, or ask the recipient to enter it if absent. Send `invitation_token` with
   registration; the backend enforces normalized recipient equality even if the field
   or fragment was edited. Never reveal the full recipient through public preview.
3. Existing users log in; wrong accounts see a masked hint and an account-switch action.
   Preserve only pending invitation context while clearing the previous auth session.
4. A matching unverified account requests verification and confirms the mailbox link.
   Verification links carry only the verification token; do not nest invitation tokens.
   The original join tab retains its context and refetches `/users/me` on focus. A
   verification tab must not guess which account/session to sign in. Expo likewise
   refetches profile on return; web confirmation works without a native deep link.
5. After matching verified authentication, show an explicit Accept button. Preview,
   signup, login, verification, and switching accounts never consume the invitation.
6. Acceptance locks the user first, then event, invitation, and membership; validate
   email/verification under those locks before any write. Membership and token
   consumption commit together. A consumed token returns ALREADY_USED on retry;
   recover a lost success response by fetching the user's event list, not rejoining.
7. Display explicit login/signup, verification-required, account-mismatch, expired,
   already-used, revoked, and accepted states. Clear pending context on success,
   explicit discard, or terminal invalidity; preserve it across authentication and
   temporary verification/delivery failures. The accepted event becomes its separate
   dashboard card, with no modification of personal collections.

## Email delivery and in-app notifications

Email sending is a backend operation, never a client-held SMTP credential. Configure
one SMTP/provider adapter and a sender address through server environment variables.
Keep provider selection open until sender verification, quotas, and deployment support
are checked. Local development can use a mail-capture SMTP service or test adapter;
that validates rendering and queueing, not external delivery. Production delivery
requires a configured sender and an actual end-to-end delivery check.

An email-bound invitation atomically creates its invitation and durable email-outbox row.
Verification issuance similarly creates its token and mail job atomically. One shared
outbox uses `message_type` (`event_invitation` or `email_verification`) and exactly one
corresponding foreign key; it is not invitation-only and has no redundant queue table.
A lightweight delivery worker, separate from CPU embedding inference, claims due rows
under PostgreSQL locking, uses bounded retries/backoff and claim expiry, and checks
event/invitation validity before sending. No Redis/Celery dependency is required for
this milestone. An Idempotency-Key prevents duplicate invitation jobs on client retry.
Provider acceptance means `sent`, not confirmed inbox delivery. SMTP can accept a
message just before a worker crashes; retries can deliver duplicates, so use a stable
message/job identifier and never claim exactly-once email delivery.

The outbox temporarily stores an authenticated-encrypted invitation or verification payload under a
server-only encryption key. Delete the payload after provider acceptance, final failure,
or suppression; never persist plaintext tokens or log email bodies. Expired/revoked or
closed-event invitations are suppressed before sending. Revocation racing with a send
can still deliver a message, but token validation prevents its use. A missing email
configuration blocks email-bound invitation creation with an actionable error. A host
may separately choose to create a general link after an explicit privacy explanation;
the system never downgrades, converts, or exposes an email-bound token as an unbound link.
General-link creation remains independently available. Verification jobs revalidate
user/email snapshot/token validity before sending, without requiring an event.
Hosts can see queued/sending/sent/failed/suppressed status, retry a final failure while
the invitation remains valid using a newly issued replacement invitation, or use a new
explicitly created general link. Replacement email invitations keep their original type
and recipient; no token reuse/downgrade is permitted. Sending/replacing invitations is
host-only and rate-limited; verification resend has separate public privacy limits.

In-app notifications are database rows, not email or push messages. Create them in
the same transaction as the business event: invitation accepted (host), draw ready
(each opted-in participant), and event cancelled (active members). Unique deduplication
keys prevent duplicates on request retries. Persist only generic text plus event ID
and type; never embed a recipient, assignment map, invitation token, or private wishlist.
Clients fetch on opening the app/inbox and poll every 60 seconds while foregrounded
and authenticated; pause polling in the background. Support unread count, marking one
read/unread, and marking all existing notifications read. Opening a notification rechecks
current event permissions; withdrawn/removed members and terminal events do not regain
access through an old notification. No device push tokens are collected.

## Organization labels and read-only administration

Profiles accept an optional trimmed `organization_name` (1–150 characters when set,
null when absent). This is a self-declared label, not a verified organization account,
membership proof, invitation restriction, or permission boundary. Users can change their
own label. Display it in the profile and admin dashboard, not in ordinary event rosters.

The admin dashboard is web-only, backed by admin-protected read APIs. Its minimum
scope is a paginated registered-user list with email, display name, organization label,
registration date, and platform role. Add totals, hosted/participating-event counts,
event-role drilldowns, and organization grouping only if core delivery remains on track.
Deferring these reports must not delay authentication, catalog privacy, the private draw,
deployment, or testing. Any organization counts must be labeled as self-reported.

Check current platform role server-side on every admin request, not just a JWT claim
or a hidden navigation link. Audit admin reads without recording returned user lists,
search email values, secrets, or assignment data; prevent shared/browser caching with
no-store responses. No admin role-changing, user-deleting, event-editing, invitation
sending on behalf of hosts, assignment viewing, or wishlist browsing endpoints are
part of this dashboard. Initial admin provisioning remains restricted operational tooling.

## Dashboard organization and event selections

Show Secret Santa events as separate event-specific wishlist cards or sections on
the user's dashboard, visually distinct from personal collection cards. Each event
opens its own membership-aware sharing view; a nonparticipating host can manage the
event without being offered participant sharing actions.

Participants can select existing saved items from any personal collection or from
uncollected saved items. Store these selections only in `event_wishlist_shares`;
do not create, rename, or modify personal collections or their memberships. Moving
an item between personal collections does not change its event sharing. Each event
has independent permissions: sharing/unsharing the same saved item in one event
does not affect its selections or permissions in another. Deleting the saved item
still removes its event shares under the existing deletion/locking rules.

Use the existing event list, saved-item list, and event wishlist APIs. No new endpoint,
collection type, or table is needed for these dashboard cards.

## Saving products

1. The client requests a metadata preview for a URL.
2. The server fetches only permitted public metadata for supported sources.
3. The client displays extracted fields for correction, or a manual form if extraction fails.
4. A save request supplies either an accessible existing product ID or a product draft.
5. A transaction creates/reuses the product, creates the user's saved item, and adds
   requested collection memberships after ownership checks.
6. New or edited product metadata marks an embedding as pending. Saving succeeds
   even if embedding generation is unavailable.

Never bypass store authentication, CAPTCHAs, or access restrictions. Restrict server
fetching to configured permitted retailer domains; validate DNS addresses and each
redirect, block private/loopback/link-local networks, and enforce time and response-size
limits. Unknown stores still support manual entry with an original shopping URL.
Normalize links conservatively so product variant identifiers are preserved.

## Catalog privacy and provenance

New user submissions are private by default. Product rows record their owner,
source kind, source reference, and license/permission information where applicable.
Private rows are readable through ordinary product APIs only by their owner and are
excluded from other users' discovery and recommendation results. Explicit event sharing
provides the limited recipient-wishlist projection described above.

Catalog eligibility is a separate, explicit decision: use a permitted licensed import
or a user contribution with explicit publication consent and a documented source
permission review. A public product URL alone is not permission to redistribute its
images or descriptions. MVP promotion is an operator-controlled import/review process;
there is no public catalog-publishing endpoint. Private notes never enter the catalog.

Treat each store listing as a separate product. Cross-store equivalents can be
recommended without assuming identical variants or merging their prices.

## Permission-cleared seed catalog

Start obtaining source permissions alongside authentication work. Target 100 real,
permission-cleared listings across at least five gift categories and several budget
bands before the public recommendation release. Prefer small-merchant CSVs/feeds
with written redistribution permission; evaluate licensed datasets only when their
actual license covers the fields and intended use. No source or permission grant is
approved yet, and a dataset's availability alone is not permission to redistribute it.

Maintain a versioned seed manifest with batch ID, source/version, source record IDs,
permission/license evidence reference, allowed fields, required attribution, review
date, and optional permission expiry. Keep private correspondence and credentials
outside the public repository; the manifest can reference restricted evidence.
Use only allowed text/images. Where appropriate author original summaries and use
neutral placeholders instead of copying retailer descriptions or unlicensed images.
Verify every original-store URL and preserve variants. Record price observation time
when a permitted price is supplied; otherwise use an unknown price, never invent one.

A backend CLI import is sufficient: validate the manifest and product drafts, deduplicate
by canonical listing, attach batch/provenance and public attribution, mark approved
catalog entries active, enqueue embeddings, and emit imported/rejected/ready counts.
Reimporting the same batch/listing must not duplicate products. Withdrawn or expired
permissions exclude entries immediately without deleting users' private saves.
Do not replace real seed products with synthetic commerce API fixtures. Release gates:
permission evidence accepted, target seed coverage present, store URLs checked, and
current catalog embeddings ready. Real user contributions supplement this baseline;
they are not the only plan for cold start. Unsatisfied rights/coverage is a reported blocker.

## Recommendations

- Model: `sentence-transformers/all-MiniLM-L6-v2`, normalized 384-dimensional vectors.
- Embed title, description, brand, and category; store model revision and input hash.
- Embedding eligibility is independent of visibility: process both private and catalog
  products. Only the owner's saved private embeddings contribute to their profile;
  generating a vector never publishes a listing. Raw vectors and job details have no
  public endpoint. Event sharing grants no embedding or global discovery permission.
- Run a single bounded CPU worker process from the backend codebase. It claims
  pending rows with PostgreSQL row locking, records a claim timestamp, and retries
  failed or abandoned work with bounded attempts. No external queue is required initially.
- Claims carry an expiring lease and unique claim token. Commit claims before inference;
  completion must match the active claim, current input hash, and model revision.
  Edits mark the embedding pending atomically; stale workers cannot restore old vectors.
- Reload the model once per worker process and retain its download cache. Downloading
  open-source model weights is required initially; inference uses no paid AI API.
- Query only active catalog products with approval, currently valid permission evidence,
  and ready embeddings matching current metadata/model revision. Apply eligibility in
  the database query before scoring, totals, and pagination. Exclude saved listings by
  canonical URL as well as product ID and apply requested hard filters before ranking.
- Recommendations remain personal in this milestone. Do not generate recipient
  recommendations from another member's unshared products or preferences. Event gift
  shopping uses the explicitly shared recipient wishlist and event budget.
- Build a user profile from available saved-item embeddings. Candidate ranking starts
  with `0.70 * semantic + 0.20 * category + 0.10 * budget`; normalize components to
  `[0, 1]`. Treat these as initial tuning values, not measured relevance guarantees.
- Skip withdrawn/permission-expired catalog vectors when constructing profiles too;
  preserving a saved reference does not preserve permission to reuse its catalog content.
- Semantic score uses clamped cosine similarity. Category score is the proportion of
  the user's categorized saved items matching the candidate category. Budget score is
  `1` within the user's comparable-currency budget and `0` outside it. Omit unavailable
  components and renormalize the remaining weights.
- Hard price filters exclude unknown prices and require an explicit currency. Never
  compare different currencies without an explicit future conversion policy.
- With no usable user embeddings, return filtered catalog items ordered by newest
  creation time with an ID tie-breaker, labeled `catalog_fallback`. An empty catalog
  returns an empty result, never fabricated products.
- Begin with exact cosine search. Add and benchmark a pgvector index when catalog
  size and measured latency justify it. Version the model and rebuild embeddings on change.

## Authentication and access

Hash passwords with Argon2id. Use short-lived JWT access tokens and rotating refresh
sessions with server-side hashed refresh tokens, expiry, revocation, and reuse detection.
Store refresh tokens in HttpOnly cookies for web and secure device storage for mobile.
Enforce ownership on every saved item and collection operation, including nested IDs.

Use one HTTPS public origin: `/` serves Next.js and `/api/v1/` proxies to FastAPI.
The production refresh cookie is host-only `__Secure-wishlist_refresh`, Path
`/api/v1/auth`, Secure, HttpOnly, SameSite=Lax. Web access tokens remain in memory;
mobile uses secure refresh-token storage and body-token transport without cookies.
Browser authentication mutations require exact Origin validation, JSON, and
`X-CSRF-Protection: 1`; reject null/missing/disallowed browser origins and simple form
content types. SameSite alone is insufficient. Do not trust arbitrary proxy-forwarded
host/origin headers. Local development uses an explicitly separate non-Secure cookie
name and exact localhost CORS origins, never wildcard credentialed CORS.

Refresh rotation is atomic, consumes the predecessor, and records its successor.
Retain hashes until family expiry to detect replay; reuse revokes the device family.
Serialize refresh requests in each client, including browser-tab coordination, and
define timeout/retry recovery without blindly replaying a consumed refresh token.
Logout revokes the whole current device family, clears the cookie at its exact scope,
and clears client access state. Other devices remain logged in; already-issued access
JWTs can remain valid for up to 15 minutes. Password change revokes all refresh families.
Immediate access-token revocation is outside this initial contract. Use login/extraction
rate limits, generic login errors, and logs excluding credentials and private content.

Ownership, active membership, assignment visibility, and catalog eligibility are
server-side query/service rules on every request. There is no role, organization-name,
notification, or guessed-ID bypass. Product edits and saved-item deletion must use
the same sharing-revocation protocol as event routes; see the ERD lock order.

## Environments and delivery

- Local: applications run on the host; PostgreSQL runs in Compose with a named volume.
- Root `.env`: backend/database secrets; committed `.env.example`: placeholders only.
- Future server email settings: `EMAIL_DELIVERY_ENABLED`, `SMTP_HOST`, `SMTP_PORT`,
  `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY` (`starttls`, `tls`, or local-only
  `none`), `EMAIL_FROM`, `EMAIL_PAYLOAD_ENCRYPTION_KEY`, and `WEB_BASE_URL`. Validate
  required settings when email is enabled; SMTP credentials/encryption keys never
  appear in public client variables. These names are contracts, not implemented settings.
- Client `.env.local`: public API addresses only; commit client `.env.example` templates.
- Preferred zero-cost candidate: one Oracle Always Free ARM VM for Next.js, FastAPI,
  PostgreSQL/pgvector, reverse proxy, and both backend worker entry points. Attach
  persistent storage for database and model cache; workers restart under process/container
  supervision. Keep database ports private and run migrations as a release step.
- Use a free DNS hostname if no domain is already owned; issue and renew public HTTPS
  certificates and serve web/API from that single origin. Android calls the same API URL.
- Candidate email provider: Brevo free transactional sending with provider activation
  and a verified sender. Budget global sends, not just sends per host; use the current
  account quota, bounded retries, and separately chosen general-link creation when
  invitation email is unavailable (never conversion of a bound invite). Model downloading is a
  one-time open-source artifact fetch; inference remains CPU-only with no paid AI API.
- Candidate research checked on 2026-12-12: Oracle documents 2 OCPUs/12 GB ARM and
  200 GB combined boot/block storage, but capacity and idle reclamation are constraints.
  Brevo documents 300 sends/day and transactional activation. These are provider terms,
  not allocated resources or verified delivery. Recheck before provisioning:
  [Oracle](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm),
  [Brevo quota](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan),
  [Brevo activation](https://help.brevo.com/hc/en-us/articles/115000188150-Troubleshooting-Issues-with-Brevo-SMTP),
  [free DNS candidate](https://www.duckdns.org/).
- Provision only resources confirmed eligible beyond trial credits; verify storage,
  backup, networking, and sender costs. Do not silently substitute a paid service if
  free allocation is unavailable. Report that as a deployment blocker.
- Do not create tables with `metadata.create_all()` at startup. Migrations own schema changes.

### Early deployment acceptance gate

Start validation on Day 2 alongside authentication development, not Day 13. No cloud
resource, sender, or production domain is provisioned/validated by this design update.
The candidate is not a guaranteed zero-cost production service. Required evidence:

1. Allocate eligible compute/storage and confirm account billing/quota boundaries.
2. Build ARM dependencies, load the pinned model, and measure CPU, peak RAM, and job latency.
3. Restart/redeploy without losing PostgreSQL rows or model cache; restore a backup
   into an isolated database. Keep an encrypted backup copy outside the primary VM
   within confirmed free storage quotas; persistence alone is not a backup.
4. Kill/restart each worker and recover leases without duplicate business effects.
5. Verify HTTPS renewal and real browser login/refresh/logout/CSRF behavior through
   the public proxy, including Chromium, Firefox, and WebKit cookie handling.
6. Verify Android access, invitation resume, sender activation, and external invitation
   and verification delivery. Handle quota exhaustion without downgrading email-bound
   access; general-link creation remains a separate explicit host choice.

If allocation or sender activation blocks progress, continue local feature work and
report the unmet public-delivery requirement. Do not label a tunnel/demo or an untested
provider plan as a validated deployed MVP.

## Validation and remaining work

Developer commands: root `npm run lint`, `npm run typecheck`, `npm run format:check`;
API `python -m ruff check .`, `python -m ruff format --check .`, `python -m pip check`.

Implemented auth tests cover authorization, token rotation/replay, concurrent refresh,
cookie/CSRF handling, and profile validation against PostgreSQL. Remaining feature
tests include save deduplication, extraction
fallback/SSRF controls, and catalog-only ranking; Playwright register/login/save/organize
flows; Android device smoke tests. Add GitHub Actions for the relevant checks as tests
are introduced. CI, production deployment, backups, recommendation quality, and an
installable Android build have not been validated by Day 1 local setup.

Add event authorization and draw tests: invitation expiry/revocation/concurrent use,
roster races, membership isolation, odd participant counts, no self-assignment,
one-to-one coverage, repeated/concurrent draws, cancellation, and sharing revocation.
Playwright must cover create event, accept invitation, share an item, draw, and read
only the current participant's recipient. Test corresponding Android screens on device.
Also test email retry/idempotency, encrypted-payload cleanup, expired/revoked suppression,
missing-provider fallback, notification ownership/deduplication/read state, and server-side
admin role checks. Test that the dashboard never exposes assignment or private wishlist data.

Use real PostgreSQL/pgvector for integration tests with independent connections and
barriers that force overlapping operations; SQLite and sequential mocks cannot prove
locking. Cover private embedding generation versus public candidate eligibility,
withdrawn/expired catalog entries, current model/input versions, and canonical saved-listing
exclusion. Race the last event slot, single-token acceptance, join versus close, duplicate
draws, and sharing reads versus unshare/saved-item deletion/product edits/cancellation.
Assert that constraints reject cross-owner/cross-event links and each draw covers the
frozen eligible roster exactly once. Read results must be authorized at their transaction
serialization point; revocation cannot retract responses already legitimately read.

After each implementation milestone, run relevant lint/type/unit/integration checks,
fix failures, and report implemented behavior, remaining work, and blockers. Add CI
early with PostgreSQL/pgvector; extend Playwright/device coverage as screens land.
Deployment checks require live evidence and are tracked separately from local tests.

## Revised 14-day delivery target

The user authorized the authentication milestone after the documentation work.
Further milestone scope follows the agreed order; deployment is not yet validated.
This revision delivers documentation only, not permission to change application code.
Milestone order is authentication/models/migrations plus verification tokens/shared
mail-outbox support → private saving/collections →
permission-cleared catalog/recommendations → Secret Santa core → complete web/mobile
integration → invitation email, in-app notifications, deployment acceptance and end-to-end
testing. Begin thin client integration and deployment checks earlier as each API lands.
Within Secret Santa, implement events → memberships → link invitations → explicit
sharing → atomic private draw → email-bound invitations → notifications. Verification
email delivery must be available before email-bound invitation acceptance is enabled.
Run and report the
relevant checks after each milestone before expanding scope.

| Day  | Deliverable                                                                                |
| ---- | ------------------------------------------------------------------------------------------ |
| 1    | Local setup and architecture/contracts/ERD, including Secret Santa scope                   |
| 2–3  | Authentication/models/migrations; start deployment/auth validation and catalog permissions |
| 4–5  | Products, private wishlists, collections, manual saving and limited extraction             |
| 6–7  | Permission-cleared seed import, private/catalog embeddings and real recommendations        |
| 8–10 | Events → memberships → link invitations → explicit sharing → atomic private draw           |
| 11   | Complete web/Android core flows; continue integration testing                              |
| 12   | Email invitations → in-app notifications; optional minimal admin user list                 |
| 13   | Final deployment acceptance, end-to-end tests and Android APK                              |
| 14   | Device testing, fixes, delivery buffer                                                     |

This is a scoped target, not an assurance of production readiness. A public web app,
working persistent API, real-catalog recommendations, and a tested installable APK
plus invitation email delivery and in-app notifications
are delivery criteria. Email sender configuration and delivery must be verified before
claiming the email feature works. Admin analytics can be deferred to protect these
criteria. Seed permissions/coverage, cloud allocation, sender activation, and production
authentication are explicit early blockers until validated. The existing minimatch dependency
advisories remain unresolved; Expo Doctor passing does not clear those advisories.

## Verification revision: implementation and acceptance

Implemented in the auth extension: forward verified-state migration, token/outbox
models, verification-only SMTP worker, generic registration, confirmation/resend handlers,
and PostgreSQL concurrency/regression tests. Provider setup and real external delivery
remain unvalidated. Required future work is the invitation discriminator/binding
constraints, user-first acceptance transaction, event mail templates, and web/mobile
pending-invitation and confirmation screens. Registration currently rejects supplied
invitation context without creating an account until invitation validation is implemented.
Current JWT/refresh/CSRF mechanisms, recommendation engine, draw algorithm, and
personal wishlist tables remain intact. The shared outbox must support verification
earlier than the later event-invitation milestone; revise dependency scheduling accordingly.

Tests to implement with real PostgreSQL connections/barriers where races matter:

- Matching verified existing account joins; mismatched account is rejected without writes.
- Matching unverified account is blocked, verifies, refetches state, and explicitly accepts.
- New invitee registers with the locked invited address, verifies, logs in, and joins;
  forged prefill/registration fields and a separately created wrong account cannot join.
- General links still work for eligible authenticated users; missing email sender never
  downgrades email-bound invitations. Type/recipient updates are rejected by database guards.
- Preview/register/login/verify never consume an invitation or expose account existence,
  full recipient email in public preview, roster, assignments, or private wishlists.
- Expired/revoked/used invitations, full/closed events, and removed memberships fail
  without writes. Two accept attempts yield at most one new membership/consumption;
  the loser sees already-used or the appropriate changed-state error, never another join.
- One verification token confirms once; concurrent confirmation/reuse, expiry, revocation,
  resend-versus-confirm, and email-snapshot changes cannot verify an unintended account.
- Registration/resend public response shape/status is uniform for existing/unknown/
  verified addresses; limits, quota deferrals, encrypted-payload cleanup, and stale jobs work.
- Next.js/Expo retain context across login/signup/verification/account switching and show
  expired/used/revoked states. Cross-tab verification refreshes server state; no automatic
  join or unexpected sign-in occurs. Auth cookies/CSRF/refresh tests remain passing.

Defaults requiring product acknowledgment before implementation: general-link joining
remains available to unverified users; email-bound sending requires a verified host;
verification lifetime is 60 minutes; consumed invitation retries now fail rather than
returning same-user idempotent success. Email fragments may carry the full address for
signup prefill, never public-preview responses; if this PII-in-link tradeoff is unwanted,
use recipient-entered prefill instead while keeping all backend binding checks. Sender
activation/free quota and production resume/deep-link testing remain operational blockers.
