# ADR-0034 — Scoped ranking evidence and network sharing

Status: accepted for the local implementation. Physical LAN deployment remains a separate Phase 9 gate.

## Ranking evidence

Pinned v3 distinguishes an explicitly unavailable `tag.getVotableTags` target from a valid result with no tags and a call that needs another attempt. Discarding all negative results on startup makes users repeat completed work. Treating any 404 or successful `null` as empty admits uncertain upstream data into ranking.

Core stores known tag results and confirmed unavailable targets separately, with owner, capacity and retention bounds. Only the expected typed procedure-level not-found response may persist as unavailable. It expires after 24 hours. A transient or authorization failure does not become stored evidence or erase a committed result. Account changes and explicit deletion retire the owner boundary before any held results can write. The Daily Gallery shell presents truthful analyzed, unavailable and remaining counts and an explicit continuation for the next bounded preparation batch. It does not query the provider itself. Under the current permission policy, preparation begins by explicit action and does not silently bypass throttling or retry an ambiguous write.

The pinned v3 tag and preparation regressions, a numerical ranking oracle, integration tests for expiration and owner fences, and the built desktop and tablet retries/reopen provide separate evidence. The numerical oracle covers its named synthetic dataset only. It does not prove that v4 collects every v3 input or preserves an active reading plan as evidence changes.

## HTTPS sharing

An inferred address from network interfaces or forwarding headers can be unreachable, differ from the registered HTTPS origin, or reveal unintended interface information. Core instead exposes only a configured non-loopback HTTPS origin to the current authorized owner. The shell makes it copyable and explains why a loopback-only install has no shareable address. Sharing the address never grants a session, changes a bind, or edits sign-in configuration. Another browser must use the approved authorization and enrollment path. The local browser replay uses two isolated browser contexts and an HTTPS fixture origin. It does not establish external DNS, router, firewall, certificate deployment or hosted availability.
