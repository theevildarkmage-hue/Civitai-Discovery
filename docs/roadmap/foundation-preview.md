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
| Passed | 19 |
| Partial | 59 |
| Failed | 0 |
| Blocked | 1 |
| Not implemented | 3 |
| **Total** | **82** |
<!-- parity-progress:end -->

The shell uses the four-square launcher. Workspace is retained as a useful empty landing page but no longer occupies a tab. Field Notes appears in the account dropdown only when enabled. App Manager remains the single route for app/package management. Core account avatar resolution uses the authenticated owner's creator profile, allows only the existing Civitai image CDN, and serves a bounded local image without exposing the provider URL or attaching the bearer token to the image request. A missing, externally hosted or failed picture keeps the fallback.

The shared artwork viewer now traverses the same creator carousel as the card. Daily Gallery can wrap, use keyboard arrows, and return focus to the open card. A late response cannot alter the card after the detail dialog closes. The position control permits exact selection for larger creator collections without rendering thousands of buttons. Artwork, played media and metadata still go through existing core policy and permissions.

Playwright's Daily Gallery scenarios retrieve the production-build index, scripts and stylesheet and compare their bytes with the artifacts served by the production entry point. They assert theme colors, launcher placement, and responsive bounds. Captures are under `artifacts/foundation/visual`, with gallery and menu at 1440 × 900 and 768 × 1024 in both themes. Captures deliberately use synthetic artwork and no real account. The OAuth suite separately exercises provider-shaped avatar data and the protected media route.

Run `uv run --locked python -m pytest -q tests/e2e/test_daily_gallery.py` to recapture. On the same browser/OS rendering setup, run `uv run --locked python scripts/preview_visuals.py check` against the separately recorded local reference. The check reports changed shots and does not update the reference. Inspect changes before intentionally recording a new local reference with `record`. PNGs and personal evidence are never added to Git. Exact bytes are local comparison evidence and can also change with font and browser rendering.

The screenshot test uses Chromium's software compositor for stable capture. The tablet review traced intermittent pixel differences to the launcher and active tab borders and text. No other region changed. The baseline still compares every image byte, and two clean recaptures matched all eight screenshots with no DOM, stylesheet or interaction changes.

The account-actions batch mounts the same reaction/follow component inside the Daily Gallery card and the detail viewer. Opening the card panel reads fresh state without initiating a write. Follow and reaction updates remain explicit, and the uncertainty path offers a fresh read without replay. A drawer closes when the artwork changes. Browser evidence under `artifacts/p7/gallery-actions` covers the same confirmed state in both locations. Provider calls remain synthetic in this verification.

Daily Gallery now groups the initial creator and reaction reads for each page. Core validates each target, binds the request to the viewer and installed app, and uses fixed, bounded provider calls. The SDK renders the follower count and protected avatar with initials fallback. It preserves a newer explicit reaction state over an older grouped reply and requests the selected work's state when the carousel moves. The count unit cases include both TTL boundaries, a Unicode alias, stale fallback and a valid decrease to zero. Browser screenshots under `artifacts/foundation/card-metadata` compare the pinned v3 and v4 shells using the same 12 displayed representatives, preview and avatar bytes, follower count, and selected Heart. The initial comparison predates the direct reactions and follow controls described below. This is fixture evidence, not a live Civitai account check.

Core now persists one owner-scoped follower observation per verified creator. Daily Gallery, Time Machine, and recommendation preparation reuse it. Name-only observations cannot renew counts, older responses cannot replace newer counts, and a stale display is explicitly labeled cached. Newly prepared Emerging results still require a fresh count under R07. Recommendation preparation stays pinned after publication. Browser captures compare the same authorized artwork, avatar, follower count, and reaction selection across Daily and Time Machine.

Prepared recommendations carry v3-style labels and reasons for the actual representative work. Core computes them from known evidence, not from the selected view name. The SDK does not show that representative's evidence on a different carousel work. Browser captures are under `artifacts/p7/recommendations`. The categorized labels do not close the frozen v3 corpus or model/ranking rows.

Daily Gallery and Time Machine persist their viewed-artwork presentation choice independently. Only the display enum is stored in the browser. Core remains the owner of viewing history and its permission checks.

Daily Gallery remembers its browsing position when leaving the tab. The primary tab row stays reachable while browsing. Returning reads the current gallery through core again and restores the offset only when the approved date, filters, result order and generation still match. A different date or order resets the scroll. Neither the restored position nor the tab switch marks artwork viewed. Tablet evidence is under `artifacts/p7/gallery-history`. Time Machine tab and browser restart parity remain open.

Canonical Civitai photo covers can now recover from a missing, invalid, or browser-undecodable generated preview with one attempt at the stored original. Core checks the current session and media eligibility again before that attempt and before delivery. Both upstream reads stay within the existing cover budget. A same-origin response marker identifies only a generated preview that core actually delivered. The SDK uses it to avoid retrying an original that core has already attempted. Temporary failure keeps the artwork in the gallery. The SDK's explicit Retry preview control retries only the selected artwork and returns keyboard focus to it on success. See `artifacts/foundation/cover-recovery` for desktop and tablet failure and recovery captures.

Confirmed CDN absence now skips eligible carousel and history items without hiding a healthy replacement for an old source. Daily Gallery removes a fully exhausted creator, keeps the current scope and offers retry for temporary failures. Time Machine reprojects the current walk or historical creator without moving its durable cursor. Its first playable video remains available. The shared detail viewer ignores a late missing response for a work the viewer has already left. See `artifacts/foundation/unavailable-artwork/comparison-1440.png`, `comparison-768.png`, and the C09 register entry. Both apps ran equivalent failure scenarios on their isolated fixture datasets, not a live account.

Daily Gallery now has working Add image to collection and Hide this artist workflows with isolated Civitai fixtures. The real browser exercised separate module approval and OAuth grants, empty and read-only lists, cancellation, a carousel move before selection, and an uncertain save without replay. The hide flow separately verified creator identity, requires explicit confirmation, persists only Civitai-confirmed Hidden Users and reprojects the gallery. See `artifacts/foundation/collections` and `artifacts/foundation/artist-hiding` for desktop-dark and tablet-light captures. Daily Gallery 0.7.0 asks for new permissions. Installing the updated package requires the existing App Manager approval flow.

Time Machine and Community now use the same menu. Time Machine saves the selected historical work and removes the confirmed hidden creator from its own walk and Daily Gallery. Community rejects actions for a card on a past page, and its current feed is reprojected after confirmation. Browser captures of the same shared menu are in `artifacts/p7/time-machine` and `artifacts/p7/community`. Both modules' 0.2.0 packages request explicit approval for their new actions.

Community now shows brokered avatars, follower counts and grouped first-paint reaction state through the shared SDK. The personal-state projection uses Community 0.3.0's separate read-only permission. A held reply for an earlier fixture owner is denied by core after the account changes. Browser captures are in `artifacts/p7/community/creator-decoration-*.png` and `artifacts/foundation/card-metadata/owner-transition-*.png`.

The shared carousel now uses wider progress controls on touch-capable browsers and retains exact seeking for points not shown as markers. The browser replay sent touch pointer events to a 33-work card in both tablet themes and verified the outgoing artwork ID. Compared the inspected captures in `artifacts/p7/daily-gallery/touch-exact-*.png`. No physical tablet was used.

The shared card displays localized, absolute dates. Daily Gallery uses the chosen Chicago archive day as v3 did. Time Machine uses the exact archived work date, and Community uses a validated creation date with an official publication date fallback. Neither date display changes any stored chronology. Desktop and tablet before/after comparisons are in `artifacts/foundation/card-dates`.

The shared detail viewer now reads the selected work's dimensions, model, reaction total, tags, prompt and available generation/resource labels on demand. Core authorizes the work against the open module and denies details when current provider evidence excludes the work. The viewer then removes the current preview and its links. Browser fixtures cover all three surfaces, a copied prompt, temporary failure, a late response after navigation, and an independently scrolling long detail panel. The local desktop-dark and tablet-light captures are under `artifacts/foundation/artwork-facts`. Provider data and clipboard text are synthetic.

The detail broker now reuses fresh owner- and rule-scoped tag evidence without renewing its timestamp. It checks the verified creator and current rating before an optional provider tag read, then revalidates the scope before saving or showing the result. Missing or malformed tags remain unavailable rather than becoming an empty list. The same responsive browser replay verifies persisted evidence, no redundant tag read, no tag request for a newly restricted work, a real empty tag list, and a validated creation timestamp.

The shared inline video lane plays eligible Daily Gallery, Time Machine and Community cards. A canonical video can show an authorized still before it decodes. Browser checks cover the 50% artwork threshold, sticky navigation resize, reduced motion, an explicit pause, releasing a player when details or another tab open, and native playback when the optional still is missing. The compact Community play control stays clear of creator credit and the artist menu. The local captures are under `artifacts/foundation/video-visibility`, `artifacts/p7/community`, and `artifacts/foundation/unavailable-artwork`. The latest v3 visibility and recovery replays are under `artifacts/foundation/v3-video-reference`. This verifies local playback, not availability of arbitrary live CDN assets.

Inline and detail playback now use one recovery controller. The browser advances real media, holds the next range of a partly decoded synthetic clip, and verifies that the replacement resumes near the stall point with the same speed, volume and mute. It also exhausts the inline retry budget and confirms an explicit retry can still play. Inspect the local desktop-dark and tablet-light loading, retry and resumed captures under `artifacts/foundation/video-recovery`. The test uses virtual time for watchdog/backoff waits, not synthetic player errors or a separate media widget.

Direct Like, Heart, Laugh and Cry controls now act on the current authorized artwork in Daily Gallery, Time Machine and Community. The same SDK strip paints grouped initial state and current-work totals. A provider-confirmed change preserves its totals and selection even when older hydration arrives later. If the write result is uncertain, a fresh state read is required and the app does not repeat the write. Community 0.4.0 requires its new explicit reaction-write grant and still has no follow grant. Desktop and tablet captures are under `artifacts/foundation/card-metadata`, `artifacts/p7/time-machine` and `artifacts/p7/community`.

Daily Gallery, Time Machine and Community now display a primary follow control only after core has confirmed the current creator's follow status. Community 0.5.0 asks for distinct follow read and write grants. Its reaction control cannot use either grant implicitly. The same SDK control in My Profile validates the creator against that module's own eligible snapshot. The browser verified delayed group state, unavailable status without losing reactions, fresh confirmation, and uncertainty recovery with an explicit read that cannot replay a mutation. Review the responsive `confirmed-follow-*.png` captures in the card-metadata, Time Machine and Community directories, and `artifacts/p7/my-profile/profile-*.png`. All writes in these replays use isolated test transports.

Verified rating changes now flow through the shared content policy before details, cards or media can reopen a newly excluded artwork. The open viewer retains the explanation and removes obsolete preview, links and actions. Daily selects an eligible same-creator replacement without passing the former work as a navigation anchor, keeps neighboring DOM and preserves scroll. Time Machine and Community remove the single work and keep navigation available without creating a viewing record, cursor change or report. The responsive screenshots in `artifacts/foundation/artwork-facts`, `artifacts/p7/time-machine` and `artifacts/p7/community` show the approved tag badges, in-place replacement and excluded viewer. Four pinned v3 cases and the v4 browser and content policy replays cover this checkpoint.

## Continuation point

Continue D12 with the v3 persisted detail-video sound preference. Inspect pinned `static/app.js`, `static/ui/preferences.js` and `static/ui/video.js` before editing. The shared SDK should keep inline autoplay muted and apply the independent preference to real native detail playback, including startup and browser restart. The keyboard and responsive controls are C12. After that, prioritize D07 listing-provided media hints, and then M10/C13 Community carousel grouping and exact per-work attribution/actions. Do not widen Community authority beyond the items currently presented by the approved feed. Hosted Supabase remains deferred.
