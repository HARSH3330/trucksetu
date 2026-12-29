# TransivoX security baseline

## Implemented controls

- Environment-only secrets and production startup validation
- Password hashing, signed tokens, secure OTP generation and hashed OTP storage
- Request IDs, structured request logs, trusted hosts, restricted CORS, security headers and rate limiting
- Database transactions and row locking for allocation, capacity, payment and workflow changes
- Participant checks for quotes, bookings, chat, reviews and disputes
- Payment success only after verified provider evidence; no full card storage
- Private object-storage architecture with signed URLs for sensitive documents
- Immutable financial, quotation, booking, cancellation and audit snapshots
- Optional two-step login for administrators: authenticator-app codes, plus 10 single-use recovery codes. App secrets are stored encrypted and recovery codes hashed. Once set up, every password sign-in needs a code; five wrong codes pause app codes for 15 minutes, while recovery codes keep working
- `ADMIN_MFA_REQUIRED` (off by default) blocks admin tools for any administrator session that has not passed the second step
- One reply for a wrong password, an unknown email and a paused account. Failed sign-ins are limited per account and per address. An administrator with two-step login is emailed instead of paused, so wrong passwords from strangers do not pause the account
- Turning two-step login on or off, admin recovery and "sign out everywhere" end refresh sessions and access tokens
- Optional Sentry alerts for API errors, limited to error type, code location, route template, method, request ID, database error code, environment and release. Exception text, request data and user details are not sent
- Security emails to the affected administrator, when SMTP is configured, for two-step login changes, recovery-code use, five wrong codes, admin recovery and repeated failed sign-ins. They are sent after the reply, and failed sends are audited
- Audit entries for wrong two-step codes at sign-in or when turning it off, and for wrong passwords when setting it up or turning it off
- Administrators change their own password while signed in, with the current password and, while two-step login is on, a code. This ends every session, is audited and is emailed to them when SMTP is configured
- Only a superadmin can give or remove the `admin` role, on an existing account and after re-entering their own password. To receive it, the account must be active, have a verified email and not be a truck owner or driver. Superadmin accounts cannot be created or changed this way
- Giving or removing admin access ends that person's refresh sessions and access tokens; removing it also deletes their two-step login. Both actions and wrong owner passwords are audited, and both people are emailed when SMTP is configured

These controls are in the code. Whether they are active depends on the release and settings; see `DEPLOYMENT.md`.

Known limits: someone using several addresses can still pause an account that has no two-step login, and signup still reveals whether an email is registered.

## Required before public launch

Commission an independent penetration test and Indian privacy/legal review. Configure production secrets in a managed secret store, TLS at the load balancer, restricted database networking, encrypted backups, alerting, dependency scanning and tested disaster recovery. Rotate any credential suspected of exposure.

Report suspected vulnerabilities privately to the platform administrators. Do not include Aadhaar, payment credentials or other sensitive personal data in an ordinary support message.
