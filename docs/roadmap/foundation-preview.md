# Foundation Preview readiness

Status: in progress. The current checkpoint is not a readiness declaration.

The review candidate must run as the actual built application. Keep test transports and synthetic identities outside the release runtime. Do not use hosted Supabase or production data for this milestone while hosted acceptance remains deferred.

| Gate | Required evidence | Current disposition |
| --- | --- | --- |
| Architecture | Core owns authority and persistence. Shared SDK owns artwork/interaction primitives. Installed modules declare independent capabilities. Static negative controls and real runtime isolation tests pass. | Local architecture evidence in the layer map. Review remaining provider additions against it. |
| Shell | Icon launcher, dynamic active tabs, account avatar and menu, no redundant routes in the primary tab row, full-width gallery. Desktop and tablet at both themes. | Implemented. Provider avatar protocol and delivery are exercised by the OAuth test with isolated transport. Not live-account verified here. |
| Behavioral parity | Every applicable row in the parity register has disposition and reproducible evidence. Independent local behavior is implemented and verified even if a hosted test is deferred. | Open. Follow the register rather than the count of implemented modules. |
| Security | No production auth bypass, module boundary and scope negatives, media revalidation, exactly scoped storage/history, account revocation behavior. | Regression evidence exists, but independent review has not happened. |
| Functional review | Reproducible install, start, empty/failure/normal flows, desktop/tablet browser, expected telemetry and network, reviewable screenshots. | Partial. Preview is not yet ready for independent acceptance. No remote publication. |

## Checkpoints and review artifacts

The shell uses the four-square launcher. Workspace is retained as a useful empty landing page but no longer occupies a tab. Field Notes appears in the account dropdown only when enabled. App Manager remains the single route for app/package management. Core account avatar resolution uses the authenticated owner's creator profile, allows only the existing Civitai image CDN, and serves a bounded local image without exposing the provider URL or attaching the bearer token to the image request. A missing, externally hosted or failed picture keeps the fallback.

The shared artwork viewer now traverses the same creator carousel as the card. Daily Gallery can wrap, use keyboard arrows, and return focus to the open card. A late response cannot alter the card after the detail dialog closes. The position control permits exact selection for larger creator collections without rendering thousands of buttons. Artwork, played media and metadata still go through existing core policy and permissions.

Playwright's Daily Gallery scenarios retrieve the production-build index, scripts and stylesheet and compare their bytes with the artifacts served by the production entry point. They assert theme colors, launcher placement, and responsive bounds. Captures are under `artifacts/foundation/visual`, with gallery and menu at 1440 × 900 and 768 × 1024 in both themes. Captures deliberately use synthetic artwork and no real account. The OAuth suite separately exercises provider-shaped avatar data and the protected media route.

Run `uv run --locked python -m pytest -q tests/e2e/test_daily_gallery.py` to recapture. On the same browser/OS rendering setup, run `uv run --locked python scripts/preview_visuals.py check` against the separately recorded local reference. The check reports changed shots and does not update the reference. Inspect changes before intentionally recording a new local reference with `record`. PNGs and personal evidence are never added to Git. Exact bytes are local comparison evidence and can also change with font and browser rendering.

Next local batch: legacy creator enrichment and the shared first-paint account/card controls. Then verify inline follow/reaction, collections/artist actions and preview recovery against isolated provider fixtures. The detailed parity register holds acceptance criteria and remaining gaps. Hosted testing is still deferred, not a blocker for this batch.
