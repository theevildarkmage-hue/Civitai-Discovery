# Listener and Safe Mode

Run Discovery from a writable, owner-controlled data directory. Use `uv run --locked discovery --data-dir <isolated-directory>` for source development. The default listens only on loopback. Pass `--port` to override the saved local port for that launch. Do not share the data directory or expose the backend port through a port-forward rule. Port 8765 is reserved for OAuth.

Direct HTTPS is opt-in. Supply `--public-origin https://discovery.example.test:8907 --tls-cert <certificate> --tls-key <key>`. Use an actual internal DNS name and a certificate trusted by browsers, and limit firewall access to the intended network. Configure a private key file readable only by the operator process. The explicit direct listener binds IPv4 and requires matching Host and HTTPS. There is no insecure remote sign-in fallback.

For reverse proxy mode, set the server's configured public origin and omit the TLS files. The backend remains on loopback. Preserve the public Host header, terminate TLS at the proxy, and suppress access logging of sensitive parameters. Do not forward arbitrary client identity headers or expose the underlying port. Discovery does not infer public configuration from forwarded headers. The Phase 2 build has no live authentication, even though the network listener can serve the public first-run screen.

Opening the app in Safe Mode prevents optional app activation without deleting settings or metadata. It can be forced with `--safe-mode` or opens after three previous runs ended without closing cleanly. Leaving Safe Mode is explicit. Close the process normally when possible. Diagnostic export is local and includes allowlisted event names and UTC timestamps, never raw request data.
