# ADR-0013 — Owner-only My Profile analytics

Status: implemented and locally verified through the independent My Profile package.

The approved profile block reuses the private follows/reactions snapshot without requiring Daily Gallery. On import, it counts each reaction once per work and stores only normalized creator names and aggregate counts for this view. Older snapshots still open; they show a refresh prompt when the breakdown is unavailable. The legacy Worth Following threshold is ten distinct positively reacted works and not followed at the last import. Dislike-only works count in the reaction mix but never in creator affinity. The list is bounded and also honors imported creator exclusions.

A separate explicit read-only analysis samples recent published work, reaction tags and a public baseline through core's fixed provider routes. It reports sample coverage, model-version shares, reaction tags and distinctive tags, rather than implying that a bounded sample is full account history. This variant shows model version IDs when labels aren't available. The latest sample is in memory, bound to package approval, account snapshot, ratings and content controls. The durable activity totals live in the private owner snapshot. No analytics or credentials are uploaded.

Following from a suggestion requires separate write permission, current provider SocialWrite, visibility and the saved affinity threshold. The broker reads current following state and uses exactly one toggle when necessary. Unconfirmed results are not retried. The desktop, tablet and phone tests use synthetic provider responses and never modify a real account.
