# ADR-0011: Encrypted backups and verified restore into a clean environment

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (P0-08). The **schedule, retention and off-host target** (RPO/RTO) are still open decision #3.
- **Requirements / decisions:**
  - 02-architecture "Backups"
  - 10-acceptance REL-07 and the acceptance flow, step 8
  - 09-decisions WEB-012
  - ADR-0002 (the stack and the `caddy-data` CA)
  - ADR-0007 (history and audit)
  - roadmap P0-08

## Decision

### What a backup contains

There is one archive per backup: `loreforge-<UTC timestamp>.tar.gpg`. It holds:

| File | Content |
|---|---|
| `database.dump` | `pg_dump --format=custom` of the whole database |
| `assets.tar` | The private asset volume, named `<campaign>/<asset>` |
| `caddy-data.tar` | The proxy's `/data/caddy`: the internal CA root and key, and its certificates. Restoring it means player devices keep trusting the same root (ADR-0002 option A). |
| `manifest.json` | Format `loreforge-backup/1`, the creation time, the Alembic revision, every public table's row count, the rules and AI contract versions (`RULES_VERSION`, `SCHEMA_VERSION`, `PROMPT_VERSION`), the image of each service, the **names** of the env file's keys, and the size and SHA-256 of every file |

The env file's **values** (the database password, the site address and so on) are not in the backup. They belong to the server's secret store (02-architecture); the manifest lists which keys must be provided again. The backup passphrase is likewise kept apart from the backups.

### Consistency

- **The database.** The dump and the row counts come from **one snapshot**:
  1. A psql session (a bash coprocess) opens a `REPEATABLE READ, READ ONLY` transaction and exports its snapshot (`pg_export_snapshot`). It keeps the transaction open.
  2. `pg_dump --snapshot=<id>` runs as a separate `exec` and **streams to the host**:
     - no dump file is ever written inside the database container, where an interrupted backup could otherwise leave one behind;
     - pg_dump's own exit status decides. A pg_dump that dies mid-`COPY` fails the backup, and no archive is written. The first version ran pg_dump through psql's `\!`, whose failure psql ignores; the independent review found that a truncated dump was then archived as a "successful" backup.
  3. The same psql session then counts every table and commits.

  Concurrent writes neither tear the dump nor make the counts disagree with it.
- **Assets.** Asset files are written (fsync, then an atomic rename) **before** their row commits, and are never modified afterwards. So the asset tar, taken **after** the dump, contains a file for every asset row in the dump. A file whose row is not in the dump (an upload that committed after the snapshot, or never committed) is an *orphan*. Restore reports orphans; they are harmless, because nothing reaches a file without its row.
  - **Uploads in flight.** The tar runs while uploads are being written:
    - half-written `*.tmp` files are excluded;
    - GNU tar's "file changed/removed as we read it" (exit status 1) is expected;
    - exit status 2 or more fails the backup.
- **The CA.** It changes only when Caddy renews certificates. The root and key are long-lived.

### Encryption and handling

- **The archive.** It is encrypted with `gpg --symmetric --cipher-algo AES256` (S2K SHA-512, iterated). OpenPGP's integrity protection makes any modification fail decryption.
- **The passphrase.** It is read from a file (`--passphrase-file`), never from arguments or the environment. The backup refuses a passphrase file that its group or others can read.
- **gpg's state.** gpg runs with a private, temporary `GNUPGHOME`, so the operator's keyring is untouched.
- **File modes.** Everything is created under `umask 077`. The archive and an outside copy of the manifest are mode 600. The outside manifest has no secret values: it lets an operator see what a backup holds without decrypting it.
- **Plaintext.** It exists only in a mode-700 staging directory **on the server's own disk**, removed on exit: `LOREFORGE_BACKUP_TMP`, default `/var/tmp`.
  - The output directory only ever receives the encrypted archive (written as `.part`, then renamed) and the manifest. It can therefore be a NAS or removable disk.
  - Two backups in the same second are refused rather than overwritten.
- **Restore staging.** A restore streams `gpg --decrypt | tar -x` into a mode-700 directory (`LOREFORGE_RESTORE_TMP`, default `/var/tmp`), removed on exit. If gpg's integrity check fails, pipefail aborts the restore and the partial output is discarded. Neither default is `/tmp`, which is often RAM-backed.

### Restore into a clean environment

`scripts/restore.sh <archive> <project> <env-file> --passphrase-file <file>` stops at the first failure:

1. **Refuse a non-clean target.** The compose project must have no containers and no volumes. Restoring over live data is never possible. The env file's host ports must not be published by any running container. Otherwise the restore would fail only at the very end, next to a stack still running.
2. **Decrypt and verify.** A wrong passphrase or a damaged archive is refused before anything is created. The unpacked files must match the manifest exactly: sizes, SHA-256, no missing or extra files.
3. **An empty database.**
   - Use the images already on the host. Build from the checkout only the ones that are missing, as on a fresh recovery host. Builds are not reproducible, and rebuilding would retag images other projects use.
   - Note any image that differs from the one that wrote the backup.
   - Start PostgreSQL only and confirm the database has no tables. This is defence in depth: a clean project has no volume, so its database is new.
4. **Restore the dump.** `pg_restore --exit-on-error --single-transaction --no-owner --no-privileges`: all or nothing, and owned by the target's own database role.
5. **Compare before migrating.** The restored Alembic revision and every table's row count must equal the manifest.
6. **Restore the volumes.** The asset and CA volumes are written by the services' own unprivileged users (uid 10001).
7. **Migrate.** A one-off `migrate` run applies `alembic upgrade head`: a no-op at the same revision, and forward for an older backup. Restore reports which.
8. **Verify assets.** Every asset row must have its file with the recorded size and SHA-256 (`loreforge_api.ops.inventory assets`).
9. **Only now** start the API, worker and proxy. A restore that fails any check never serves the old sessions on the public port.

A failure after step 3 leaves the partial project for inspection. The operator removes it (`down -v`) before trying again.

### Sessions and authorization after a restore

The database is restored exactly, so the restored state is the state at the backup point:
- **Authorization:** membership revocations, publication audiences and the audit and lore history are as they were.
- **Sessions** are restored as they were. For a same-server recovery, players stay signed in.

A restore onto a **different** host, or after a suspected compromise, should end every session. The runbook gives the SQL for that. A `--revoke-sessions` flag needs a GM decision and is open.

## Options considered

- **A filesystem snapshot of the PostgreSQL volume:** not consistent without stopping the database, and tied to the PostgreSQL version. Rejected for Phase 0.
- **WAL archiving / point-in-time recovery:** a much smaller RPO, but continuous infrastructure and an off-host target. It waits for open decision #3. `pg_dump` meets "PostgreSQL-consistent" at the Phase 0 scale.
- **age or openssl instead of gpg:** gpg is installed on the host and is a well-known authenticated format. `openssl enc` has no integrity protection. age would be a fine alternative once installing tools is acceptable.
- **Copying the env file into the encrypted archive:** convenient, but it puts the database password and any future provider keys next to the data, protected only by the backup passphrase. 02-architecture keeps secrets in a separate mechanism. Rejected; only the key names are recorded.
- **Restoring into an existing project after `TRUNCATE`:** risks mixing states and mistakes against live data. Rejected in favour of "clean project only".

## Validation

`scripts/backup-restore-drill.sh` runs on a disposable production-shaped stack: seed, back up, destroy, refusals, then restore into a clean project. The results are in [evidence/P0-08.md](../progress/evidence/P0-08.md).
