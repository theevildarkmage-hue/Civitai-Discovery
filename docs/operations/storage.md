# Local storage and collection

The core stores authorized listing metadata in archive.sqlite inside the installation data directory. Artwork files are not downloaded to the archive. Keep the data directory on a local filesystem suitable for SQLite WAL. The owner account remains bound to the installation.

Set Collection interval in Settings to 12 or 24 hours. With verified Civitai authorization, the server sweeps recent finished Chicago half-days even when optional apps are off. Use Storage → Collect or resume to retry unfinished periods, or enter a finished day for backfill. Page limits and listing availability mean an older date can remain incomplete after collection. Pause preserves checkpointed data.

Discovery opens the exact selected period on Civitai's public listing API. If Civitai cannot locate it, try a newer period or retry later. A retired cursor can be reopened without discarding saved metadata. Unusually thin results stay partial until rechecked. A saved calendar date is not a guarantee that Civitai still offers that whole period.

Storage → Create backup makes a verified local SQLite snapshot. There are no scheduled backups or automatic deletion. A backup does not contain credentials, browser sessions, or the separate settings document. To restore, select a local backup and explicitly confirm replacement. Pause collection first. To delete a backup, confirm permanent deletion separately. This deletes that one snapshot, not the current archive. Retention preview counts older records without changing any data.

If Storage reports incorrect Chicago boundaries, select that date and the affected period under **Archive integrity**. Check it before confirming a repair. Repair fixes saved membership links without deleting artwork. A corrected receipt with unverified coverage remains partial until collection proves it. If the SQLite file itself is damaged, restore a verified backup. Safe Mode allows checks but not repair.

### Import a v3 archive

On the local installation, add `--legacy-archive <snapshot.sqlite3>` to the usual Discovery startup command. Select a separate finalized SQLite export. A live WAL database can be read only with its existing WAL and shared-memory files. Do not copy just the main file of a running installation. Follow the usual OAuth sign-in.

Open Storage from the account menu and select **Preview selected archive**. Check the verified Chicago periods and whether the importer can reuse the old membership index. **Import archive metadata** stages the saved records and shows counts after publication. Stop before publication leaves the destination unchanged. Existing v4 artwork and complete receipts are preserved. Repeating the same source does not add rows again. The source is never repaired in place.

The transfer includes supported artwork metadata and verified coverage, not settings, account credentials, local media, reactions under your account, or other private profile data. Ratings still apply when Daily Gallery displays imported records. The importer is not available over a LAN or public listener. See [ADR-0026](../decisions/ADR-0026-legacy-archive-import.md).
