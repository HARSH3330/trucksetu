# Database backups

A nightly GitHub Actions job (`.github/workflows/backup-database.yml`, 02:00 IST) takes a full
logical backup of the live Neon database, checks it, encrypts it with
`transivox-backup-public-key.asc` and keeps it as a workflow artifact for 30 days.
It can also be started by hand from the Actions tab ("Run workflow").

- **Database login:** the `transivox_backup_reader` role (read-only, not a Neon admin,
  connection limit 2, every session read-only). Stored only as the GitHub secret
  `BACKUP_DATABASE_URL`, using the direct (non-pooled) host.
- **Encryption key:** GPG key `607999B6B0FA9AAC4BBD5781E1633C133D822A18`, expires 19 Dec 2029.
  The private key and its passphrase are held by the owner only, outside this repository.
  Without them no backup can be opened.
- **Checks before upload:** the dump must list at least 50 tables with data, include
  `alembic_version`, and be over 100 KB. A failed run sends GitHub's normal failure email.

## Limits

- Artifacts count towards GitHub's free storage for private repositories (500 MB). Each
  backup is a few MB, so 30 days fits comfortably; check usage if the database grows.
- The backup lives in the same GitHub account as the code. Download an occasional copy
  (for example monthly) to separate storage you control.
- Scheduled workflows run only from the default branch (`main`).

## Restore (practise on a scratch database first)

1. Download the artifact from the workflow run and unzip it.
2. Start an empty Postgres 18 database (local Docker or a new Neon branch).
3. Run:

```bash
RESTORE_DATABASE_URL='postgresql://...scratch...' \
  bash ops/backup/restore-backup.sh transivox-db-<stamp>.dump.gpg <private-key.asc> <passphrase-file>
```

Never restore over live data without a reviewed recovery plan and a fresh Neon backup branch.
