# Civitai Discovery

An unofficial, single-user Civitai companion. This is a clean 4.0 development effort and is not affiliated with or endorsed by Civitai.

The development build includes the workspace, settings, diagnostics, Safe Mode, SQLite storage, a package manager, and independent Daily Gallery, Time Machine, My Profile and Community packages at different stages of verification. Civitai OAuth has been verified in the actual 4.0 browser. A first-time workspace still requires verified Discovery enrollment. Live Development Supabase testing is paused and Community server-side acceptance remains open. The local archive importer is limited to saved metadata and verified coverage. Broader migration and end-user distribution are still open.

See the [functional audit](docs/roadmap/functional-audit.md), [phase ledger](docs/roadmap/phase-ledger.md), [local development](CONTRIBUTING.md), [identity setup](docs/operations/identity.md), and [local storage](docs/operations/storage.md).

See [local core releases and updates](docs/operations/core-updates.md) to build and verify two Windows packages, exercise rollback, and launch a verified local installation without publishing it.

On Windows, install the wheel with its `windows-tray` extra and launch with `discovery --windows-tray` to add Open and Exit to the notification area. This is optional and available only on the loopback listener. For source development, use `uv run --locked --extra windows-tray discovery --windows-tray`. After building and installing the wheel into a disposable virtual environment, run `scripts/verify_native_tray.py` with that environment's Python to exercise the actual notification backend. Signed-in local users can also close the app through Settings. Closing stops the current installation and does not save settings drafts.
