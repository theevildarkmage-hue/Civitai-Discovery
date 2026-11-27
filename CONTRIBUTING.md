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

To see the real workspace without hosted dependencies, run `uv run --locked python tests/demo_workspace.py --headed`. This test-only command starts a disposable loopback instance and completes protocol-level synthetic sign-in and enrollment in its own Chromium window. It never reads production data or sends fixture traffic upstream. The window stays open until closed. Omit `--headed` for an automated demonstration or add `--tablet` for the 768×1024 audit viewport. The ordinary `discovery` command cannot load these fixtures.

For an authorized v3 design comparison, pass `--legacy-db <v3-history.sqlite3> --legacy-day YYYY-MM-DD`. This reads metadata for exactly one Chicago day into a separate test archive. Add `--legacy-media` only when anonymous public PG/PG-13 previews are wanted. It still never uses the real account or Supabase. Keep the database path, imported metadata and screenshots local and out of Git.

Set an explicit repository-local pseudonymous name and GitHub noreply-form address, and enable hooks with `git config --local core.hooksPath .githooks`. The staged guard requires both effective Git identities to match that local identity. The commit-message hook checks text before it enters history, and the pre-push hook scans local Git history. Do not put identifiers in test fixtures or arguments. Keep raw Playwright images, state, database fixtures and logs under ignored artifacts/. Test service outages with local fixtures only. For the initial publication boundary and final review evidence, see the [pre-GitHub audit](docs/audits/PRE_GITHUB_AUDIT.md).

### Set up a private identity denylist on Windows

From PowerShell at the repository root, open the local file in an editor:

```powershell
$denylistPath = git rev-parse --git-path info/discovery-private-denylist.txt
New-Item -ItemType Directory -Force (Split-Path -Parent $denylistPath) | Out-Null
notepad $denylistPath
```

In the editor, enter one distinctive item per line, such as a full personal name, personal email, private alias or private path fragment. Save as UTF-8. Do not paste the values into chat, shell commands, test fixtures, or Git-tracked files. The guard loads this file automatically, including in a fresh shell. A maintainer checkout can require the file so a missing or empty list fails closed:

```powershell
git config --local discovery.requirePrivateDenylist true
uv run --locked python scripts/guard.py
uv run --locked python scripts/guard.py --history
```

The guard reports findings by category, not by value. Keep the denylist in Git's local metadata, not in a branch. `DISCOVERY_PRIVATE_DENYLIST` can add another local Git metadata file for a temporary check, but cannot override the primary file.

CI is declared for Windows and Linux. Hosting branch protection is not configured in the local-only repository. If hosted later with authorization, require the matrix checks and forbid direct integration unless approved. CI must not be given production credentials.
