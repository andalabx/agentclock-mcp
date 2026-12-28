# Standards and limitations

This page maps the implementation to the standards it uses and states the
limits that are not solved.

## Time and NTP

- NTP client behavior follows RFC 5905 at the packet level: a random client
  transmit timestamp is placed in the request, the server's originate field is
  checked against it, replies are accepted only from the connected server, and
  at least three responses with two agreeing offsets are required before an
  anchor is written.
- NTS (RFC 8915) is not implemented. The NTP path is therefore unauthenticated
  at the protocol level; the origin nonce and source-address check prevent
  off-path and unrelated-source replies, not a compromised NTP server.
- Time output uses Unix seconds and RFC 3339/ISO 8601 UTC strings. Timezone
  conversion uses the IANA tz database through Python's `zoneinfo`.
- The host wall clock is not trusted for the running anchor. A persisted anchor
  is scoped to a boot ID and the boot-time monotonic clock, and is marked stale
  after 15 minutes without a fresh sync. Suspend behavior depends on the host's
  clock implementation.

## Protocol and service

- The MCP transport is streamable HTTP via the MCP Python SDK pinned in
  `pyproject.toml` (`mcp==2.3.0`). The service is intentionally unauthenticated.
- In the public deployment, the HTTP layer terminates TLS at the edge and sets
  `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`,
  `Permissions-Policy`, and HSTS headers. The landing page uses inline styles
  and scripts, so a strict CSP is not set.
- Rate limits are in-memory and per process: 120 requests/minute for `/mcp`, 30
  for `/track`, and 300 for other paths, with bounded key storage. They are not a
  substitute for the edge's own protection.
- The gRPC, WebSocket, and stdio transports are not exposed by the HTTP service.
  The stdio server is available when run locally.

## Privacy and accessibility

- Operational logs are JSONL, use salted IP hashes, rotate at 25 MB, and are
  pruned at startup and daily. See [PRIVACY.md](PRIVACY.md) and [DATA.md](DATA.md).
- The landing page is semantic HTML, but it has not been audited against WCAG
  2.2. Automated accessibility and browser testing are future work.
- The test suite is `python3 -m unittest discover -s tests -v`; CI runs it on
  Python 3.12 with the pinned dependencies.
