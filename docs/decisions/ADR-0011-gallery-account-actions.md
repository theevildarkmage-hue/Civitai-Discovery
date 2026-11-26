# ADR-0011 — Desired-state Civitai account actions

Status: implemented, local provider fixture evidence only.

Daily Gallery requests gallery.actions separately. An approved block and current OAuth SocialWrite are both required. Old credentials with no scope evidence do not enable writes. The transport checks current custody on each request. The broker locates the artwork and creator against the current window and filters, and rechecks approval and target immediately before a provider write. A client cannot submit an arbitrary creator ID.

Loading actions only reads fresh provider state. A change specifies the desired state. Confirm the latest state, skip a no-op and serialize mutations. After one provider toggle, read again to confirm the requested state. If the response is unconfirmed, offer an explicit read-only reload. Never replay the write automatically. The reaction and follow handlers use only their pinned tRPC paths. No credentials leave core, and no actual account change is needed for the local regression. Existing imported following and taste snapshots remain unchanged until the owner refreshes them.

Civitai independently enforces SocialWrite and account eligibility. A bearer with unknown or insufficient scope cannot act. End-to-end hosted account verification remains deferred by the owner. [Civitai reaction router](https://github.com/civitai/civitai/blob/main/src/server/routers/reaction.router.ts) · [Civitai user router](https://github.com/civitai/civitai/blob/main/src/server/routers/user.router.ts)
