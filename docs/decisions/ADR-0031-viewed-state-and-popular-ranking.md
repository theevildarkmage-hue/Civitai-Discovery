# ADR-0031 — Separate viewing encounters from a gallery's reading order

Status: adopted for D13, S09 and the legacy-stat portion of R01.

The v3 gallery kept its active order even while newly viewed cards dimmed. A new ordinary order stably moved encountered creators after unseen ones. Its observer used a 600 ms dwell and at least 24 pixels of forward page movement. v4 retains those two thresholds and the existing requirement to see at least half the interactive card before dwell begins. This avoids counting a sliver concealed behind the sticky navigation. Upward or modified input is not a forward intent. A programmatic jump, new visibility or a detached card is not a viewing event.

The SDK tracks encounters and dims through shared card state. A Daily creator encounter remains visible when the card selects an unseen work, while a separately viewed artwork does not imply that the current creator and date were encountered. Only exact artwork state is eligible for Time Machine's Hide viewed option. The user may choose to disable dimming without turning off local encounter tracking. Pending evidence can attempt the same scoped broker operation on retirement or page exit. A marker captured for a prior owner is denied if a later session receives it. The marker itself is not an authorization credential. A failed or in-flight action is not replayed.

Core settles the current order at the start of reading. Applied creator history remains owner- and date-scoped. A new Popular, Followed First or New to You order keeps existing relative tiers inside the unseen and seen partitions. An active ticket is not reordered after an encounter, and prepared recommendation generations remain pinned. The shared artwork renderer owns both artwork and creator presentation states.

On read-only migration, preserve a valid bounded v3 public `reactionCount` even if only some individual counters survived, including a confirmed zero. Public keys remain individually validated and private keys are not imported. Malformed and out-of-range totals fall back to the validated public components. v4 continues to preserve newer destination observations rather than overwrite them on repeat import.
