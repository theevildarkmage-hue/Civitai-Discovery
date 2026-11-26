# ADR-0005 — Bounded module runtime

Status: accepted for the initial P5 vertical slice; remaining scope remains gated.

Version 1 is a data-only declarative screen format. Apps customize composition within trusted UI primitives and can express content, card groups and typed capability actions. They do not ship executable JavaScript, HTML, CSS, arbitrary SVG, remote URLs, SQL or process commands. A typed SDK and schema serve official and independent apps. Only the core renderer creates DOM, and all extension strings become text. This reduces the trust boundary to validated module data and a small capability broker, with explicit upper bounds.

An iframe running arbitrary extension JavaScript would require proof against network requests, navigation, windows and resource exhaustion as well as access restrictions. P5 begins without that exposure. Future code-based renderers are not implied by module installation and require independent validation before release.

Activation is explicit, with the same installed package shape for all publishers. Review status never grants authority. A disabled module loses configuration, events and data RPC access while its saved namespace remains. Safe Mode suppresses all activation. Capabilities are optional and resolved by the core, without cross-app imports. Module writes are validated and scoped by the core, and do not gain arbitrary external or online access.
