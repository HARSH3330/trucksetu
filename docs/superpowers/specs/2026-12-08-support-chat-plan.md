# Support chat ("Chat with TransivoX") — plan of action

Status: **decisions answered by owner 8 Dec 2026; not built yet.** Date: 8 Dec 2026.

## 1. What it is

A floating "Help / Chat with us" button on every signed-in screen. Tapping it opens a chat
panel where a customer, provider, fleet owner or driver can write to the TransivoX team.
The team (today: the owner's superadmin account) sees every open chat in the Marketplace
Control Centre, replies, and closes the chat when the problem is solved.

It is a support **ticket with a chat window**, not live phone-style chat: replies may take
minutes or hours, and the user is told that honestly.

## 2. What already exists (reuse, don't rebuild)

| Piece | Where | How we use it |
|---|---|---|
| Booking chat (`Conversation`, `Message`) | `backend/app/models.py:769`, `backend/app/api/communications.py` | Pattern to copy. It is tied 1:1 to a booking (`booking_id` NOT NULL, unique), so support chat gets its **own tables** instead of bending this one. |
| In-app notifications + delivery queue | `backend/app/services/notifications.py` (`notify`, `notify_many`) | "Support replied" / "New support message" alerts, incl. email/SMS via existing preferences. |
| Header bell polling `/notifications/unread-count` | `communications.py:48` | Same polling approach for the chat badge. The API runs on Vercel serverless, so no WebSockets. |
| Disputes (`Dispute`, `DisputeMessage`) | `models.py:668` | Stays for formal booking disputes. Support chat can **link** to a booking and an admin can escalate a chat into a dispute. |
| Admin console tabs | `src/components/LiveAdmin.tsx`, `AdminRecords.tsx` | New "Support inbox" tab next to Disputes. |
| Audit log, rate limits | `AuditLog`, `enforce_rate_limit` | Every admin action audited; sending rate limited. |

## 3. How it will work (user journey)

1. User taps the chat icon (bottom-right, 44px, labelled "Help").
2. Panel opens: "How can we help?" + topic chips (Booking, Payment/refund, KYC/verification,
   Account, Other) + optional "Which booking?" picker (only the user's own bookings).
3. User types a message → a support thread is created (status `open`) → admins get a
   notification.
4. Admin opens Support inbox → sees the thread with useful context (name, role, masked
   phone, linked booking id/status — **no KYC files, OTPs or payment secrets**) → replies.
5. User gets an in-app notification (and email/SMS if their preferences allow) and the chat
   icon shows an unread badge. Open panel polls every ~10 s while visible.
6. Admin marks the thread `resolved`. The user can reply within 7 days to reopen it;
   after that a new thread is started.
7. If it's a real booking dispute, admin clicks "Convert to dispute" → creates a `Dispute`
   with the chat linked.

Signed-out visitors (login problems) do **not** get the chat in v1 — they see the support
email/phone instead, to avoid spam and identity issues. (Decision D3.)

## 4. Action items

### A. Owner decisions (answered 8 Dec 2026)
- [x] **D1 Who replies:** admin and superadmin roles only (today the owner's account).
- [x] **D2 Hours shown in panel:** "Mon–Fri, 10am–6pm IST. We usually reply within 2 hours." (changed 9 Dec 2026 from Mon–Sat 9–7 to match the site footer)
      Outside those hours a system message says: "We're offline right now. We'll reply
      after 10am IST on the next working day."
- [x] **D3 Who can chat:** signed-in users only. Signed-out visitors see the support contact.
- [x] **D4 Attachments:** text only in v1; photos/PDF in v2 via private S3 + malware scan.
- [x] **D5 Retention:** 3 years from thread close. **Still needs legal/privacy review before
      launch**; Privacy Policy must say so. Auto-deletion job is a later item.
- [x] **D6 Alerts:** in-app + email to admins for new threads and user replies. No SMS/WhatsApp.

### B. Database (one Alembic migration, additive only)
- [ ] `support_threads`: id, public_id (e.g. `SUP-24001`), user_id, topic (enum),
      booking_id (nullable FK), status (`open`, `awaiting_user`, `resolved`, `closed`),
      priority, assigned_admin_id (nullable), last_message_at, user_last_read_at,
      admin_last_read_at, resolved_at, created_at.
- [ ] `support_messages`: id, thread_id, sender_id, sender_role (`user`/`admin`/`system`),
      body (max 2000 chars), created_at. No edit/delete by users (kept for audit).
- [ ] Indexes: (user_id, status), (status, last_message_at) for the admin inbox.
- [ ] Rule: max 1 open thread per user per topic+booking (avoid duplicate tickets).
- [ ] Run `scripts/check-migrations.ps1`; production migration follows the guarded
      release steps (backup branch first).

### C. Backend API (`backend/app/api/support.py`, logic in `backend/app/services/support.py`)
User endpoints (owner-only, 404 for other people's threads):
- [ ] `GET  /api/v1/support/threads` — my threads.
- [ ] `POST /api/v1/support/threads` — start (topic, optional booking_id I own, first message). 201.
- [ ] `GET  /api/v1/support/threads/{id}/messages?after=` — incremental fetch for polling.
- [ ] `POST /api/v1/support/threads/{id}/messages` — reply (reopens a resolved thread ≤7 days, else 409).
- [ ] `GET  /api/v1/support/unread-count` — for the badge (light rate limit).

Admin endpoints (admin/superadmin role check on server):
- [ ] `GET  /api/v1/admin/support/threads` — server-side search/filter/sort/paginate
      (status, topic, unread, assigned, date).
- [ ] `GET  /api/v1/admin/support/threads/{id}` — thread + minimal user/booking context.
- [ ] `POST /api/v1/admin/support/threads/{id}/messages` — reply.
- [ ] `POST /api/v1/admin/support/threads/{id}/status` — resolve/close/reopen (reason required for close).
- [ ] `POST /api/v1/admin/support/threads/{id}/assign` — (useful later when you hire staff).
- [ ] `POST /api/v1/admin/support/threads/{id}/convert-to-dispute` — only if booking linked.

Cross-cutting:
- [ ] Pydantic schemas with bounds (body 1–2000 chars, topic enum, page size cap 50).
- [ ] Rate limits: start thread 5/hour/user, send 30/min/user, unread-count 120/min.
- [ ] Audit events: admin reply, status change, assign, convert.
- [ ] Notifications via `notify()` with dedupe keys: new thread → all admins;
      admin reply → user; resolved → user.
- [ ] Suspended users: can read old threads but cannot send (or decide otherwise in D1).
- [ ] Never return KYC docs, OTPs, auth or payment secrets in the context panel.

### D. Frontend
- [ ] `src/components/SupportChatLauncher.tsx` — floating icon + unread badge, shown for
      signed-in non-admin roles; hidden on admin screens.
- [ ] `SupportChatPanel.tsx` — named dialog, focus trap, Escape to close, focus restore,
      scroll lock (per AGENTS.md modal rules); full-screen on mobile, side panel on desktop.
- [ ] States: loading, empty ("Start a conversation"), sending, failed-to-send (retry),
      signed-out, suspended, rate-limited, offline-hours notice.
- [ ] Polling: every 10 s only while the panel is open and the tab is visible; badge rides
      on the existing notification poll.
- [ ] Admin: `SupportInbox` tab in `LiveAdmin.tsx` — list (unread first), thread view,
      reply box, Resolve / Close / Convert-to-dispute buttons with confirmation.
- [ ] Types + calls added to `src/lib/api.ts` (shared client, no ad-hoc fetch).
- [ ] Mobile-first check at 375px and desktop; keyboard + screen-reader labels.

### E. Tests (written first, watched fail)
- [ ] Backend: user cannot read/post to another user's thread (404); non-admin blocked from
      admin endpoints (403); booking_id must belong to user; body bounds; rate limits;
      reopen window; duplicate-open-thread rule; notifications created once (dedupe);
      audit rows on admin actions; suspended user cannot send.
- [ ] Integration: create → admin reply → user unread count → resolve → reopen.
- [ ] Frontend: launcher visibility by role, dialog accessibility, send/retry, empty and
      error states, admin inbox filters.
- [ ] Full suites: `npm test`, `npm run build`, `ruff`, `pytest`, migration check.

### F. Policy / content
- [ ] Privacy Policy line: support chats are stored and read by TransivoX staff.
- [ ] Panel text: "Don't share OTPs, passwords, card or Aadhaar numbers here."
- [ ] Real support hours/contact from D2 — no invented details.

### G. Release
- [ ] Feature flag `SUPPORT_CHAT_ENABLED` (off by default) so it can ship dark.
- [ ] Release per the usual steps: backup → guarded migration on Neon → API → website.
- [ ] Smoke check on live with your own test customer account, then switch the flag on.

## 5. Out of scope for v1 (possible v2)
- "Assign to admin" and "Convert to dispute" (deferred 8 Dec; see the API contract file).
- Photo/PDF attachments (via private S3 + malware scan).
- WhatsApp two-way support (WATI) — messages would come into the same inbox.
- AI suggested replies / FAQ auto-answers.
- Typing indicators, read receipts, true real-time (would need a WebSocket/SSE host outside Vercel serverless).
- Chat for signed-out visitors.

## 6. Rough size
Backend + migration + tests: ~1.5–2 days. Frontend user panel + admin inbox + tests: ~1.5–2 days.
Release + live check: ~0.5 day. Total ≈ 4 working days.
