# P5 — Module runtime checkpoint

Status: IN_PROGRESS. Do not start App Manager packages/store (P6) until the remaining P5 security and media gates pass.

This checkpoint implements a strict versioned JSON package, pinned activation consent, scoped settings, typed events and capability resolution, and trusted rendering of text, archive cards and a detail dialog. A package cannot run scripts or provide arbitrary markup, URLs, SQL, files, commands or online writes. Enablement persists only for the approved manifest hash, and Safe Mode or disablement removes that module's broker access. The module can see only filtered, projected archive card data and does not receive thumbnail URLs or credentials.

Two sample packages use the same schema. Field Notes is in modules/field-notes. Studio Companion is built from the external template outside this checkout using Node without dependency installation. A hostile package is rejected without preventing other apps from loading. Automated tests exercise no-script package validation, restricted permissions, activation after hash change, broker rate limits, Safe Mode, cross-app setting boundaries and source/import hygiene.

The real Chromium suite uses synthetic metadata and a disposable activation profile. Desktop, tablet and mobile exercise enable, open and compact view, keyboard dialog dismissal, scoped signal delivery, and capability fallback when its provider is disabled. It uses the alternative shell against the same registry. Inspected six Chromium captures under artifacts/p5/modules at 1440×900, 768×1024 and 390×844. Replaced internal permission keys with plain-language consent labels and reinspected the result. Standard verifier exited 0 with 48 passing tests and none skipped. The clean source distribution and wheel built successfully.

Remaining before P5 can pass:

1. Add bounded, persistent declarative job execution with explicit authorizations. Start with a filtered archive-summary job. Test scheduled restart behavior, admission caps and no module work when disabled or in Safe Mode.
2. Add approved media delivery mediated by the core. Recheck authorization and current content filters for every media access. Do not pass upstream media URLs or credentials to packages. Test invalid content, bounds, lifecycle and permission withdrawal.
3. Finish the defensive runtime matrix across settings, oversized data, redaction, queue/rate limits, untrusted document/capability requests and concurrent state transitions. Run the standard verification and visually inspect completed media/app workflows. Do not label a synthetic browser workflow as a hosted enrollment test.

Supabase testing remains deferred. Keep the secure identity gate enabled in the normal launch path.
