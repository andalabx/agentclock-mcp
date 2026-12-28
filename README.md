# AgentClock

NTP-anchored time for AI agents.

AgentClock is a public MCP server. An agent adds one URL, calls a tool when it
needs to know the time, and stops guessing how long it has been working. There
is no API key, no account, no token, and nothing to install.

## Use it

Public MCP endpoint:

```
https://agentclock.andalabx.com/mcp
```

Agent config, in the common `mcpServers` format:

```json
{
  "mcpServers": {
    "agentclock": {
      "type": "streamable-http",
      "url": "https://agentclock.andalabx.com/mcp"
    }
  }
}
```

Any agent that can add an MCP server by URL can use it. If your agent uses a
different key name, put the same URL and type in that format.

An MCP tool is called on demand. It is not fused into the agent, and nothing
runs inside the agent's own background between turns. To make the agent call
the clock reliably, add this line to its instructions:

> At the start of every task and during long work, call AgentClock `clock_now`
> to get the NTP-derived time and measure elapsed time. Never estimate elapsed
> time from your own sense of duration.

## Tools

- `clock_now(tz?)`: current NTP-derived instant in UTC and Unix, plus the
  local rendering in the caller's timezone, source tier, offset, and NTP sources.
- `clock_status(tz?)`: alias for `clock_now`; both return the same status payload.
- `clock_sync()`: request a re-sync against NTP sources. If the anchor is under
  60 seconds old, returns `deferred` without querying NTP.
- `clock_gap()`: time since this caller's previous AgentClock tool call, in
  process memory; resets on restart and returns plain text on the first call.
- `clock_beats()`: daemon heartbeat count since daemon start and uptime; requires
  the daemon.

## Timezones

The instant is universal. Timezone is a display layer owned by the caller and
nothing is hardcoded or cached. The zone is resolved fresh on every call from
the explicit `tz` argument. On the public HTTP endpoint, callers should pass
`tz` for their own zone; if omitted, the server's zone is used. In a local
stdio run, the `TZ` environment variable is consulted before the system zone.
IANA names handle daylight saving and offsets such as `+02:00` are accepted. A
change to the process timezone is reflected on the next call without a restart.

## How it works

The clock queries five public NTP servers in parallel and requires a quorum:
at least three responses and at least two offsets agreeing within two seconds.
It refuses to write an anchor when no quorum exists, rather than averaging
disagreeing sources. An anchor records the boot ID and is advanced with the
boot-time monotonic clock; it is rejected after a reboot and flagged stale after
15 minutes without a fresh sync. If no valid anchor exists, it falls back to the
system clock and reports its source as `system`. No software creates time; this
derives time from external atomic references and holds over with a monotonic
counter. It is independent of the operating system wall clock, not independent
of physics.

## Self-hosting

### Install

Python 3.12+ is required. From the repository root:

```
python3 -m venv ~/.venvs/agentclock
~/.venvs/agentclock/bin/pip install -e .
```

The package installs these commands: `agentclock-mcp` (stdio), `agentclock-http`
(HTTP), `agentclockd` (daemon), `agentclock-status`, `agentclock-usage`, and
`agentclock-analytics`.

### Container

The image contains both the HTTP server and the daemon. Start the daemon first
against a shared state volume so the HTTP server reads an NTP-anchored clock;
an HTTP-only container uses the system clock unless the daemon is running:

```
docker build -t agentclock-mcp .
docker run -d --name agentclockd -v agentclock-state:/state agentclock-mcp agentclockd
docker run --rm -p 8799:8799 -v agentclock-state:/state agentclock-mcp
```

The landing page, `/mcp`, `/privacy`, and `/license` are then on
`http://localhost:8799`. For a stdio client, override the command:

```
docker run -i --rm agentclock-mcp agentclock-mcp
```

`server.json` contains the MCP Registry metadata. The PyPI package name in it is
`agentclock-mcp`; publish the package before registering the server.

### Systemd

The included user units assume the checkout is at `%h/agentclock-mcp` and the
virtualenv is at `%h/.venvs/agentclock`; adjust those paths for another install.

```
mkdir -p ~/.config/systemd/user
cp deploy/agentclock.service deploy/agentclock-http.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agentclock.service agentclock-http.service
loginctl enable-linger "$USER"
```

`agentclock.service` runs the daemon. `agentclock-http.service` runs the HTTP
server on `127.0.0.1:8799`; a TLS-terminating reverse proxy or tunnel exposes
`agentclock.andalabx.com` to that local port. The HTTP server has no
authentication by design; time is a public good. The daemon provides the
300-second automatic re-sync and daily log pruning; the HTTP and stdio servers
do not re-sync on their own.

### Configuration

State, logs, and the hash salt default to `$XDG_STATE_HOME/agentclock` or
`~/.local/state/agentclock`. Override the directory with
`AGENTCLOCK_STATE_DIR`. Operational logs default to 30 days; set
`AGENTCLOCK_RETENTION_DAYS` to change that. Set `AGENTCLOCK_HASH_SALT` to supply
the IP-hash salt explicitly.

The HTTP server listens on `127.0.0.1:8799` by default; set `AGENTCLOCK_HOST`
and `AGENTCLOCK_PORT` to change that, and `AGENTCLOCK_ROOT` when `web/` and
`docs/` are not beside the package (the container sets it). It allows the
`agentclock.andalabx.com` host and the local host/port; adjust the allowed-host
list for another domain.

## Operations

### Usage

Every public tool call is appended to `usage.jsonl` in the state directory with
time, tool, requested timezone, and a salted hash of the caller IP. Page views
and tool calls also go to `analytics.jsonl`. Run
`python3 -m agentclock.usage_report` for totals, counts by tool, unique callers,
and recent calls. Runtime logs are not included in this repository.

### Privacy and telemetry

The service writes operational logs for rate limiting and usage: a salted hash
of the caller IP, the referrer URL with query string, fragment, and userinfo
removed, user agent, timezone, tool, and agent/client metadata. It does not log
prompts, messages, or tool arguments other than the requested timezone. Logs
and state are excluded from this repository; each operational usage log rotates
at 25 MB with one previous segment. The default retention is 30 days
(`AGENTCLOCK_RETENTION_DAYS` overrides it); rows are pruned at service startup
and daily by the daemon. If the hash salt cannot be read or created, IP fields
are left blank rather than using a fixed fallback. See [Privacy](docs/PRIVACY.md).

## Development

Run the unit tests from the repository root:

```
python3 -m unittest discover -s tests -v
```

## Repository layout

- `agentclock/`: the Python package.
  - `clock.py`: the core clock. NTP anchor, median offset, monotonic
    advancement, tiered fallback, and dynamic timezone resolution.
  - `daemon.py`: systemd daemon, ticks every 30 seconds and writes a bounded
    heartbeat log. This is what keeps the clock observed during silence.
  - `mcp_server.py`: the MCP tool definitions and stdio server.
  - `http.py`: the public streamable HTTP MCP server and landing page.
  - `status.py`: `now`, `beats`, and `sync` reader commands.
  - `usage_log.py`, `usage_report.py`, `analytics_report.py`: per-call usage
    logging and its reports.
- `web/`: landing page (`LANDING.html`), favicon, and social images.
- `docs/`: privacy notice, standards, SDG notes, and data/export notes.
- `deploy/`: example systemd user units for the daemon and the HTTP server.
- `Dockerfile`: container image for the HTTP server and stdio server.
- `server.json`: MCP Registry metadata.
- `tests/`: unit tests for NTP quorum, anchor validity, logging privacy, and sync behavior.
- `pyproject.toml`: package metadata, dependencies, and console scripts.

## Documentation

- [Privacy](docs/PRIVACY.md): data collected, retention, and contact.
- [Security](SECURITY.md): vulnerability reporting and scope.
- [Contributing](CONTRIBUTING.md): development, tests, and contribution terms.
- [Standards](docs/STANDARDS.md): NTP/MCP standards used and known limitations.
- [SDG](docs/SDG.md): intended SDG relevance and evidence limits.
- [Data](docs/DATA.md): API response and JSONL log schemas, and export notes.
- [Notice](NOTICE): copyright and brand/site-content scope.

## License

AgentClock is released under the MIT License. See [LICENSE](LICENSE); [NOTICE](NOTICE)
explains the trademark scope.

## Source

https://github.com/andalabx/agentclock-mcp

## Contact

AndaLabX, Nigeria.

For feedback and support email: vera@andalabx.com
