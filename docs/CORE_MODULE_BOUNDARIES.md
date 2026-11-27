# Core, SDK, and feature-module boundaries

The platform has three ownership layers. The browser shell is the trusted delivery and composition host, not a fourth feature layer. It mounts SDK blocks, translates callbacks into authenticated capability calls, and owns workspace navigation and lifecycle. Third-party and official packages use the same validated, declarative manifests. Installed packages do not ship arbitrary trusted JavaScript or Python.

| Layer | Owns | Does not own |
| --- | --- | --- |
| **Core platform** | Identity, vault, authorization, consent, content policy, network and request budgets, media relay, shared metadata, viewing history, domain data services, package verification and recovery. Determines which targets each capability can see or mutate. | Module UI, DOM rendering, module-to-module access, module-specific presentation choices. |
| **Shared SDK and components** | Reusable UI and typed public block declarations. Artwork card/deck, creator carousels, single-work presentation, video/image lifecycle, detail media, account action controls, viewing observer and show/dim/hide presentation. | Provider access, owner identity selection, permission grants, global eligibility, storage schema or raw owner activity. All operations are injected by the trusted host. |
| **Independent feature modules** | Versioned manifest, display intent, activated block types, permission requests and feature workflow. Daily Gallery uses creator carousels. Time Machine uses chronological single works. Community uses single artwork with attribution until grouping parity is implemented. | A card or media renderer of its own, importing another module, account credentials, archive files or provider endpoints. |

Allowed dependency direction in source is module → public SDK/contracts, SDK → contracts, and core → contracts. The host imports SDK to mount blocks and calls core only through its browser API. Core permission checks, rather than SDK checks or an import regex, provide the actual runtime security boundary. The public declaration entry remains `packages/sdk/v1.d.ts`; reusable host-rendered components live under `packages/sdk/src`. Shared device-local services remain available without optional modules installed.

## Shared artwork contract

- `renderArtworkCard` receives typed artwork, optional stats/recommendation/creator information, and callbacks for media, navigation and detail opening. The creator presentation accepts a scoped carousel callback. The single-work presentation does not get one and does not invent an artwork count or reaction total.
- `ArtworkDeck` owns the single active inline player, visibility and dwell decisions, reduced-motion behavior and teardown. Daily Gallery, Time Machine and Community configure it through the SDK. The trusted shell supplies its sticky navigation element and same-origin media paths only. Core derives optional video stills from eligible canonical sources, uses the bounded image lane, and rechecks authority after transport. A missing still never makes a video ineligible. Community photos remain click-to-load in this checkpoint.
- The shared artwork detail controller calls the existing SDK carousel instead of maintaining another artwork index. Asynchronous selection is authorized by core and invalidated if its viewer closes. Core owns the authenticated shell avatar route, binds it to the viewer and streams only bounded first-party photo bytes.
- `artwork-detail.ts` and `artwork-media.ts` mount shared detail photo/video elements, handle missing previews and release their sources. The trusted host supplies the authorized media address and mutation callbacks. `account-actions.ts` supplies shared reaction/follow status, focus, failure feedback and explicit actions. It does not fetch directly or retry a failed mutation automatically.
- Core resolves bounded artwork facts on demand for a checked Daily window, Time Machine followed walk, or current Community presentation. It rebinds viewer and installed approval after provider reads, verifies the returned artwork and creator, and checks current content controls before projecting data. The shared `artwork-facts.ts` renders the same details, scoped links, prompt copying and retry on each surface. It releases the current preview on a verified content exclusion and ignores responses after a change or close.
- Core owns the short-lived observation of a definitively missing media source. The SDK uses the same-origin result to retry or advance without persisting negative availability or inventing eligibility. Gallery and history hosts reproject their own scopes through core. An automatic skip never becomes a viewing-history write.
- Daily Gallery can supply that same account-action capability to the shared card renderer without a parallel set of network operators or controls. Showing the inline panel is an explicit status read, not authorization for a write. Moving artwork discards the old panel and suppresses detached responses.
- Card enrichment is owned by core. Daily Gallery and Time Machine request scoped group decoration through the same trusted adapter. Core binds Daily's archive window or Time Machine's followed walk, ratings, installed grant, and viewer, validates creator identity, applies first-party avatar policy and returns only projected decoration. The shared SDK paints the avatar and counts, serializes avatars and covers in the same media queue, and makes sure a late response cannot replace newer account state or paint on another artwork.
- Core persists one owner-scoped follower observation per creator ID. Verified Unicode-casefolded names are aliases, not count records. Cards read that observation even while provider refresh is paced, with explicit stale display. Recommendation preparation uses the same fresh count without renewing its age or rerunning a fresh lookup.
- Community reuses the same card metadata and avatar broker with its current presented items. Its explicit `artwork.reactions.read` permission authorizes first-paint projection, not follow or reaction writes. The exact current viewer and presentation are checked before response delivery.
- Core computes recommendation labels and evidence against the prepared representative. The SDK presents that projection without recalculating ranking or carrying evidence to another work. The card also accepts optional artist-menu callbacks. Core must authorize and validate an operation before a host adapter offers hide artist or add-to-collection.
- Add image to collection and Hide this artist are shared SDK UI. One trusted shell adapter supplies scoped callbacks for Daily Gallery, Time Machine and Community. Core rechecks each package's approval, viewer, eligible artwork and separate OAuth grant. Community's target is a current presentation receipt. A confirmed hide updates the owner-bound Civitai policy mirror and all current projections. See [ADR-0016](decisions/ADR-0016-artwork-account-permissions.md).
- Viewing policy and viewing history are different. Global content/rating/account/tag eligibility stays in core and is enforced on every applicable read and media request. A user's choice to dim or hide already-eligible content is presentation only. The SDK cannot authorize a disallowed card by changing styling.
- Shared `content-controls.ts` supplies the media selector. Daily Gallery sends its selected type with the whole core window so list/count/ranking, navigation, hidden-tag preparation, actions, viewing writes and delivery all use the same projection. Community currently uses the control on the already-approved feed page. The Daily choice stored in the browser is an enum, not account activity. It is never authorization.

## Viewing history

The existing `gallery-seen.sqlite` file is now a transactional v2 core store. It adds owner/creator and owner/artwork keys while preserving date-scoped Daily creator history for ranking. A v1 migration adds known creator names only. It cannot infer artwork IDs that were not previously recorded. No timestamps or raw profile feeds are needed for these lookups. SQLite writes and queries use bounded sets and owner keys. Modules receive individual boolean state on already authorized records, not a raw history feed or a caller-controlled owner ID.

Daily writes through its existing gallery-history consent and validates each displayed artwork against the current date, model, content and rating selection. The host labels only IDs the broker confirms. A changed artwork restarts dwell tracking. The Time Machine capability validates followed scope, filters and creator before writing. Its per-creator walk cursor remains independent. A work previously viewed in Daily can be dimmed or hidden in Time Machine without falsely advancing its walk. Time Machine can hide individual works. Daily can show or dim the displayed work without hiding a creator who has other works to browse. The SDK persists only the presentation enum per browser origin and module. Central history survives reload independently in core. The SDK can flush pending IDs on page exit through the same session, Origin-checked write and scope revalidation. It does not replay an in-flight write. Neither history nor its display settings are synchronized to Supabase.

## Approved requirement ownership

The primary layer closes the user outcome with the supporting layers named where needed. IDs in this table are playbook IDs, not parity-register IDs.

| Primary owner | Requirement IDs | Responsibility |
| --- | --- | --- |
| Core platform | R02, R03, R04, R05, R06, R07, R08, R10, R11, R12, R13, R14, R15, R16, R17, R18, R19, R20, R23, R24, R25, R26, R27, R28, R29, R30, R32 | Secure installation, accounts, eligibility, persistence, operational lifecycle, production policy and shared viewing history. SDK/custom modules participate without implementing authority. R12 governs all layers. |
| Shared SDK | R01, R09, R22, R31 | Public authoring interface, reusable visual/behavior contracts, shell replaceability, and shared artwork composition. Core mediates all operations. |
| Feature modules | R21, R33 | Independently buildable packages/templates and observable parity outcomes. Core and SDK own the shared parts of each feature. |

### v3 behavioral requirement ownership

These are row IDs in [the parity register](V3_FEATURE_PARITY.md), not playbook IDs. Each row has exactly one primary owner. Shared outcomes still need tests at all relevant layers.

| Primary layer | Behavioral row IDs |
| --- | --- |
| Core | A01, A02, A03, A06, A07, D03, D05, D06, D07, D09, D11, D14, R01, R02, R03, R04, R05, R06, R07, R08, R10, T03, P04, P05, P06, M06, M07, M08, S01, S03, S04, S05, S06, S07, A08, D16, R11, S08 |
| SDK | D10, D12, D13, R09, C01, C02, C03, C04, C05, C06, C07, C08, C09, C10, C11, C12, C13, S02, C14, C15, S09 |
| Modules | A04, A05, D01, D02, D04, D08, T01, T02, T04, T05, P01, P02, P03, M01, M02, M03, M04, M05, M09, M10, D15, T06, M11 |

## Enforcement and acceptance

`scripts/guard.py` plus `tests/architecture/test_guard.py` reject cross-layer imports, peer imports, unbrokered SDK/module transport and artwork card DOM outside its shared renderer. The test also checks actual adapters go through that renderer. Browser tests inspect the shared component marker in Daily Gallery, Time Machine and Community, and exercise the same artwork IDs across Daily and Time Machine under one synthetic owner. Existing authorization, package approval and relay checks still apply. Some workflows used isolated fixture services and do not establish hosted acceptance.

Review the bound policies before altering a broker path. Do not broaden manifest permissions to make a test pass. No phase may close by linking this architecture document alone. The [parity register](V3_FEATURE_PARITY.md) identifies remaining missing capabilities and their acceptance tests.
