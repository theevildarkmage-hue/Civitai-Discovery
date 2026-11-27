# ADR-0016 — Artwork collection authority

An enabled package can request the explicit `artwork.collections` capability. The Gallery block opts in to its shared SDK control. Installing an updated package does not carry forward approval for a new capability. The package does not receive a credential, raw collection record, another user's collections, or a generic provider operation.

Discovery requested the same Civitai authorization mask before this checkpoint. Keep the registered client and callback and retain each returned scope independently. An old stored grant without explicit collection permissions remains read-only for that operation. An omitted scope on a refresh preserves the provider's last grant, and an explicit downgraded or invalid scope never expands it. Follow and reaction permission does not authorize collection operations or changes to Civitai Content Controls.

For the Daily Gallery collection workflow, verify the exact active session, package approval, current content rules and eligible archive window. The core service requests Civitai's addable image collections using the v3 provider contract. Project only owned opaque IDs and names. Before an explicit save, reread that list and recheck the session, package, artwork and separate write grant. Send one provider mutation without automatic replay and report uncertainty if the result is not confirmed. Collection cancellation, list display and missing consent do not write. Host adapters inject the operations into the same SDK control and never select an account identity.

The archived v3 reference for this contract is `discovery/social.py:writable_image_collections`, `add_image_to_collection`, `server.py`, and `tests/card_actions.py`. Local tests use synthetic provider responses.

## Hide artist

Use a separate `artwork.hide-creator` approval and the OAuth user-write scope. The host sends only an eligible artwork ID and affirmative confirmation. Core resolves the artist from that scoped work, checks the provider profile ID and name, then reads the provider's exact hidden-user list. If already hidden, import the confirmed state without another mutation. Otherwise tell Civitai to set the desired state once. An acknowledgement alone does not hide the card in Discovery. Require a fresh, complete provider snapshot that contains the creator in Hidden Users before replacing the local owner-bound mirror. A block is not proof of a hide. Serialize the full operation with ordinary mirror imports. Once confirmed, the shell announces a content change and reprojects the visible cards through core. Keep the old mirror and report uncertainty if confirmation fails. There is no optimistic local blacklist.

The shared SDK owns the explicit confirmation, focus and failure behavior. Daily Gallery opts in through its package. The Time Machine and Community adapters remain separate C07 acceptance checks.
