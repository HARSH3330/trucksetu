# Marketplace notifications — design and task plan

Status: **Phase A implemented, uncommitted (2026-12-08).** Owner approved: events 1–11, event 5 sent, bid amount shown to the customer, no event 12 yet, no external channels yet. Phase B/C not started.
Date: 2026-12-08

## 1. Goal

When a truck owner (provider / fleet owner) does something on a customer's load — places, changes or
withdraws a bid, assigns a driver — the customer is told. When the customer does something that affects
a truck owner — picks their bid, pays the connection fee, edits or cancels the load — the truck owner is
told. People should see it without refreshing the page, and later (optionally) by email / SMS / WhatsApp.

## 2. What already exists (inspected 2026-12-08)

| Piece | Where | State |
|---|---|---|
| `notifications` table (user, event_type, title, body, entity_type, entity_id, data, read_at) | `backend/app/models.py:733` | Exists, migrated (phase 8) |
| `notification_deliveries` table (channel, recipient, status, attempts, next_attempt_at) | `backend/app/models.py:748` | Exists, **never written** |
| `notification_preferences` (in_app/email/sms/whatsapp, quiet hours) | `backend/app/models.py:721` | Exists, saved from UI, **not used** by anything |
| `GET /notifications`, `POST /notifications/{id}/read`, prefs GET/PUT | `backend/app/api/communications.py` | Live |
| SMS (MSG91), WhatsApp (WATI), email (SMTP) adapters | `backend/app/services/communications.py` | Exist, not wired to notifications |
| Only writer of a notification today | chat message send, `communications.py:109` | Booking chat only |
| Bell icon in header | `src/main.tsx:62` | Opens Messages page, **no unread count** |
| Notifications tab | `src/components/LiveCommunications.tsx` | Lists items, mark-read; loaded once, no links to the load/bid |
| Hosting | API on Vercel (serverless), Neon Postgres, Redis optional | No long-running process |

Conclusion: **we do not need a new notification platform.** The storage, API and screen exist. What is
missing is (a) creating notifications at the right business moments, (b) showing an unread count that
updates on its own, (c) linking a notification to the load/bid, and later (d) actually sending external
messages from the delivery queue.

## 3. Chosen approach (fits the existing system)

### 3.1 Create the notification in the same database transaction as the action ("transactional outbox")

A single helper, `app/services/notifications.py`:

```python
def notify(db, *, user_id, event: EventType, entity_type, entity_id, context: dict, dedupe_key: str) -> None
```

- Called inside the route **before** its `await db.commit()`. If the bid save fails, no notification;
  if the notification insert fails, the bid is not half-saved. No "bid saved but nobody told" gap.
- `dedupe_key` is unique (e.g. `bid.received:{quote_id}:v{version}`), so retries, double-clicks and
  webhook replays never create duplicates (`INSERT … ON CONFLICT DO NOTHING`).
- Titles/bodies come from **one event catalogue** (plain-language templates, same tone as the recent
  "Rewrite the messages people see in plain language" commit). Text is built only from safe fields and
  passed through `public_text`. **Never** phone numbers, emails, OTPs, exact addresses for people not
  allowed to see them, KYC details or payment IDs.
- Recipient lookup lives in the helper's callers: customer = `TransportRequest.customer_id`; truck owner
  = `ProviderProfile.user_id` of the quote's provider. The actor is never notified about their own action.

### 3.2 Getting it to the screen: polling, not WebSockets

The API runs on Vercel serverless functions, which cannot hold WebSocket / long SSE connections, and
Redis is optional. So:

- New cheap endpoint `GET /api/v1/notifications/unread-count` → `{unread_count, latest_at}` (uses the
  existing `ix_notifications_user_unread` index).
- Frontend hook `useUnreadNotifications()` polls every **45–60 s only while the tab is visible**, and
  immediately on window focus and after the user's own actions. Unread number shown on the existing bell
  (with text for screen readers, not colour only).
- Cost: one indexed count query per signed-in, visible tab per minute — trivial for launch volumes.
- Upgrade path, only if needed later: browser **Web Push** (service worker + VAPID keys) so people get
  alerts with the site closed. That needs a new dependency and a separate privacy review, so it is Phase C.

### 3.3 External channels (email / SMS / WhatsApp) — Phase B, switched off by default

- `notify()` also writes `notification_deliveries` rows for events marked "external-eligible", only for
  channels the user has turned on, respecting quiet hours. Feature flag `ENABLE_EXTERNAL_NOTIFICATIONS=false`.
- A dispatcher endpoint `POST /api/v1/internal/notifications/dispatch`, protected by a `CRON_SECRET`
  header, run every few minutes by Vercel Cron (or a GitHub Actions schedule). It claims queued rows with
  `FOR UPDATE SKIP LOCKED`, sends through the existing adapters, retries with back-off, stops after N
  attempts, and records `provider_reference` / `last_error` (no secrets).
- India-specific prerequisites (owner action, outside code): SMS needs **DLT-registered templates** with
  MSG91; WhatsApp business-initiated messages need **approved WATI templates** (the current adapter uses
  `sendSessionMessage`, which only works inside a 24-hour customer-started session — must be changed to
  template sends). Email (SMTP) has no such gate, so it is the natural first external channel.

## 4. Event catalogue (proposed — confirm in section 8)

| # | Event | Trigger (code location) | Who is told | Example text |
|---|---|---|---|---|
| 1 | `bid.received` | new bid, `submit_bid` in `api/demands.py:204` | Customer | "New bid of ₹18,500 on your load Delhi → Jaipur" |
| 2 | `bid.revised` | existing bid changed, same route | Customer | "A truck owner changed their bid to ₹17,900" |
| 3 | `bid.withdrawn` | `withdraw_bid` `api/demands.py:261` | Customer | "A truck owner withdrew their bid" |
| 4 | `bid.selected` | `select_bid` `api/demands.py:280` | Chosen truck owner | "Your bid was picked. Waiting for the customer to pay the connection fee" |
| 5 | `bid.not_selected` | `settle_connection`, once the connection is confirmed (not at selection: a lapsed selection reopens the load) | Other truck owners with an active bid | "The customer picked another bid on Delhi → Jaipur" |
| 6 | `connection.confirmed` | `settle_connection` `services/demand_marketplace.py:265` (covers paid and free-credit) | Chosen truck owner | "Connection confirmed. Assign a driver" |
| 7 | `selection.expired` / `selection.lapsed` | lazy expiry in `expire_pending` / `expire_due` | Chosen truck owner / customer (separate wording) | "The customer didn't finish payment in time" |
| 8 | `demand.edited` | `edit_demand` `api/demands.py:174` (bids expire) | Truck owners with an active bid | "The customer changed this load. Check it and bid again" |
| 9 | `demand.cancelled` | `cancel_demand` `api/demands.py:521` | Truck owners with an active, selected or accepted (fee paid) bid | "The customer cancelled the load Delhi → Jaipur" |
| 10 | `assignment.confirmed` | `confirm_assignment` `api/demands.py:433` | Customer | "Driver assigned for your booking TX-…" (no phone in the text) |
| 11 | `refund.*` | `notify_refund_outcome`, called from the webhook (`reconcile_event`) and the refund executor (`execute_refund`); the dedupe key makes whichever runs first the only notice | Customer | "Your refund of ₹… has been processed" |
| 12 | `load.new_nearby` | `publish_demand` | Matching truck owners (fan-out) | "New load near you: Delhi → Jaipur, 10 t" — **optional, needs a decision** |
| — | `chat.message` | already exists | Other booking participant | unchanged |

Each notification carries `entity_type` + `entity_id` so the screen can link to the load, the bid list,
or the booking.

## 5. Task list — independent vs dependent

Legend: **[I]** can start now, in parallel. **[D: …]** waits for the listed tasks.

### Phase A — in-app notifications (launch scope)

| ID | Task | Depends on |
|---|---|---|
| D0 | Owner confirms decisions in section 8 | — **[I]** (blocks event wiring, not plumbing) |
| A1 | Event catalogue + `notify()` helper + template unit tests (no contact data, length bounds, plain text) | **[I]** |
| A2 | Alembic migration: add nullable `dedupe_key` (unique), `actor_id`; index `(user_id, created_at)` if needed. Additive only | **[I]** |
| A3 | API: `GET /notifications/unread-count`, `POST /notifications/read-all`, include `entity_type`/`entity_id`/`link` in list response; keep 404 for other users' items | **[I]** (contract only) |
| A4 | Frontend: `useUnreadNotifications` polling hook (visibility-aware, backoff on errors) + unread badge on the header bell and mobile nav | **[D: A3 contract]** — can be built against the contract in parallel with A3 |
| A5 | Frontend: notification list links to load / bid / booking; "Mark all read"; loading/empty/error/signed-out states; update `src/lib/api.ts` types | **[D: A3]** |
| A6 | Wire provider→customer events 1, 2, 3, 10 into `api/demands.py` | **[D: A1, A2, D0]** |
| A7 | Wire customer→provider events 4, 5, 8, 9 into `api/demands.py` | **[D: A1, A2, D0]** |
| A8 | Wire payment-side events 6, 7, 11 into `services/demand_marketplace.py` / `connection_fee_rules.py` (idempotent under webhook replay) | **[D: A1, A2, D0]** |
| A9 | Integration tests on Postgres: notification committed atomically with the action; rollback leaves none; duplicate request/webhook replay → one notification; customer cannot read provider's notifications and vice versa | **[D: A6, A7, A8]** |
| A10 | Full suites (`npm test`, `npm run build`, `ruff`, `pytest`, integration, `check-migrations.ps1`), browser check on mobile + desktop, `git diff --check` | **[D: all of A]** |
| A11 | Release: guarded migration on Neon (per release steps), API then website | **[D: A10 + owner go-ahead]** |

A6, A7 and A8 touch different functions but A6/A7 share `api/demands.py`, so do them one after another
(or in one change), not in parallel sessions.

### Phase B — email / SMS / WhatsApp (off by default)

| ID | Task | Depends on |
|---|---|---|
| B0 | Owner: SMTP sender domain (SPF/DKIM); MSG91 DLT templates; WATI approved templates | **[I]** — outside code, can start today |
| B1 | Delivery-row creation in `notify()` honouring preferences + quiet hours (Asia/Kolkata), behind `ENABLE_EXTERNAL_NOTIFICATIONS` | **[D: A1, A2]** |
| B2 | Dispatcher endpoint + `CRON_SECRET` + `SKIP LOCKED` claiming + retry/back-off + max attempts | **[D: B1]** |
| B3 | Change WATI adapter to template messages; MSG91 to a notification template (separate from the OTP template) | **[D: B0]** |
| B4 | Vercel Cron (or GitHub Actions schedule) config + `.env.example` + `DEPLOYMENT.md` | **[D: B2]** |
| B5 | Tests with mocked providers: retry, partial failure, provider down, quiet hours, opted-out user, no live sends in CI | **[D: B2, B3]** |
| B6 | Sandbox end-to-end with test numbers/emails, then owner turns the flag on per channel | **[D: B4, B5, owner go-ahead]** |

### Phase C — optional later

| ID | Task | Depends on |
|---|---|---|
| C1 | Browser Web Push (service worker, VAPID keys, subscription table, privacy review) | **[D: A4]** |
| C2 | "New load near you" fan-out with per-provider cap / digest | **[D: A7, decision 3]** |
| C3 | Retention job: delete read notifications older than N days | **[D: decision 5]** |

## 6. Security and privacy checklist

- Auth: all notification endpoints use `current_user`; every query filters by `user_id == user.id`.
- Ownership: recipients are derived on the server from the load/quote rows, never from request input.
- No contact numbers, emails, OTPs, exact addresses (unless the recipient may already see them), KYC data
  or payment identifiers in title/body/data. Unit test enforces this with `reject_contact`-style checks.
- Idempotency via `dedupe_key`; webhook replays covered by existing event-id handling plus the unique key.
- Rate limit `unread-count` lightly (it is polled) and the dispatcher endpoint strictly.
- Dispatcher logs never contain message bodies with personal data beyond what is needed, or provider keys.
- Fan-out (event 5, 9, 12) bounded per request to avoid one action creating thousands of rows.

## 7. Out of scope

Live GPS updates, notifications for admin console actions, marketing/promotional messages, and push
notifications in a native mobile app.

## 8. Decisions needed from the owner

1. **Event list** — accept events 1–11 as proposed? Drop or add any?
2. **Event 5 "your bid was not picked"** — tell the other bidders, or stay silent?
3. **Event 12 "new load near you"** — include now (needs matching rules + a cap), later (Phase C), or never?
4. **Bid amount in the customer's notification** — show "₹18,500" in the text, or just "New bid received"?
5. **Retention** — how long to keep notifications (suggest 180 days)?
6. **External channels** — which first: email only, or also SMS/WhatsApp (both cost money per message and
   need DLT/WATI template approval)?
7. **Polling interval** — 60 s is proposed; shorter means faster alerts but more API calls.
