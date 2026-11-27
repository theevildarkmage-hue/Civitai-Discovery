# Public module SDK

Version 1 extensions are data-only. Validate against packages/contracts/module-v1.schema.json and use the type declarations in v1.d.ts. The trusted shell supplies text, archive cards, dialogs, capabilities and polymorphic theme accents. No module HTML, JS, SVG, network URLs or arbitrary commands run in the shell.

A valid development package contains exactly one app.json. Package layout, identity and approved permissions are validated before activation. Archived artwork cards can only ask for the bounded number of displayed records chosen by the manifest. Discovery applies the current rating and availability preferences and does not include upstream media URLs in the SDK response.

App authors can build the independent template with Node and create a prebuilt archive using the package guide in docs/operations/app-packages.md.

A gallery block requests archive.gallery to show Popular creator cards for a Chicago full day or half day. The broker chooses a default archive date, applies global filters before ranking and returns at most 12 creators per page. With separate archive.media approval and media enabled on the block, the shell can request preview bytes for allowed records in that window through the same-origin media relay.

Set `build: true` on a gallery block and request separate `archive.build` permission to add build controls. The shared calendar and build panel pass only a selected finished Chicago date, period, coverage, and explicit user action. Core owns estimates, progress, authorized provider reads, durable checkpoints, and non-destructive rebuild publication. An archive read does not grant this capability. Packages that leave `build` unset keep their previous approval digest.

Gallery blocks can declare personal_views (followed or new) with separate gallery.personal permission. Only a verified local owner can see the resulting order or explicitly import the signal snapshot. No module reads raw follows, reactions or credentials. Preserve the returned snapshot generation when paging and restart from the first page if the server returns 409.

For You and Emerging may be declared in personal_views with additional gallery.recommend permission. They require explicit preparation after personal import, return a separate recommendation generation and never expose raw provider traits. Prepared pages expire after 15 minutes and are invalidated by changes in package consent, personal signals, selected window or global ratings.

Gallery blocks may set social_actions with gallery.actions permission. The trusted shell asks for fresh follow/reaction state and submits explicit user choices. Real Civitai SocialWrite is required separately. The broker checks visibility and consent, and never retries an unconfirmed write.

Gallery blocks can declare seen_tracking with gallery.history permission. The shell reports only visible artwork IDs after user-driven scroll dwell. Core resolves creator keys and stores them locally by owner and Chicago day. Prepared taste results read a pinned seen snapshot.

A history block uses history.walk and gallery.personal. It displays an owner-only, oldest-first walk and saved creator history. Optional mediated media and account actions still require their own permissions. It never exposes raw provider cursors or media URLs.

A profile block requires profile.insights and gallery.personal. Its output is bounded owner-only aggregation. Optional suggestions may use gallery.actions after a current provider write grant and an explicit owner choice.
Community read and contribution are separate capabilities. A Community block requires `community.read`. Its contribution controls also require `community.contribute`, and opt-in media uses `archive.media`. The broker sends fixed operations through the verified Discovery session. Browser modules never receive credentials or provider/CDN URLs. A fixture-verified client is not evidence of authoritative Community service acceptance.

## Shared UI ownership

The public declarative SDK mounts trusted shared components. Use a gallery block for creator carousels, a history block for chronological single works, a community block for recommendation artwork, or an archive block for previews. The host selects the component and supplies an authorized capability. See [the artwork, media and viewing contract](../../docs/CORE_MODULE_BOUNDARIES.md). The renderer is not authority and cannot call the provider directly.

Start a change in the manifest schema and typed contract, then implement the core capability and its trusted shell adapter. Reuse the shared SDK renderer for card, media, and viewing behavior. Do not put transport, persistence, permission decisions, or private metadata into manifest code. Validate an independent install, enable, disable, and removal using [the package guide](../../docs/operations/app-packages.md) and [the bounded browser gate](../../docs/operations/verification.md).
