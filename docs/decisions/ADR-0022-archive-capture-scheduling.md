# ADR-0022: Shared archive capture scheduling

- Status: Accepted
- Scope: P04 and S03

Core owns collection policy and the single-flight archive worker, whether or not My Profile is enabled. The SDK uses one definition for capture fields in Settings and My Profile. Both use revisioned settings, retain browsing choices independently, and show the schedule's actual time zone. The schedule endpoint never starts a collection just to render a view.

Match v3's fresh-install 12-hour and full authorized capture defaults. An old settings document without an automatic capture choice stays off until the user opts in. Preserve explicit interval and coverage choices. An older document without coverage derives it conservatively from the existing browsing levels. None of this changes the network listener default or authorizes a request without a valid provider credential.

Give each installation a random local spread seed independent of identity. A custom minute uses Chicago wall time. Repeat an ambiguous fall-back minute only once and shift a skipped spring-forward minute ahead by the clock change. Compute earlier and later slots from one clock reading. Queue eligible finished windows and commit the scheduled receipt atomically, so a delayed startup catches up without creating duplicate feeds.

An explicit collection can resume the selected windows while automatic capture is off. Previous unrequested jobs remain untouched while it is off. Manual collection does not shift the next scheduled slot. Unfinished SQLite checkpoints survive a restart. If automatic capture is off, explicitly resume their manual collection again after restart. A current page must still satisfy the latest scope before it is committed.

The browser shows active, pending, paused and retry states. Keep request, schedule and retry event codes in the local allowlisted diagnostics report without provider bodies or credentials.
