# Runbook: back up and restore Loreforge (Phase 0, ADR-0011)

This is for the GM who hosts the server, and assumes the stack from [deployment.md](deployment.md).

A backup holds:
- the database (consistent as of one moment);
- the private uploaded images;
- the proxy's certificate authority, so players' devices keep trusting it after a restore.

It is one encrypted file. Your env file and the backup passphrase are **not** in it. Keep both somewhere else, such as a password manager.

**Open decision #3:** how often to back up, how many backups to keep, and where to keep the off-host copy. Until you decide, nothing runs automatically.

## Before the first backup (once)

1. **Prerequisites.** You need `docker compose`, `gpg` (GnuPG 2.2 or later) and `python3` on the host.
2. **Create the passphrase file.** Keep a copy of the passphrase outside the server:

   ```bash
   install -m 600 /dev/null ~/.loreforge-backup-passphrase
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > ~/.loreforge-backup-passphrase
   ```

   Without the passphrase, a backup cannot be restored, by anyone.
3. **Store `infra/.env.prod`** (or at least its values) in the same safe place. A restore needs the same keys. The manifest lists their names.

## Take a backup

```bash
scripts/backup.sh loreforge-prod infra/.env.prod /srv/loreforge-backups \
  --passphrase-file ~/.loreforge-backup-passphrase
```

The script refuses a passphrase file that other users can read.
- **Staging.** While it runs, unencrypted data is staged in `/var/tmp` on the server, readable only by you, and removed afterwards. To stage on another local disk, set `LOREFORGE_BACKUP_TMP`. It needs free space for about one copy of the database and images.
- **The output directory** only ever receives encrypted data, so it can be a mounted NAS or USB disk.

It writes two files, both mode 600:

| File | Content |
|---|---|
| `loreforge-<UTC time>.tar.gpg` | The backup (AES-256, integrity-protected) |
| `loreforge-<UTC time>.manifest.json` | What the backup holds: revision, row counts, versions, checksums. It contains no secrets. |

Then copy the `.tar.gpg` file off the host: another disk, another machine, or cloud storage. A copy on the same disk does not survive the disk failing.

The game keeps running during a backup. Uploads made while it runs are either in the backup completely, or not at all.

**Protect the backups.** They contain the CA's private key. Anyone with a backup *and* the passphrase could impersonate websites to the players' devices (see deployment.md §3). Keep backups readable only by you.

## Restore

A restore always goes into a **clean** compose project: one with no containers and no volumes. It never overwrites a running game.

1. **Free the ports and the project.** If the old stack still exists (for example a damaged database), stop it, and keep its volumes until the restore is verified:

   ```bash
   docker compose -p loreforge-prod -f infra/compose.prod.yaml --env-file infra/.env.prod down
   ```

   Then restore under a **new** project name. To reuse the old name, first remove the old project's volumes, with `down -v`. Do this only once you are sure you do not need them.
2. **Restore:**

   ```bash
   scripts/restore.sh /srv/loreforge-backups/loreforge-<time>.tar.gpg loreforge-prod2 infra/.env.prod \
     --passphrase-file ~/.loreforge-backup-passphrase
   ```

   It prints each step and stops at the first problem:
   - a wrong passphrase, or a damaged or edited archive, is refused before anything is created;
   - a project that is not clean is refused, and so are ports a running stack still publishes;
   - every file must match the manifest;
   - the database is restored all or nothing, and its row counts and schema revision must match the manifest;
   - migrations bring an older backup forward;
   - every uploaded image is checked byte for byte;
   - only then does the game start serving again.

   The restore stages decrypted data in `/var/tmp`; set `LOREFORGE_RESTORE_TMP` to use another local disk. It uses the images already built on the host and builds only missing ones from your checkout. If it notes that an image differs from the one that wrote the backup, the code version may differ; migrations handle older backups.
3. **If it fails after the database started,** the partial project is kept for inspection. Remove it before trying again:

   ```bash
   docker compose -p loreforge-prod2 -f infra/compose.prod.yaml --env-file infra/.env.prod down -v
   ```

4. **Check it** as a GM and as one player: sign in, open the campaign, open a handout with an image. Players do not need to trust the CA again; the restored root is the same.

### Restoring onto a different host, or after a suspected compromise

Sessions are restored as they were, so devices that were signed in stay signed in. That is right for the same server. After moving to a new host, or if a device or the old server may be compromised, end every session (everyone signs in again):

```bash
docker compose -p loreforge-prod2 -f infra/compose.prod.yaml --env-file infra/.env.prod exec -T db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "UPDATE auth_session SET revoked_at = now() WHERE revoked_at IS NULL;"'
```

If the env file itself may have leaked, put a new `POSTGRES_PASSWORD` in it **before** restoring. The backup holds no database roles: the new project creates its role from the env file, and `pg_restore --no-owner` gives that role every object.

## Practise it

```bash
scripts/backup-restore-drill.sh
```

The drill runs on disposable copies of the stack on `https://loreforge.test:28443`; your real data is not touched. It:
- seeds a campaign through the API, including a revoked player;
- checks that a backup whose dump fails is reported as failed;
- backs up while uploads are being written, then destroys the original;
- checks that a wrong passphrase, a damaged or edited archive, an archive missing an image, a busy port and a non-clean target are all refused;
- restores into a clean project;
- compares what the GM, three players and an outsider can see, the image bytes, the sessions and the CA;
- restores a backup one schema version older.

It prints one PASS/FAIL line per check, plus the backup and restore times. The latest results are in `docs/progress/evidence/P0-08.md`.

## Known limits (Phase 0)

- **Data loss window.** You lose whatever changed since the last backup you took. Nothing is scheduled yet (decision #3).
- **Timing.** A backup reads the whole database and asset volume each time. Drill timing on a small campaign: about 2 s to back up, while uploads are in progress, and 13 s to restore. Large asset volumes take longer and need free disk space for one plaintext copy in the staging directory.
- **Forward migration.** Restoring an older backup into newer code runs migrations forward. The drill covers one revision back, created by downgrading a fresh stack. A real backup from an older release will be tested at the first release after P0-08.
- **What is not restored.** The env file, the backup passphrase and, once chosen, any AI provider credentials. You supply them.
