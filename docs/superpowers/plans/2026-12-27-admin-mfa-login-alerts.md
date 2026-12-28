# Admin two-step login, login fixes and error alerts

Status: **built locally on 27 December 2026, not committed or released.** The findings below describe the code before this work.

Scope: security behaviour only. No redesign, no change to customer, truck owner or driver sign-in screens.

## What the code does today

| # | Finding | Where |
|---|---|---|
| 1 | Admins sign in with a password only. | `backend/app/api/auth.py`, `login` |
| 2 | The password is checked before the lock. While an account is locked, a wrong password returns 401 and the correct one returns 423, so an attacker can keep guessing and learn when they are right. | same |
| 3 | Five wrong passwords from anywhere lock an account for 15 minutes, so anyone who knows an email can keep its owner out. The counter never expires; only a successful sign-in or a password reset clears it. | same |
| 4 | An unknown email skips the slow password check, so its reply is faster. | same |
| 5 | The login limit is per address **and** email together. One address can try many emails, held back only by the general per-minute limit. | `core/rate_limit.py`, `core/middleware.py` |
| 6 | `logout-all` revokes refresh sessions but not access tokens, which work for up to 30 more minutes. | `auth.py`, `logout_all` |
| 7 | Server errors are logged but nobody is told. `SENTRY_DSN` exists and is unused. | `core/middleware.py`, `main.py` |

## Part 1: Admin two-step login

**Method:** a 6-digit code from an authenticator app (Google Authenticator, Microsoft Authenticator and similar). Not SMS or email: SMS is not live yet, and email codes fail if the mailbox is stolen.

### Behaviour

- **Setup:** a signed-in admin opens Account security, confirms their password, and adds the setup key to their app. The same screen shows 10 single-use recovery codes, once. They confirm they have saved the codes, then enter a code from the app to turn it on. Every session is signed out, including this one.
- **Sign-in:** correct password, then a code or a recovery code. No session or cookie is created before the second step passes.
- **Lost phone:** use a recovery code. If those are lost too, use the existing `recover-admin` deployment-token route with a new, explicit `reset_mfa` option. An ordinary password recovery leaves two-step login on.
- **Limits:** five wrong codes pause app codes for 15 minutes and email the admin. Recovery codes still work during the pause. Wrong codes and wrong setup passwords are audited, except a wrong code while finishing setup. This step is only reachable with the correct password, so strangers cannot trigger it. A used code cannot be used again.
- **Turning it off:** needs the password and a current code or recovery code. Every session is signed out, including this one.
- **Replacing the phone:** turn it off, then set it up again on the new phone.

### Enforcement

About 30 endpoints check for the admin role by hand, outside `require_roles`. So the check goes in `current_user`, which they all use: an admin whose session has not passed step two is refused everywhere except `/auth/me`, two-step setup and sign-out.

`ADMIN_MFA_REQUIRED` (default `false`) controls whether admins without two-step login are blocked. An admin who has set it up is always asked, whatever the setting.

### Data and configuration

Migration `39`, additive only:

- `admin_mfa`: user, encrypted secret, enabled time, last used time step, failed attempts, paused-until time
- `admin_mfa_recovery_codes`: user, code hash, used time
- `refresh_sessions.mfa_verified_at`: carried forward when the session rotates
- `users.login_failures_since`: used by Part 2

`MFA_ENCRYPTION_KEY` is a new server secret, separate from `SECRET_KEY`. Losing it stops app codes; recovery codes still work, and two-step login must then be set up again. Setup is refused if it is missing. With `ADMIN_MFA_REQUIRED=true` and a missing or invalid key, the API still starts but logs an error, and admins without two-step login are blocked and cannot set it up. `cryptography` becomes an explicit dependency in both manifests; it is already installed through PyJWT. The code algorithm uses the standard library and is tested against the published RFC 6238 values.

## Part 2: Login fixes

1. **Check the pause before the password.** While paused, right and wrong passwords get the same reply.
2. **Same work for unknown emails:** run a password check against a dummy hash.
3. **Same message** for wrong password, unknown email and paused account: "Email or password is incorrect, or sign-in is paused after too many attempts. Wait 15 minutes or reset your password." A suspended account is only told so after the correct password.
4. **Fairer limits:**
   - per address and email: 10 attempts in 15 minutes (as today)
   - per address, all emails: 100 failed attempts in 15 minutes. It is generous because Indian mobile networks put many people behind one address.
   - per account, all addresses: pause after 50 failures within an hour, instead of 5 ever
   - admins with two-step login on: no account-wide pause, but an alert email at 50 failures
5. **`logout-all`** also ends access tokens immediately.

**Left over on purpose:**

- Someone using several addresses can still pause a non-admin account. It takes 50 tries instead of 5.
- Signup still says "An account already exists for this email", so it still reveals registered emails. Fixing that changes the signup journey, so it is a separate decision.

**Check first:** the limits are only shared between servers when Redis works. Confirm production has a working Redis and `REDIS_REQUIRED=true`. Trade-off: with that on, a Redis outage blocks sign-in. Also confirm the host overwrites `X-Forwarded-For`, since the limiter trusts its first value.

## Part 3: Error alerts

**Sentry for API errors, chosen by the owner.** It groups repeats, so one fault does not send hundreds of emails.

- The middleware catches exceptions itself, so it must report them explicitly. Database errors returned as 500 or 503 are reported from their own handler.
- **Sent:** exception type, file, function and line, HTTP method, route template, database error code, request ID, environment, release.
- **Never sent:** exception message, request body, headers, cookies, query string, local variables, user details. A test feeds in fake secrets and fails if any appear in the event.
- An empty `SENTRY_DSN` turns it off. A Sentry failure must never break a request.

**Security emails** to the affected admin through the existing SMTP setup: two-step login turned on, turned off or reset; recovery code used; five wrong codes; admin password recovered; 50 failed sign-ins. No codes, tokens or links in them. They are sent after the reply. If sending fails, the action still completes and the failure is audited.

**Uptime check:** if the whole API is down it cannot report itself. Point an outside monitor at `/health/ready`. This is an account the owner creates, not code.

Browser errors are not included in this round.

## Tests, written first

- **Two-step login:** RFC values, clock drift, reused code, wrong-code pause, single-use recovery codes under simultaneous requests, no cookie before step two, rotation keeps step-two status, password recovery keeps two-step login on.
- **Enforcement:** go through every registered authenticated route and confirm an admin session without step two is refused outside the allowed list. New endpoints are then covered automatically.
- **Login:** a paused account gives identical replies for right and wrong passwords; unknown emails still run a password check; counters expire; customers are unaffected.
- **Alerts:** nothing private in events; a broken alert service does not change the response.
- **Existing tests to change:** `test_release_counter_persistence.py` and `test_identity_rejection_transactions.py` expect a lock after five failures, and the first also expects 423. These change because the rule changes.
- **Full checks:** backend unit and integration suites, frontend tests and build, migration check, browser test of admin setup and sign-in on phone and desktop sizes.

## Build order

1. Migration and two-step login (API, then the two small screens)
2. Login fixes
3. Error alerts and security emails

Each is a separate commit, once commits are authorised.

## Release order

Each live step needs the owner's go-ahead.

1. Take a database backup branch, then run migration 39.
2. Add `MFA_ENCRYPTION_KEY`, and `SENTRY_DSN`.
3. Release the API, then the website, with `ADMIN_MFA_REQUIRED=false`.
4. Immediately after release, the owner sets up two-step login (until then, someone with the password could enrol their own phone), stores the recovery codes offline, and signs in again to prove it works.
5. Test one recovery code.
6. Set `ADMIN_MFA_REQUIRED=true`.

Rollback: set `ADMIN_MFA_REQUIRED=false` (admins who have set it up are still asked for a code), or redeploy the previous version. That version ignores the new tables, but it also signs admins in with a password only.

## Owner decisions

1. **Alert service:** the owner chose Sentry. It is a new outside company receiving technical error data, so the Privacy page may need an update; ask the privacy reviewer.
2. **Limits:** 50 failures per account per hour, and 100 per address per 15 minutes.
