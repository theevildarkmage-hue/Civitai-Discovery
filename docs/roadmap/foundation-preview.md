# Foundation Preview readiness

Status: in progress. The current checkpoint is not a readiness declaration.

## Persistent goal

Finish with all 81 currently unblocked parity rows passed and zero partial, failed, or unimplemented rows. Hosted Supabase is the one approved deferral. Complete the regression, architecture, security, and browser gates before declaring the Preview ready. A passing batch is a local checkpoint, not completion.

Use the [parity register](../V3_FEATURE_PARITY.md) as the remaining work list. Close shared metadata and artwork capabilities first, then complete the module workflows and operational acceptance. Keep the current continuation point at the bottom of this page and update the generated counts after each disposition change.

The review candidate must run as the actual built application. Keep test transports and synthetic identities outside the release runtime. Do not use hosted Supabase or production data for this milestone while hosted acceptance remains deferred.

| Gate | Required evidence | Current disposition |
| --- | --- | --- |
| Architecture | Core owns authority and persistence. Shared SDK owns artwork/interaction primitives. Installed modules declare independent capabilities. Static negative controls and real runtime isolation tests pass. | Local architecture evidence in the layer map. Review remaining provider additions against it. |
| Shell | Icon launcher, dynamic active tabs, account avatar and menu, no redundant routes in the primary tab row, full-width gallery. Desktop and tablet at both themes. | Implemented. Provider avatar protocol and delivery are exercised by the OAuth test with isolated transport. Not live-account verified here. |
| Behavioral parity | Every applicable row in the parity register has disposition and reproducible evidence. Independent local behavior is implemented and verified even if a hosted test is deferred. | Open. Follow the register rather than the count of implemented modules. |
| Security | No production auth bypass, module boundary and scope negatives, media revalidation, exactly scoped storage/history, account revocation behavior. | Regression evidence exists, but independent review has not happened. |
| Functional review | Reproducible install, start, empty/failure/normal flows, desktop/tablet browser, expected telemetry and network, reviewable screenshots. | Partial. Preview is not yet ready for independent acceptance. No remote publication. |

## Checkpoints and review artifacts

### Parity progress

Counts are for whole requirements, not passing test cases or implemented subfeatures. Passed includes an accepted supersession where noted in the register. Failed means a known acceptance failure, not missing evidence. Blocked means an external dependency prevents acceptance. Partially functioning rows remain partial even after their scoped tests pass. Update the register and run `uv run --locked python scripts/parity_progress.py --write` together.

<!-- parity-progress:start -->
| Parity disposition | Requirements |
| --- | ---: |
| Passed | 9 |
| Partial | 68 |
| Failed | 0 |
| Blocked | 1 |
| Not implemented | 4 |
| **Total** | **82** |
<!-- parity-progress:end -->

The shell uses the four-square launcher. Workspace is retained as a useful empty landing page but no longer occupies a tab. Field Notes appears in the account dropdown only when enabled. App Manager remains the single route for app/package management. Core account avatar resolution uses the authenticated owner's creator profile, allows only the existing Civitai image CDN, and serves a bounded local image without exposing the provider URL or attaching the bearer token to the image request. A missing, externally hosted or failed picture keeps the fallback.

The shared artwork viewer now traverses the same creator carousel as the card. Daily Gallery can wrap, use keyboard arrows, and return focus to the open card. A late response cannot alter the card after the detail dialog closes. The position control permits exact selection for larger creator collections without rendering thousands of buttons. Artwork, played media and metadata still go through existing core policy and permissions.

Playwright's Daily Gallery scenarios retrieve the production-build index, scripts and stylesheet and compare their bytes with the artifacts served by the production entry point. They assert theme colors, launcher placement, and responsive bounds. Captures are under `artifacts/foundation/visual`, with gallery and menu at 1440 × 900 and 768 × 1024 in both themes. Captures deliberately use synthetic artwork and no real account. The OAuth suite separately exercises provider-shaped avatar data and the protected media route.

Run `uv run --locked python -m pytest -q tests/e2e/test_daily_gallery.py` to recapture. On the same browser/OS rendering setup, run `uv run --locked python scripts/preview_visuals.py check` against the separately recorded local reference. The check reports changed shots and does not update the reference. Inspect changes before intentionally recording a new local reference with `record`. PNGs and personal evidence are never added to Git. Exact bytes are local comparison evidence and can also change with font and browser rendering.

The screenshot test uses Chromium's software compositor for stable capture. The tablet review traced intermittent pixel differences to the launcher and active tab borders and text. No other region changed. The baseline still compares every image byte, and two clean recaptures matched all eight screenshots with no DOM, stylesheet or interaction changes.

The account-actions batch mounts the same reaction/follow component inside the Daily Gallery card and the detail viewer. Opening the card panel reads fresh state without initiating a write. Follow and reaction updates remain explicit, and the uncertainty path offers a fresh read without replay. A drawer closes when the artwork changes. Browser evidence under `artifacts/p7/gallery-actions` covers the same confirmed state in both locations. Provider calls remain synthetic in this verification.

Daily Gallery now groups the initial creator and reaction reads for each page. Core validates each target, binds the request to the viewer and installed app, and uses fixed, bounded provider calls. The SDK renders the follower count and protected avatar with initials fallback. It preserves a newer explicit reaction state over an older grouped reply and requests the selected work's state when the carousel moves. The count unit cases include both TTL boundaries, a Unicode alias, stale fallback and a valid decrease to zero. Browser screenshots under `artifacts/foundation/card-metadata` compare the pinned v3 and v4 shells using the same 12 displayed representatives, preview and avatar bytes, follower count, and selected Heart. The comparison still shows legacy direct action buttons and per-work totals that v4 has not equaled. This is fixture evidence, not a live Civitai account check.

Core now persists one owner-scoped follower observation per verified creator. Daily Gallery, Time Machine, and recommendation preparation reuse it. Name-only observations cannot renew counts, older responses cannot replace newer counts, and a stale display is explicitly labeled cached. Newly prepared Emerging results still require a fresh count under R07. Recommendation preparation stays pinned after publication. Browser captures compare the same authorized artwork, avatar, follower count, and reaction selection across Daily and Time Machine.

Prepared recommendations carry v3-style labels and reasons for the actual representative work. Core computes them from known evidence, not from the selected view name. The SDK does not show that representative's evidence on a different carousel work. Browser captures are under `artifacts/p7/recommendations`. The categorized labels do not close the frozen v3 corpus or model/ranking rows.

Daily Gallery and Time Machine persist their viewed-artwork presentation choice independently. Only the display enum is stored in the browser. Core remains the owner of viewing history and its permission checks.

Daily Gallery remembers its browsing position when leaving the tab. The primary tab row stays reachable while browsing. Returning reads the current gallery through core again and restores the offset only when the approved date, filters, result order and generation still match. A different date or order resets the scroll. Neither the restored position nor the tab switch marks artwork viewed. Tablet evidence is under `artifacts/p7/gallery-history`. Time Machine tab and browser restart parity remain open.

Canonical Civitai photo covers can now recover from a missing, invalid, or browser-undecodable generated preview with one attempt at the stored original. Core checks the current session and media eligibility again before that attempt and before delivery. Both upstream reads stay within the existing cover budget. A same-origin response marker identifies only a generated preview that core actually delivered. The SDK uses it to avoid retrying an original that core has already attempted. Temporary failure keeps the artwork in the gallery. The SDK's explicit Retry preview control retries only the selected artwork and returns keyboard focus to it on success. See `artifacts/foundation/cover-recovery` for desktop and tablet failure and recovery captures.

Confirmed CDN absence now skips eligible carousel and history items without hiding a healthy replacement for an old source. Daily Gallery removes a fully exhausted creator, keeps the current scope and offers retry for temporary failures. Time Machine reprojects the current walk or historical creator without moving its durable cursor. Its first playable video remains available. The shared detail viewer ignores a late missing response for a work the viewer has already left. See `artifacts/foundation/unavailable-artwork/comparison-1440.png`, `comparison-768.png`, and the C09 register entry. Both apps ran equivalent failure scenarios on their isolated fixture datasets, not a live account.

Daily Gallery now has working Add image to collection and Hide this artist workflows with isolated Civitai fixtures. The real browser exercised separate module approval and OAuth grants, empty and read-only lists, cancellation, a carousel move before selection, and an uncertain save without replay. The hide flow separately verified creator identity, requires explicit confirmation, persists only Civitai-confirmed Hidden Users and reprojects the gallery. See `artifacts/foundation/collections` and `artifacts/foundation/artist-hiding` for desktop-dark and tablet-light captures. Daily Gallery 0.7.0 asks for new permissions. Installing the updated package requires the existing App Manager approval flow.

Time Machine and Community now use the same menu. Time Machine saves the selected historical work and removes the confirmed hidden creator from its own walk and Daily Gallery. Community rejects actions for a card on a past page, and its current feed is reprojected after confirmation. Browser captures of the same shared menu are in `artifacts/p7/time-machine` and `artifacts/p7/community`. Both modules' 0.2.0 packages request explicit approval for their new actions.

## Continuation point

Continue C02 and C15 by inspecting the pinned v3 `static/ui/cards.js`, `discovery/followers.py`, and `tests/carousel_reaction_state.py`. Use Community's current policy-checked presentation receipt to extend the existing core card metadata and avatar broker. Do not add a second creator or reaction projection in Community. Use the shared SDK and grouped adapter already exercised in Daily Gallery and Time Machine. Add a browser case for the same Community creator showing both an approved avatar and follower count, bounded first-paint reaction reads, and denial after changing the page, filters or owner. C15 also needs the held-response account-switch regression. Hosted Supabase testing remains deferred and does not block these local workflows.
