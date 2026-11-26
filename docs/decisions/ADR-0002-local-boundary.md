# ADR-0002 — Local network and recovery boundary

Status: accepted for P2. P3 owns production authentication.

Default to loopback. Host is bound to the configured listener port and compared to a fixed allowlist. State changes require an exact configured Origin. Direct LAN requires explicit IPv4 wildcard bind, a configured HTTPS public origin and loaded certificate/key. Reverse proxy mode binds only loopback, preserves exact configured public Host and performs TLS externally. The server does not trust forwarded host, scheme or client headers. Only the actual trusted reverse proxy should connect to that listener. No HTTP LAN fallback is shipped.

Allow a small anonymous surface (HTML, hashed assets and health/state-independent signed-out bootstrap). Release defaults to denied private routes. Unit and browser fixtures assemble the app with an injected principal resolver from the test tree. CLI has no fixture option, environment flag or route. P3 supplies the production session resolver and verifies actual provider flows.

Persist typed settings as one atomic revisioned document with core and module namespaces. Module settings are validated by module-owned schemas, not by the caller. Bind-time settings need a process restart. Runtime uses an installation directory lock and receipt, with a bounded interrupted-boot count and a reversible Safe Mode flag. Safe Mode changes activation, not stored data, and restart is operator-controlled. Diagnostics log only bounded, predefined event codes locally. Never put raw requests, profile paths or tokens into diagnostic records.
