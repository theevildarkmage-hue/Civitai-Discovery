# Civitai Discovery 4.0 Foundation Preview

**Active development. Not yet approved for public release.** Foundation Preview is a local review milestone, not a stable release or a production deployment. Civitai Discovery is an unofficial, single-user companion and is not affiliated with or endorsed by Civitai.

The development build includes the workspace, settings, diagnostics, Safe Mode, SQLite storage, and a package manager. Daily Gallery, Time Machine, My Profile and Community are built-in workflows enabled by declarative module packages. These packages cannot add executable code or new runtime capabilities. A broader independent extension architecture is not part of this preview. Civitai OAuth has been verified in the actual 4.0 browser. A first-time workspace still requires verified Discovery enrollment. Live Development Supabase testing is paused and Community server-side acceptance remains open. The local migration tools can import saved v3 archive metadata and selected settings, reliable creator visits and eligible owner-scoped caches. They do not import credentials or recreate live provider authority. End-user distribution remains open.

See the [functional audit](docs/roadmap/functional-audit.md), [phase ledger](docs/roadmap/phase-ledger.md), [local development](CONTRIBUTING.md), [identity setup](docs/operations/identity.md), and [local storage](docs/operations/storage.md).

See the [Foundation Preview readiness tracker](docs/roadmap/foundation-preview.md) for current acceptance, the [independent-review handoff](docs/roadmap/foundation-preview-handoff.md) for evidence and reproducible review steps, and the [pre-GitHub audit](docs/audits/PRE_GITHUB_AUDIT.md) for security and publication boundaries.

New v4 code is licensed under [MIT](LICENSE). The v3 MIT notice is retained for inherited material. See [third-party notices](THIRD_PARTY_NOTICES.md) for attribution and separate terms. This source preview is not a native or stable release. Hosted Supabase acceptance, public native distribution, and stable release approval remain open.

See [local core releases and updates](docs/operations/core-updates.md) to build and verify two Windows packages, exercise rollback, and launch a verified local installation without publishing it.

On Windows, install the wheel with its `windows-tray` extra and launch with `discovery --windows-tray` to add Open and Exit to the notification area. This is optional and available only on the loopback listener. For source development, use `uv run --locked --extra windows-tray discovery --windows-tray`. After building and installing the wheel into a disposable virtual environment, run `scripts/verify_native_tray.py` with that environment's Python to exercise the actual notification backend. Signed-in local users can also close the app through Settings. Closing stops the current installation and does not save settings drafts.
