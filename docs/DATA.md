# Data and export

AgentClock exposes time over MCP and keeps operational logs for rate limiting and
aggregate usage. It does not store prompts, messages, or tool arguments other
than the requested timezone.

## Service data

`clock_now`, `clock_status`, `clock_sync`, `clock_gap`, and `clock_beats` return
JSON or plain text over MCP. A status response uses these fields:

```json
{
  "source": "ntp+monotonic",
  "has_anchor": true,
  "utc": "2026-12-28T09:15:06+00:00",
  "unix": 1798449306,
  "timezone": "Africa/Lagos",
  "local": "2026-12-28T10:15:06+01:00",
  "local_display": "Mon 2026-12-28 10:15:06 WAT",
  "system_utc": "2026-12-28T09:15:06+00:00",
  "offset_from_system_seconds": 0.0,
  "last_sync_utc": "2026-12-28T09:15:06+00:00",
  "last_sync_offset": 0.0,
  "sources": ["time.google.com", "time.cloudflare.com", "pool.ntp.org"],
  "age_seconds": 0,
  "stale": false,
  "stale_after_seconds": 900
}
```

The API is JSON-friendly and has no proprietary client requirement.

## Operational logs

The state directory contains JSONL files. Example rows:

```json
{"ts": 1798449306.0, "utc": "2026-12-28T09:15:06+00:00", "tool": "clock_now", "tz": "Africa/Lagos", "client": "3f2c..."}
{"ts": 1798449306.0, "utc": "2026-12-28T09:15:06+00:00", "event": "tool_call", "client": "3f2c...", "source": "direct", "agent": "", "agent_version": "", "tool": "clock_now", "tz": "Africa/Lagos"}
```

`blocked.jsonl` records blocked requests: `utc`, hashed `ip`, `method`, `path`,
and `ua`. The `client` and `ip` values are salted SHA-256 hashes, not raw IP
addresses. See [PRIVACY.md](PRIVACY.md).

## Export

The files are plain JSONL; copy them from the state directory or run the
included report:

```
python3 -m agentclock.usage_report
```

`agentclock.usage_report` prints total tool calls, unique caller hashes, tool
counts, and recent rows. `python3 -m agentclock.analytics_report` reads the
unified event stream for page-view, copy-click, and tool-call counts.
Operational logs are pseudonymous and are not distributed with the source; a
self-hoster can export their own files with `cp` or `tar` and apply the same
retention policy.
