# ADR-0012 — Independent oldest-first creator walks

Status: Time Machine 0.1.0 implemented and locally exercised. Live provider checks remain deferred.

The Time Machine package uses a trusted history block with followed-creators read consent and optional media and account actions. It does not need another optional app installed. It shares the single owner's social snapshot, credential custody, content policy, and paced Civitai listing lane with core. On explicit preparation, a cancellable worker resolves up to 24 creators and requests one oldest-first page per creator using the stable creator ID. Creator-specific refill resumes the opaque cursor and does not query a terminal creator again.

The owner/creator SQLite walk keeps separate positions and cursor receipts. Invalid creator substitution, out-of-order records, nonadvancing pages, and repeated cursors cannot publish a partial transaction. Explicit seen choices and user-driven scroll dwell update the saved position; changing presentation filters does not. Each walk card selects the next allowed work. Search and counts only use known, currently allowed items for current follows, and do not make provider calls. Creator pages are anchored by saved positions and independent from the main walk order.

Metadata, detail admission and relayed media share the account and rating gate. A tag that is unknown or expired blocks presentation. The history preparation worker can contribute bounded evidence to the shared private cache without replacing another owner's controls. Follow and reaction operations reuse the same explicit no-replay policy. They are only exposed under app approval and current Civitai write scope.

The shell has explicit import, prepare and creator refill actions rather than immediately priming hundreds of creators on the first open. Saved history survives an unfollow/re-follow with the same creator ID. The current local tests verify independent installs, oldest-first media, reload, search, creator-scoped refill and filtered/caught-up states. No real account change, provider history read, or Supabase operation was used. [Civitai Images request schema](https://github.com/civitai/civitai/blob/main/src/server/schema/images-endpoint.schema.ts)

## Creator search and tab return

Keep search local and bounded. Match the case-folded name literally, prefer prefixes, then count current eligible and seen works for up to 12 matching followed histories. Do not renew coverage or ask Civitai while typing. An incomplete history describes its count as a known lower bound. The SDK provides a local combobox with keyboard, pointer and cancelled-read behavior. Time Machine supplies its own lookup and selection workflow.

The trusted shell remembers only a selected creator ID for each mounted history block for the life of the current document. It never stores a returned candidate, artwork list or authority. Leave and re-entry abort old reads and detach observers before core resolves the same creator under current policy. If the creator is no longer followed or no longer tracked, return to the walk without disclosing its last contents. If the creator has no currently eligible work, keep an empty creator view until the user returns or changes policy. Protect thumbnails against the history store and deny stale ratings even if the same ID is eligible in Daily. Browser caching or a previously rendered card cannot authorize a new request.

## Prepare and stop

Bind the in-memory preparation job and cancellation to the current owner and requesting app. Keep one worker in the existing paced provider lane. Verify the current session, package approval, content rules, ratings and followed snapshot while the job runs. The Stop request signals only this job, stops admission of future work and leaves committed pages readable. If a transport call is still draining, show Stopping until it returns or times out. Recheck cancellation and authority before committing any returned page. Restart uses the saved creator checkpoints instead of reading completed creators again. An explicit stop is not reported as provider failure and cannot waive provider backoff.

## Stable walk projection

Use a single shared artwork deck and exposure observer for each approved history view. A preparation poll inserts or removes only changed works, reusing the artwork and focus state of unaffected cards. Save against the creator scope that produced the card, not the active selection at the time an async reply arrives. Core calculates exact current-policy counts for the creators on that page. Incomplete counts are marked as lower bounds. Source, media type, owner snapshot or coverage changes retire the affected presentation and its observers. No browser copy of a progress list grants access or permits a write.

## Creator continuation

Keep initial preparation and refreshing follows explicit, using the existing owner credential and paced lane. As in v3, a user reading one creator can continue the chronological history without restarting at the saved point. Require a real downward gesture near the end of the selected view, then append the next authorized saved page or refill from the exact stored provider cursor. An initial short layout, programmatic scroll, failed job or stopped job does not automatically request another provider page. Local saved pages remain accessible. Keep explicit Next or Load more controls, cap the current presentation at 48 cards, and replace the current list when the user continues beyond the cap. Core supplies an opaque scope revision so a new follow snapshot, owner, package approval or eligibility policy retires retained results before appending. It is a display revision, not authority. All media and actions still require their own core checks.
