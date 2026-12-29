# Deployment and recovery

Use independent local, staging and production environments. Production should use managed PostgreSQL, Redis and private S3-compatible storage with TLS and least-privilege service identities.

The CI workflow builds the web application, runs database migrations against disposable PostgreSQL, performs lint/type/test gates and builds containers only after those checks pass.

Before deployment:

1. Set `APP_ENV=production`, `DEBUG=false`, a long random `SECRET_KEY`, trusted hosts and explicit CORS origins.
2. Configure database, Redis, private storage, payment webhook, maps and selected communication credentials.
3. Run `alembic upgrade head` as a one-off release task.
4. Confirm `/health/live`, `/health`, `/health/ready`, `/version`, and `/openapi.json` with `scripts/smoke-api.ps1`.
   `/health/ready` reports PostgreSQL and Redis independently and returns a controlled 503 when required infrastructure is unavailable.
5. Run smoke tests for signup, KYC authorization, quote allocation, OTP, payments and capacity concurrency.

Back up PostgreSQL on a schedule with `scripts/backup-postgres.ps1`, encrypt the backup, copy it to a separate account or region and apply retention rules. Test restoration regularly. A backup that has never been restored is not considered verified.

Roll back containers to the prior immutable image when needed. Database migrations require an explicitly reviewed downgrade or forward-fix; never automatically destroy production data.

## Vercel environment format

List settings use comma-separated values (not JSON), for example:

```text
ALLOWED_ORIGINS=https://app.example.com,https://preview.example.com
TRUSTED_HOSTS=api.example.com,*.vercel.app
PILOT_DESTINATION_CITIES=Delhi,Gurugram,Noida
```

Set `REDIS_REQUIRED=true` for the closed pilot after managed Redis is connected. Keep it false only for liveness-only deployments where Redis-backed pilot operations are disabled.

## Release source identification

`GET /version` validates the entire source identifier instead of extracting hex
characters from an arbitrary label. The API prefers `VERCEL_GIT_COMMIT_SHA` when
available in the runtime, then a valid `BUILD_SHA`, otherwise returns `unknown`.
Both are nonsecret API metadata; use the actual release commit, not a deployment
ID or branch name. Valid identifiers are 7–40 hexadecimal characters or a full
64-character Git SHA-256 identifier. Matching this response to Vercel's source
commit is a release check, not proof that integrations are configured correctly.

Do not deploy uncommitted working-tree features by redeploying an older SHA.
After release authorization, publish the reviewed candidate, migrate once using
that candidate's migration files, deploy the API first and verify its schema,
then deploy the frontend from the same reviewed source revision. Run isolated
database and multi-role gates before authorizing the production sequence.

## Database migration release step

Run migrations once, before directing traffic to a new API build:

```powershell
cd backend
python -m alembic -c alembic.ini upgrade head
```

Do not run Alembic during application startup or from every serverless instance. Before release, run `scripts/check-migrations.ps1` to verify that the history has one head and a clean PostgreSQL upgrade compiles without connecting to the configured database. Create a Neon restore point or branch before upgrading an existing environment.

## Admin two-step login, sign-in limits and error alerts

API settings:

| Setting | Use |
|---|---|
| `MFA_ENCRYPTION_KEY` | Encrypts authenticator secrets. Keep it separate from `SECRET_KEY` and store a safe copy. Setup is refused without it. |
| `ADMIN_MFA_REQUIRED` | Default `false`. `true` blocks admin tools until the session has passed two-step login. |
| `LOGIN_ACCOUNT_FAILURE_LIMIT` | Default 50 wrong passwords on one account in an hour, then a 15-minute pause. |
| `LOGIN_ADDRESS_FAILURE_LIMIT` | Default 100 failed sign-ins from one address in 15 minutes. |
| `SENTRY_DSN` | Turns on API error alerts. Empty means off. Have the Privacy page reviewed before using it in production. |

Generate the key once and paste it straight into the host's secret settings:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Security emails also need the SMTP settings. They are sent after the API replies; failed sends are audited.

With `ADMIN_MFA_REQUIRED=true` and a missing or invalid key, the API still starts but logs an error. Administrators without two-step login are then blocked and cannot set it up. Fix the key, or set `ADMIN_MFA_REQUIRED=false`.

### Release order

1. Create a Neon backup branch, then run migration `20261227_39`. It only adds two tables and two empty columns. The new API needs it, so run it first. Start the transaction with `SET LOCAL lock_timeout='3s';` so it cannot hold up sign-ins behind a busy `users` table; if it times out, nothing has changed, so run it again.
2. Set `MFA_ENCRYPTION_KEY`, `ADMIN_MFA_REQUIRED=false` and, if used, `SENTRY_DSN`.
3. Release the API, then the website.
4. Immediately after release, the owner sets up two-step login. Until then, anyone with the admin password could enrol their own phone. The owner saves the recovery codes away from the phone, then signs in again with an app code.
5. The owner signs out and signs in once with a recovery code. That code is then used up.
6. Only then set `ADMIN_MFA_REQUIRED=true` and redeploy the API.

If you ever change a role directly in SQL, raise that user's `auth_version` by 1 in the same transaction. This ends their existing sessions.

### Wrong codes

At sign-in or when turning two-step login off, five wrong codes pause app codes for 15 minutes and email the administrator. Recovery codes still work during the pause. Those wrong codes, and wrong passwords during setup or turning off, are audited. Wrong codes while finishing setup still count towards a pause but are not audited or emailed.

### Changing an administrator password

A signed-in administrator opens **Account help > Change password**. It needs the current password, a new one of 14 to 72 characters with upper and lower case, a number and a special character, and a code while two-step login is on. It ends every session, keeps two-step login on, and is audited as `auth.password_changed` (`auth.password_change_refused` for a wrong current password). **Recover password** by email does not work for administrators.

### Lost phone

- **Recovery code available:** sign in with one, then turn two-step login off with a second code and set it up on the new phone.
- **Not enough codes left:** set a temporary `ADMIN_BOOTSTRAP_TOKEN` of at least 32 characters, redeploy the API, and run the command below. It sets a new password, turns two-step login off and ends every session. Sign in, set it up again, then remove the token and redeploy.

```powershell
.\scripts\recover-admin.ps1 -ApiBase "https://approved-api.example.com" -Email "admin@example.com" -ResetMfa
```

Without `-ResetMfa`, the script changes the password and leaves two-step login on.

### Lost or changed encryption key

App codes stop working and code entry returns 503. Restore the old key if you have it. If not, set a new key, then use the lost-phone steps; recovery codes still work because they do not depend on this key. Do not rotate the key casually: every administrator must set up again.

### Rollback

- `ADMIN_MFA_REQUIRED=false` stops blocking administrators who have not set it up. Those who have are still asked for a code.
- The previous API version ignores the new tables, so leave migration 39 in place. Administrators then sign in with a password only.
- Do not roll back the website alone: the old one cannot ask for a code, so administrators with two-step login could not sign in.
- Before returning to the new API after a rollback, be ready to run this straight afterwards. It ends sessions the old version opened without a code:

  ```sql
  UPDATE users SET auth_version = auth_version + 1 WHERE id IN (SELECT user_id FROM admin_mfa WHERE enabled_at IS NOT NULL);
  ```

- The old API pauses an account after 5 wrong passwords and shares the counter, so a few people may be paused for 15 minutes after a rollback.
- Downgrading the migration deletes every two-step login setup.

### Check on the host

- **Redis:** address limits are shared between API instances only through Redis. Use a working Redis with `REDIS_REQUIRED=true`. The trade-off is that a Redis outage then blocks sign-in and other rate-limited actions with a 503. With `false`, each instance counts alone when Redis is down. The per-account count is in PostgreSQL either way.
- **`X-Forwarded-For`:** the limiter trusts the first address in this header. The host must overwrite whatever the visitor sends, or the address limits can be avoided.
- **Uptime:** the API cannot report its own outage. Point an outside monitor at `/health/ready` and alert on anything other than 200.

## Giving another person admin access

Each administrator uses their own account. Nobody needs the owner's password or two-step code. This change has no database migration.

The owner (`superadmin`) opens **Control centre > Operational records > Users**, finds the person and chooses **Give admin access** or **Remove admin access**. Both need a reason of at least 10 characters and the owner's own password. Neither can create or change a superadmin.

Before giving access, check that the account:

- is active, with a verified email;
- is not a truck owner or driver account, because admins approve trucks and drivers;
- has a password its owner knows. Administrators cannot sign in with Google or use **Recover password**, so an account that has only used Google is refused until that person sets a password through **Account help > Recover password**.

Recommended, but the owner decides: set `ADMIN_MFA_REQUIRED=true` before giving a second person access. Follow the release order above first, because the setting applies to the owner too. The new administrator is then taken to two-step setup at their first sign-in.

Giving or removing access ends all of that person's sessions, so they must sign in again. Removing it also deletes their two-step login; their normal customer account keeps working. With SMTP configured, both people are emailed.

The audit log records `admin.access_given`, `admin.access_removed` and `admin.access_password_refused` (a wrong owner password).

### An administrator lost their phone or password

1. The owner removes their admin access. This also clears two-step login.
2. If they forgot the password, they reset it through **Account help > Recover password**. This needs SMTP and works only after step 1.
3. The owner gives access again, and they set up two-step login on the new phone.

If the owner is the one locked out, use the lost-phone steps above.

### Rollback

Going back to an earlier version removes the buttons but leaves existing admin roles in place. If someone should not keep access, remove it before rolling back.

## Private KYC storage

Use a private S3 bucket with public access blocked, object encryption enabled, versioning, access logging and a restricted application identity. Upload and download links expire after 10 and 5 minutes respectively. The API checks the object size, declared type and file signature before registering a document. Manual reviewers must accept every required, unexpired document before verification. Add bucket malware scanning and quarantine before expanding beyond the closed pilot.
