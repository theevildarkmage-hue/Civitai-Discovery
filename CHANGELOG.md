# Changelog

## Unreleased

- P0: pinned the stable reference, captured browser baselines and selected the core stack.
- P1: introduced the loopback health shell and repository verification gates.
- P2: added the responsive workspace, validated settings, fixed-origin HTTPS configuration, local diagnostics and Safe Mode.
- P3: independently verified real Civitai OAuth from the 4.0 browser, separated pending enrollment from a workspace session, and exercised first-time recovery and prior-member outage behavior with fixtures. Hosted Development is not verified.
- P4: added the local SQLite metadata archive, persistent collection, storage dashboard and manual verified snapshots. Updated OAuth to support provider grants without a refresh token.
- P5 checkpoint: added a data-only module contract, scoped runtime, consent and two sample apps. Media and scheduled module jobs are not yet complete.
- P5: verified the scoped module SDK, durable summary jobs and bounded media relay.
- P6: added prebuilt app installs, signed catalog review, staged updates, rollback and optional removal of retained preferences. Hosted catalog validation remains deferred.
- P7 checkpoint: added Daily Gallery Popular as an independent app, with day filters, creator paging and mediated artwork navigation. Other official app features remain in progress.
- P7 checkpoint: added viewport-loaded image covers and verified video playback in Daily Gallery.
- P7 checkpoint: added Followed First and New to You with an explicit account-bound signal import and generation-safe paging.
- P7 checkpoint: added explicit preparation for For You and Emerging, with bounded provider reads and pinned recommendation pages.
- P7 checkpoint: added exact generation-model filtering and read-only Civitai content controls with independent local switches.
- P7 checkpoint: added explicit Civitai follow and reaction controls with scope checks and no automatic mutation replay.
- P7 checkpoint: added the independent Time Machine creator walk and history browser.
- P7 checkpoint: added My Profile totals, reaction mix, Worth Following, and explicit sampled taste analysis.
- Functional audit: added an isolated browser demonstration, verified the Community client against synthetic upstreams, audited v3 parity, and corrected phase statuses without advancing open gates.
- P7 design: added direct app tabs, restored v3 branding, and rebuilt Daily Gallery around artwork-first cards with an inline carousel and explicit video playback.
