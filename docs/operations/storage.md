# Local storage and collection

The core stores authorized listing metadata in archive.sqlite inside the installation data directory. Artwork files are not downloaded to the archive. Keep the data directory on a local filesystem suitable for SQLite WAL. The owner account remains bound to the installation.

Set Collection interval in Settings to 12 or 24 hours. With verified Civitai authorization, the server sweeps recent finished Chicago half-days even when optional apps are off. Use Storage → Collect or resume to retry unfinished periods, or enter a finished day for backfill. Page limits and listing availability mean an older date can remain incomplete after collection. Pause preserves checkpointed data.

Storage → Create backup makes a verified local SQLite snapshot. There are no scheduled backups or automatic deletion. A backup does not contain credentials, browser sessions, or the separate settings document. To restore, select a local backup and explicitly confirm replacement. Pause collection first. To delete a backup, confirm permanent deletion separately. This deletes that one snapshot, not the current archive. Retention preview counts older records without changing any data.
