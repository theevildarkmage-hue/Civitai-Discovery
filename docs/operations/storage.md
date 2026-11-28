# Local storage and collection

The core stores authorized listing metadata in archive.sqlite inside the installation data directory. Artwork files are not downloaded to the archive. Keep the data directory on a local filesystem suitable for SQLite WAL. The owner account remains bound to the installation.

Set Collection interval in Settings to 12 or 24 hours. With verified Civitai authorization, the server sweeps recent finished Chicago half-days even when optional apps are off. Use Storage → Collect or resume to retry unfinished periods, or enter a finished day for backfill. Page limits and listing availability mean an older date can remain incomplete after collection. Pause preserves checkpointed data.

Discovery opens the exact selected period on Civitai's public listing API. If Civitai cannot locate it, try a newer period or retry later. A retired cursor can be reopened without discarding saved metadata. Unusually thin results stay partial until rechecked. A saved calendar date is not a guarantee that Civitai still offers that whole period.

Storage → Create backup makes a verified local SQLite snapshot. There are no scheduled backups or automatic deletion. A backup does not contain credentials, browser sessions, or the separate settings document. To restore, select a local backup and explicitly confirm replacement. Pause collection first. To delete a backup, confirm permanent deletion separately. This deletes that one snapshot, not the current archive. Retention preview counts older records without changing any data.

If Storage reports incorrect Chicago boundaries, select that date and the affected period under **Archive integrity**. Check it before confirming a repair. Repair fixes saved membership links without deleting artwork. A corrected receipt with unverified coverage remains partial until collection proves it. If the SQLite file itself is damaged, restore a verified backup. Safe Mode allows checks but not repair.

If the primary archive cannot open, the core starts in recovery mode. Sign in as the installation owner, open **Storage**, select an existing local backup, and confirm. Discovery checks the backup before replacing the archive and keeps the damaged original and any sidecars in a private recovery folder. Collection and optional apps stay off until you restart. If there is no backup or verification fails, the app does not create an empty replacement.

If Diagnostics reports an unreadable boot receipt, Discovery stays in Safe Mode and preserves the file. Keep a copy of the damaged local receipt for diagnosis. Restore a known-good boot receipt from a trusted local backup before restarting. The Diagnostics button does not overwrite a damaged receipt.

### Import a v3 archive

On the local installation, add `--legacy-archive <snapshot.sqlite3>` to the usual Discovery startup command. Select a separate finalized SQLite export. A live WAL database can be read only with its existing WAL and shared-memory files. Do not copy just the main file of a running installation. Follow the usual OAuth sign-in.

Open Storage from the account menu and select **Preview selected archive**. Check the verified Chicago periods and whether the importer can reuse the old membership index. **Import archive metadata** stages the saved records and shows counts after publication. Stop before publication leaves the destination unchanged. Existing v4 artwork and complete receipts are preserved. Repeating the same source does not add rows again. The source is never repaired in place.

The transfer includes supported artwork metadata and verified coverage, not settings, account credentials, local media, reactions under your account, or other private profile data. Ratings still apply when Daily Gallery displays imported records. The importer is not available over a LAN or public listener. See [ADR-0026](../decisions/ADR-0026-legacy-archive-import.md).

## Personal profile choices and viewing history

For a separate v3 profile, pass `--legacy-profile <local-v3-profile-directory>` on the loopback launch. Choose a consistent exported profile or one with existing SQLite WAL sidecars. Sign in normally to the Civitai account that owns the source and open **Storage**. The preview is read-only. Review **v3 preferences**, **v3 creator viewing history**, and **v3 account caches** separately, and confirm only the imports you want. The source folder must not overlap the v4 data root. Transfer does not reuse a v3 login or alter the original files.

Existing v4 reading progress stays intact. Old unowned Time Machine positions and provider-authoritative caches are not restored as if they were verified today. The preview identifies what will be rebuilt, and old follower counts and exclusions are marked stale. The preference import does not enable an old automatic collection schedule without the separate checkbox. If sign-in, source files or destination settings change between review and confirmation, preview again. Repeating a successfully applied import does not create duplicate entries. See [ADR-0050](../decisions/ADR-0050-transfer-owned-v3-state-with-source-provenance.md).
