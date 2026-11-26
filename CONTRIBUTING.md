# Local development

Use the versions in .python-version and .node-version and uv 0.11.28. On a clean checkout:

```sh
uv sync --locked
npm ci --ignore-scripts
uv run --locked playwright install chromium
uv run --locked python scripts/verify.py
uv build --no-sources
uv run --locked discovery
```

Open the loopback URL printed at startup. Linux browser hosts may need `uv run --locked playwright install --with-deps chromium`. PowerShell users can run `npm.cmd` if script execution is restricted.

Set repository-local pseudonymous name and GitHub noreply-form address, enable hooks with `git config --local core.hooksPath .githooks`, and optionally point `DISCOVERY_PRIVATE_DENYLIST` at a UTF-8 one-entry-per-line local file under .git or outside the checkout. Do not put identifiers in test fixtures or arguments. Keep raw Playwright images, database fixtures and logs under ignored artifacts/. Test handling of service outages with local fixtures only.

CI is declared for Windows and Linux. Hosting branch protection is not configured in the local-only repository. If hosted later with authorization, require the matrix checks and forbid direct integration unless approved. CI must not be given production credentials.
