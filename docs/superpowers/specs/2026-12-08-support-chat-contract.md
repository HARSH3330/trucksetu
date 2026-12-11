# Support chat — API contract v1 (shared by backend and frontend)

Companion to `2026-12-08-support-chat-plan.md`. Base path `/api/v1`. All endpoints need a signed-in
user (`current_user`; suspended accounts already get 401). Times are UTC ISO-8601 strings.

## Scope cuts for v1 (agreed by the primary agent)
- No "assign" endpoint (single admin today).
- No "convert to dispute" endpoint (dispute creation has booking-state rules; v2).
- No attachments. No signed-out access.

## Feature flag
Backend setting `SUPPORT_CHAT_ENABLED: bool = False`. When false every endpoint below except
`GET /support/config` returns **404** `{"detail":"Not found"}`. Frontend hides the launcher unless
`/support/config` says `enabled: true`.

## Enums
- `topic`: `booking` | `payment` | `verification` | `account` | `other`
- `status`: `open` (waiting on TransivoX) | `awaiting_user` (admin replied) | `resolved` | `closed`
- `sender_role`: `user` | `admin` | `system`

## Status rules
- New thread → `open`.
- User message: `open`/`awaiting_user` → `open`; `resolved` and `resolved_at` ≤ 7 days ago → `open`
  (reopen, audit `support.thread_reopened`); `resolved` older than 7 days or `closed` → **409**
  `"This conversation is closed. Please start a new one."`
- Admin message: `closed` → 409; otherwise → `awaiting_user` (clears `resolved_at`).
- Admin status change: to `resolved`, `closed` (reason 3–500 chars required) or `open`.
  `closed` is final for users.

## Support hours (domain function, Asia/Kolkata)
Online = Monday–Friday, 10:00–18:00 IST (matches the site footer; changed by the owner 9 Dec 2026). When a user creates a thread or posts while offline, add
one `system` message: `We're offline right now. We'll reply after 10am IST on the next working day.`
— skip it if the thread already has a system message in the last 12 hours.

## Shapes
```ts
type SupportTopic = 'booking'|'payment'|'verification'|'account'|'other'
type SupportStatus = 'open'|'awaiting_user'|'resolved'|'closed'
interface SupportThread {
  id: string; public_id: string;            // e.g. "SUP-7F3A9C"
  topic: SupportTopic; status: SupportStatus;
  booking_id: string|null; booking_public_id: string|null;
  last_message_at: string; created_at: string;
  unread: boolean;                          // from the caller's perspective (user or admin)
}
interface SupportMessage { id: string; sender_role: 'user'|'admin'|'system'; body: string; created_at: string }
interface AdminSupportThread extends SupportThread {
  user: { id: string; name: string; roles: string[]; masked_phone: string|null };
  last_message_preview: string;             // first 120 chars of latest message
}
```
Admin identity is never shown to users (UI labels admin messages "TransivoX Support").

## User endpoints
| Method & path | Body / query | Response |
|---|---|---|
| `GET /support/config` | — | `{enabled, hours:"Mon–Fri, 10am–6pm IST", reply_promise:"We usually reply within 2 hours.", online}` |
| `GET /support/threads` | — | `{items: SupportThread[]}` (max 50, latest activity first) |
| `POST /support/threads` | `{topic, booking_id?: uuid\|null, message: string}` | **201** `{thread, messages}` new; **200** same shape when an active (`open`/`awaiting_user`) thread already exists for same user+topic+booking — message is appended to it |
| `GET /support/threads/{id}/messages` | `?after=<iso>` optional | `{thread, items: SupportMessage[]}` (max 500, oldest first; only newer than `after` if given). Marks user read. |
| `POST /support/threads/{id}/messages` | `{body: string}` | **201** `{thread, message}` |
| `GET /support/unread-count` | — | `{unread_count: int}` (threads with admin/system message newer than user's last read) |

- `booking_id` must be a booking where the user is the customer or an allocated provider; otherwise **404** `"Booking not found"`.
- Another user's thread → **404** `"Conversation not found"`.
- Message text: control characters stripped, trimmed, 1–2000 chars (422 otherwise). Not passed
  through `reject_contact` (users may share their own phone with support).
- Rate limits (per user): create thread 5/3600s, post message 30/60s, unread-count 120/60s → 429.

## Admin endpoints (`require_roles('admin','superadmin')`, else 403)
| Method & path | Body / query | Response |
|---|---|---|
| `GET /admin/support/threads` | `status=active\|open\|awaiting_user\|resolved\|closed\|all` (default `active` = open+awaiting_user), `topic`, `q` (≤100; public_id, user name, email, phone), `unread_only`, `page` (≥1), `page_size` (1–50, default 25) | `{items: AdminSupportThread[], total, page, page_size}`; order: unread first, then `last_message_at` desc |
| `GET /admin/support/threads/{id}` | — | `{thread: AdminSupportThread, booking: {public_id, status}\|null, items: SupportMessage[]}`. Marks admin read. |
| `POST /admin/support/threads/{id}/messages` | `{body}` | **201** `{thread, message}` |
| `POST /admin/support/threads/{id}/status` | `{status:'resolved'\|'closed'\|'open', reason?: string}` | `{thread}`; same status → 409 |

Never return KYC files, OTPs, auth data, payment secrets or the user's full phone/email in these.

## Audit events (AuditLog, no message bodies)
`support.thread_created`, `support.thread_reopened`, `support.admin_replied`, `support.status_changed`
(before/after status, reason).

## Notifications (`notify` / `notify_many`, in the same transaction, with dedupe keys)
- New `EventType.SUPPORT_USER_MESSAGE = 'support.user_message'` → every active admin/superadmin,
  title `New support message`, body `Open the support inbox to reply.` + reference, link_view `admin-support`,
  dedupe `support.user_message:{message_id}:{user_id}`.
- `EventType.SUPPORT_REPLY = 'support.reply'` → thread owner, title `TransivoX Support replied`,
  link_view `support`, dedupe `support.reply:{message_id}:{user_id}`.
- `EventType.SUPPORT_RESOLVED = 'support.resolved'` → thread owner, link_view `support`.
Context only `reference` (= public_id). No message text in notifications.

## Admin email alert
Setting `SUPPORT_ALERT_EMAIL: str = ""`. After commit, best-effort (never fails the request, errors
logged without content) send via `SmtpEmailProvider` subject `TransivoX support: new message` and a
generic body (public_id + topic + "Open the Control Centre support inbox"), **only** when a thread is
created, reopened, or a user replies to a thread that was `awaiting_user`. Skipped silently when SMTP
or `SUPPORT_ALERT_EMAIL` is unset.

## Frontend link views
Notification `link_view: 'support'` opens the user's support panel; `'admin-support'` opens the
admin Support inbox.
