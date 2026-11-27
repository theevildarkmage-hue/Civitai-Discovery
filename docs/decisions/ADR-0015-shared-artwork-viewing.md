# ADR-0015 — Shared artwork and viewing history

Daily Gallery, Time Machine, Community and generic archive blocks render the same artwork component. The shell injects authorized API callbacks. Creator- and artwork-led layout, artist actions, and local presentation policy are optional component inputs. Feature packaging remains declarative and independent. A module cannot add trusted code by declaring a block or importing SDK types.

Core owns the canonical owner/creator and owner/artwork records. It adds those tables in the existing gallery history database, keeping the dated creator projection consumed by ranking. Reusing the existing file avoids a database copy or second authority during migration. A creator-only record from v1 becomes a creator record, never a fabricated work view. Time Machine's traversal cursor stays purpose-specific and monotonic. A record from another surface informs presentation, not cursor advancement.

Only IDs the active module can already view may be recorded or annotated. UI observation requires exposure, dwell, trusted downward input and complete departure above the viewport. A carousel move invalidates prior dwell. Core returns the accepted subset rather than inviting optimistic history. An eligibility change during media delivery remains subject to the existing recheck. SDK validators are not a security boundary.

The core history tables do not use hosted services. The automatic display preference, page-exit flush, full card control parity and v3 ranking equivalence are separate acceptance items in the behavior register. See [the layer ownership matrix](../CORE_MODULE_BOUNDARIES.md).

## Creator card enrichment

Use the legacy fixed Civitai creator and artwork reads behind a bounded core broker rather than adding calls to each card or shipping credentials to the SDK. A bad or unavailable observation must not exclude an otherwise eligible card. Keep one durable follower observation per verified owner and creator and separate validated name aliases from count timestamps. Reuse fresh counts for recommendation preparation and label cached counts as stale on cards. Newly prepared Emerging results require a fresh observation under the existing R07 predicate. Keep creator avatar sources in a bounded process cache with separately authorized first-party delivery, and keep reaction selections out of the creator cache. Coalesce concurrent profile lookups for the same scoped identity. The trusted host supplies only the permitted projection, and the SDK reconciles it against the selected work and any newer explicit action. Prepared recommendation reasons are a separate projection of the exact ranked artwork and must not be inherited by a carousel neighbor.

Store the show, dim or hide display choice in a per-module browser-origin key. This is an installation UI preference for that browser, not an authority or a copy of account activity. The SDK falls back to the default if storage is unavailable or an enum value does not apply to the module. Core viewing history and content decisions remain unchanged.

For tab return, keep the Daily Gallery location in the current shell only. Re-read the scoped result rather than keeping detached card DOM or expired media URLs. Apply the saved scroll only after the result window, approved order and generation match. Capture before focus moves to a neighboring view, and leave viewed history unchanged when restoring a position.

## Photo cover recovery

The relay can derive one fixed 768-pixel variant from a canonical stored Civitai original. After a missing or invalid generated response it may retry the stored original once after checking the viewer and artwork scope again. For a delivered variant, include a non-identifying same-origin Server Timing marker so a browser decode failure can distinguish that response from one already recovered by core. The SDK asks the trusted shell for the original route only when it sees the marker for the current request. The original route independently revalidates the same artwork and cover budget. No viewer data, server timing details, or upstream source is disclosed by the marker. Without timing support the explicit retry remains available. See the [W3C Server Timing draft](https://www.w3.org/TR/server-timing/).

## Confirmed missing artwork

Use the result from the authorized media relay. Do not add a separate browser-facing URL probe or let modules assert that an artwork no longer exists. Core treats a first-party CDN 404 or 410 as presentation evidence when all known candidates are missing. A timeout, decode failure, or local denial on its own is not disappearance. Keep at most 512 observations for 60 seconds in process memory, keyed to owner, app, view and the exact artwork ID, approved source and media kind. This is not a negative archive update. Check the viewer, binding, grants and policy before exposing either evidence or bytes. Never mark a missing work viewed or advance Time Machine when skipping it automatically.

The SDK distinguishes the relay's fixed same-origin absence marker from a generic failure. It discards late errors from replaced or detached media, retains temporary errors for retry, and asks the host for a next eligible work instead of inferring one. The gallery updates its card count and replacement focus when a creator is exhausted. The Time Machine host reprojects the current authorized walk or creator page. Its durable progress still changes only through the approved history write path.

## Inline video admission

Use v3's 50% visible artwork and 300 ms settling threshold. Measure against the actual sticky navigation edge supplied by the shell. Release inline video on loss of eligibility, document hide, modal open, card replacement or navigation. `prefers-reduced-motion` disables automatic playback without removing manual controls. Respect a pause until the card leaves the visible region. The shared deck keeps one inline decoder active at once to fit the existing relay's bounded video lane. Feature modules select the card presentation and capability rather than implement an observer or player.

Core derives an optional still from a canonical stored Civitai video using the fixed v3 transform. It admits only image responses through the existing cover budget and rechecks owner and artwork authorization before delivery. An absent, invalid, or unsupported still uses the normal card fallback. It does not fetch a video in the cover lane or change the archive's availability. The trusted host supplies the same-origin still path and playback path independently. The SDK keeps the still visible until the active video decodes. Transient listing-provided hints remain separate metadata work.

## Playback recovery

Preserve the v3 progression watchdog and backoff with a single shared SDK controller. A new decoder attempt has fresh listeners and a distinct generation. A close, pause or reprojected scope invalidates its work. An automatic rebuild earns no new authority. It can only retry the existing same-origin route, which core checks. Stop after one automatic inline rebuild or two detail rebuilds, with two automatic rebuilds total for a source. The explicit retry control can start a new attempt. Treat a definitively missing source as unavailable rather than retrying it.

Keep playback position, speed, volume and mute in memory while recovering the current work. Restore a saved position only once native seekable ranges include it. Set both native default and current playback speed before mounting the new source so browser resource selection does not reset it to normal speed. Do not persist media position as viewing history. Browser fixtures retain the normal core route and use native range support to interrupt an owned generated clip.
