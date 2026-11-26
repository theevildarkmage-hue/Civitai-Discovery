# Installing and reviewing apps

In App Manager, expand Manage packages and reviewed releases. Upload a prebuilt .cadapp or paste its exact public GitHub release asset URL. Enter the publisher's SHA-256 separately. After validation, inspect the requested permissions and enable the app. A store-listed package is only reviewed if the catalog independently verified that exact version and digest. Uninstall keeps module preferences unless you explicitly delete the retained namespace.

Authors build with `uv run --locked python scripts/build_app_package.py path/to/app.json path/to/package.cadapp`. Package installation does not require Node, Python or a build tool on the user's machine.

The owner can accept review submissions by Civitai DM. Ask for the source commit, release URL, SHA-256, requested permissions and test steps. Review and approve the exact package, not the repository or mutable tag. Use a disposable test profile. Do not submit production data or credentials. No DM, publication, account change or hosted deployment was performed by this phase.

Sign a versioned reviewed catalog offline using `uv run --locked python scripts/sign_app_catalog.py catalog-document.json protected-signing-key.bin signed-catalog.json`. Keep the raw private key outside the repo and give the app only the 32-byte public key. Catalog documents include issue and expiry timestamps, release rows and cumulative security revocations. Use a new output path each time. For local testing pass `--app-catalog <envelope> --app-catalog-key <public-key>`. An authorized future hosted test can configure the separately supplied read-only Supabase function and `--app-catalog-url` instead. No catalog source is configured by default.

The client uses conditional fetches with a four-hour interval. The function returns a signed static envelope, not per-user catalog copies, and accepts neither installation telemetry nor writes. Use the same public key and persisted verified receipt on restarts to retain local revocation knowledge. An unavailable catalog does not prevent independent install. Suspected compromised versions should be revoked by digest, not simply withdrawn.
