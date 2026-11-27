# ADR-0029 — Pin the order while reading a gallery

Status: adopted for D08.

The pinned v3.0.2 client kept a session identifier across subsequent gallery pages. Its test suite shows why: background tags and follower data can change the ranking between two offsets and otherwise skip or duplicate a creator. It also displayed the total and the count removed by gallery preferences. A fresh date, filter or explicitly requested view begins a new reading order.

Core keeps a limited number of expiring opaque reading tickets. A ticket binds the ordered projection to the owner, reviewed app approval, date and period, model and media filters, allowed ratings, Civitai rules and the personal generation where relevant. The complete ordered projection stays in core. Each requested page revalidates the selected representatives against the current archive and account evidence. A change that invalidates the ticket asks the reader to refresh. A newly eligible work cannot insert itself into the existing order. When totals describe an older projection, label them and offer an explicit refresh. No ticket or personal projection is persisted to disk.

Core counts the active projection without returning excluded names or descriptors. Artists wholly excluded by verified Civitai rules, artists awaiting tag evidence, and eligible artists removed by the high-volume preference have separate counts. The volume filter defaults to enabled at 50 works, with the legacy 50, 100, 150 and 200 options. It applies to all Daily Gallery views and never writes collection data. Videos count as works toward its threshold, as in the v3 selected archive. The preference lives in the v4 Settings page alongside the other display controls.

Daily selects the scope; the shared SDK owns one-request continuation, accessible retry and abort on detachment. Keep the reviewed v4 page and decoration budget of twelve per request. Legacy started with 24 and subsequently read up to 50. Explicit Next and Previous are retained in v4, plus a keyboard-accessible Load more alternative. Programmatic scroll does not trigger continuation. Unexpected page failure leaves existing artwork on screen.

The isolated source replay uses the same 40 ordered creator records and a 50-work boundary creator in both versions. Additional v4 fixture cases test a held tag reply, current authorization revalidation and a failed cover variant that recovers through the validated original. These are not provider or hosted verification.
