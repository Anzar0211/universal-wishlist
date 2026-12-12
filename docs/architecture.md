# Wishlist + Secret Santa MVP architecture

Status: Day 1 design. This document describes intended behavior, not completed features.
Currently implemented: Next.js and Expo starters, FastAPI `/health` and `/ready`,
PostgreSQL with pgvector, and an Alembic migration enabling the extension.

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
grouping, and event-role drilldowns are deferrable. Email is limited to invitations; phone push,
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
2. The host creates one single-use invitation per intended joiner and either distributes
   the link manually or enters a destination email for server-side delivery. Store only
   a digest of the high-entropy token in the invitation record; queued email delivery
   temporarily retains an encrypted link payload as described below. Invitation possession is
   authorization to join; MVP invitations are not bound to an email or organization.
   Show this limitation to hosts. Tokens expire no later than signup deadline and can
   be revoked. Acceptance requires a logged-in user and an atomic token claim.
3. Invite links open a web join page, using a URL fragment for the token. Exchange it
   through a POST body; never place tokens in server URL logs, analytics, or referrers.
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

## Email delivery and in-app notifications

Email sending is a backend operation, never a client-held SMTP credential. Configure
one SMTP/provider adapter and a sender address through server environment variables.
Keep provider selection open until sender verification, quotas, and deployment support
are checked. Local development can use a mail-capture SMTP service or test adapter;
that validates rendering and queueing, not external delivery. Production delivery
requires a configured sender and an actual end-to-end delivery check.

An email invitation atomically creates its invitation and durable email-outbox row.
A lightweight delivery worker, separate from CPU embedding inference, claims due rows
under PostgreSQL locking, uses bounded retries/backoff and claim expiry, and checks
event/invitation validity before sending. No Redis/Celery dependency is required for
this milestone. An Idempotency-Key prevents duplicate invitation jobs on client retry.
Provider acceptance means `sent`, not confirmed inbox delivery. SMTP can accept a
message just before a worker crashes; retries can deliver duplicates, so use a stable
message/job identifier and never claim exactly-once email delivery.

The outbox temporarily stores an authenticated-encrypted invitation payload under a
server-only encryption key. Delete the payload after provider acceptance, final failure,
or suppression; never persist plaintext tokens or log email bodies. Expired/revoked or
closed-event invitations are suppressed before sending. Revocation racing with a send
can still deliver a message, but token validation prevents its use. A missing email
configuration returns an actionable error; manual link invitations remain available.
Hosts can see queued/sending/sent/failed/suppressed status, retry a final failure while
the invitation remains valid using a newly issued replacement invitation, or use a new
manual link. Sending/replacing invitations is host-only and rate-limited.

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
  account quota, bounded retries, and manual-link fallback. Model downloading is a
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
6. Verify Android access, invitation link routing, sender activation, and an external
   delivered email. Handle quota exhaustion without failing the link-invitation flow.

If allocation or sender activation blocks progress, continue local feature work and
report the unmet public-delivery requirement. Do not label a tunnel/demo or an untested
provider plan as a validated deployed MVP.

## Validation and remaining work

Developer commands: root `npm run lint`, `npm run typecheck`, `npm run format:check`;
API `python -m ruff check .`, `python -m ruff format --check .`, `python -m pip check`.

Future feature tests: Pytest authorization, token rotation, save deduplication, extraction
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

Implementation starts only after the documentation commit and the user's go-ahead.
Milestone order is authentication/models/migrations → private saving/collections →
permission-cleared catalog/recommendations → Secret Santa core → complete web/mobile
integration → invitation email, in-app notifications, deployment acceptance and end-to-end
testing. Begin thin client integration and deployment checks earlier as each API lands.
Within Secret Santa, implement events → memberships → link invitations → explicit
sharing → atomic private draw → email invitations → notifications. Run and report the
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
