# Privacy

AgentClock is a public time service. It does not require an account, API key,
or token, and it does not log prompts, messages, or tool arguments other than
the requested timezone.

## Operational logs

For rate limiting, reliability, and aggregate usage, the service records:

- a salted SHA-256 hash of the client IP address, not the raw IP
- the referrer URL with query string, fragment, and userinfo removed
- the user-agent string
- the requested timezone
- the tool name
- the MCP client name and version, when the client reports them
- timestamps and page paths
- for blocked requests: method, path, user agent, and hashed IP
- for copy-button clicks: the short target label

Raw IP addresses are held in memory for rate limiting only. The per-install
hash salt is generated at first use and stored in the state directory outside
the repository; set `AGENTCLOCK_HASH_SALT` to supply one explicitly. If the
salt cannot be read or created, IP fields are left blank rather than using a
fixed fallback.

## Retention

`usage.jsonl`, `analytics.jsonl`, and `blocked.jsonl` are retained for 30 days
by default. Set `AGENTCLOCK_RETENTION_DAYS` to change the window. Rows older
than the window are pruned at service startup and daily by the daemon. Each
log rotates at 25 MB with one previous segment; both segments are pruned. Logs
and runtime state are excluded from the source repository.

## Controller and purposes

AgentClock is operated by AndaLabX, Nigeria. Contact: vera@andalabx.com. We process the
operational data above for legitimate interests in operating the public time
service, securing it, preventing abuse, and measuring aggregate usage. We do
not sell the data, use it for advertising, or make automated decisions about
individuals. AgentClock itself sets no analytics or advertising cookies;
Cloudflare may set security cookies at the edge.

## Recipients and transfers

Cloudflare provides the TLS tunnel and edge for `agentclock.andalabx.com`; our
hosting provider runs the service. Both process request metadata to deliver and
protect the service. The public NTP servers receive network metadata from the
AgentClock host, not the end-user IP address. These providers may process data
outside your country. We do not disclose operational logs to other parties
except when required by law.

## Your rights

Subject to applicable law, you can ask for access to, correction of, or deletion
of personal data, or object to processing. Because logs use a salted hash of the
IP address and we do not maintain user accounts, we may not be able to identify
a particular person's rows; we will explain what we can do. Contact
vera@andalabx.com.

## Security

The service uses TLS at the edge, stores hashed IP addresses, and restricts
access to the state directory. No service is completely secure; report a
vulnerability to vera@andalabx.com. We may update this notice by posting a new
version here; the effective date is 2026-12-28.

## Contact

For privacy questions or data requests: vera@andalabx.com.
