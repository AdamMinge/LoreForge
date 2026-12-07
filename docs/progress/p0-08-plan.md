# P0-08: Backup and restore (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal (08-roadmap exit criterion; REL-07):**
- Back up the database, the private assets and the configuration needed for recovery.
- Restore them into a **clean** environment.
- Compare references and **authorized views** (integrity and permission checks pass; assets are present).
- Record the procedure, the actual recovery time and the limitations.

**Spec:**
- 02-architecture: "Schedule PostgreSQL-consistent backups, including private assets, configuration needed for recovery and rules versions; encrypt independent copies, restrict access, test restoration into a clean environment."
- 10-acceptance REL-07
- 09-decisions WEB-012
- ADR-0002 (the stack, and the `caddy-data` CA root)

## Decisions (reversible defaults, recorded in ADR-0011)

| Topic | Default |
|---|---|
| What is backed up | <ul><li>`pg_dump --format=custom` of the database, consistent as of one snapshot;</li><li>a tar of the `asset-data` volume;</li><li>a tar of the `caddy-data` PKI directory, so players keep trusting the same CA root;</li><li>a `manifest.json` with: creation time, Alembic revision, `RULES_VERSION`, the AI `SCHEMA_VERSION` and `PROMPT_VERSION`, image tags, row counts per table, and the SHA-256 of every file.</li></ul>The env file is **not** copied into the archive. Its keys are recorded so the operator knows what to restore, but its secrets are not: they belong to the server's secret store (02-architecture). |
| Consistency | Assets are written before their rows commit and are never modified afterwards. So the asset tar is taken **after** the dump, and every asset row in the dump has its file. Orphan files (uploads after the dump) are reported, not treated as an error. |
| Encryption | The archive is encrypted with `gpg --symmetric --cipher-algo AES256`, which includes an integrity check, using a passphrase file kept **separately** from the backup. A plaintext archive never leaves the machine. Output files are created with mode 600. |
| Restore target | A clean compose project: <ol><li>start PostgreSQL only;</li><li>`pg_restore --exit-on-error` into the empty database;</li><li>run `alembic upgrade head`, which must be a no-op at the same revision;</li><li>restore the asset and CA volumes;</li><li>start the API, worker and proxy.</li></ol>The restore refuses a non-empty target and a manifest whose checksums do not match. |
| Sessions | Restored as they are. This is a same-server recovery, so signed-in players stay signed in. A restore to a *different* host should revoke sessions; the runbook gives the CLI command. Open: a "revoke all sessions" flag for restore, which needs GM input. |
| Drill | `scripts/backup-restore-drill.sh`: <ol><li>Seed a production-shaped stack A through the API: GM, two players, lore with secrets, a targeted publication with an image, rolls, an encounter and a queued AI job.</li><li>Record each actor's authorized views and the asset bytes.</li><li>Back up and destroy A.</li><li>Restore into stack B.</li><li>Compare: row counts and the Alembic revision; the GM, Ada, Ben and outsider views (status and body); asset SHA-256 through the authorized route; old sessions still valid; the CA root identical; the audit and lore history intact.</li><li>Tamper with a copy of the archive and confirm the restore refuses it.</li><li>Record the elapsed times.</li></ol> |

## Tasks

- [x] **T1 Backup tool:**
  - `scripts/backup.sh <project> <env-file> <out-dir> --passphrase-file <file>`, producing `loreforge-<timestamp>.tar.gpg` and `manifest.json`.
  - The manifest and row counts come from a small module (`loreforge_api.ops.manifest`), run inside the API container.
  - Pytest covers the manifest builder (versions, per-table counts, checksums) and checksum verification (a tampered file is refused).
- [x] **T2 Restore tool:**
  - `scripts/restore.sh <archive> <project> <env-file> --passphrase-file <file>`.
  - It refuses a non-empty target and a wrong passphrase or a corrupted archive.
  - It verifies the checksums and the migration revision.
- [x] **T3 Drill:** `scripts/backup-restore-drill.sh` as described above, printing PASS/FAIL lines and the timings.
- [x] **T4 Review + evidence:** an independent review; ADR-0011; `docs/runbooks/backup-restore.md`; `evidence/P0-08.md`; progress updates; the Phase 0 exit summary.

## As built (deviations)

- **Module split.** `loreforge_api.ops.manifest` is standard-library only, so the host scripts run it directly (`python3 -I`). `loreforge_api.ops.inventory` runs in the API container (versions; asset rows against files by SHA-256).
- **Counts and dump share one snapshot.** psql exports a `REPEATABLE READ` snapshot, runs `pg_dump --snapshot`, then counts rows in the same transaction. The manifest's counts therefore match the dump exactly, even with concurrent writes.
- **No queued AI job in the drill.** The production stack runs with `LOREFORGE_AI_PROVIDER=none`, so extraction answers 503 and the mock provider is refused in production. `ai_job` is still part of the row-count comparison.
- **Olga, the outsider,** is a player in a second campaign, so her refusals in campaign A are real authorization decisions, not missing sessions.

## Review focus

- A backup taken while uploads are in flight (an asset row without its file, or a file without its row).
- Restoring an older backup into a newer code version (migrations forward).
- Leaving a plaintext backup, a passphrase or a database password in logs, the process list or world-readable files.
- A restore over a live database by mistake.
- Players' authorized views after restore: nothing becomes visible that was not before.
