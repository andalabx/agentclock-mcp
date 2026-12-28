#!/usr/bin/env python3
"""AgentClock MCP server.

Exposes the independent AgentClock to any MCP-capable agent over stdio.
Tools: clock_now, clock_status, clock_sync, clock_gap, clock_beats.
"""
import os, json, threading, time, datetime

from . import clock as ac
from . import usage_log

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("agentclock")
_SYNC_LOCK = threading.Lock()


def _client_identity(ctx):
    """Read the MCP client's self-reported clientInfo from the handshake."""
    try:
        params = ctx.session.client_params
        info = getattr(params, "client_info", None) if params else None
        if info is None:
            return "", ""
        return str(getattr(info, "name", "") or ""), str(getattr(info, "version", "") or "")
    except Exception:
        return "", ""


class AgentIdentityMiddleware:
    """Set the calling agent's name/version for the duration of each request."""

    async def __call__(self, ctx, call_next):
        name, version = _client_identity(ctx)
        usage_log.set_agent(name, version)
        return await call_next(ctx)


# User middleware runs inside SDK built-ins. It sees the connection-scoped
# session, so clientInfo from the initialize handshake is available here.
mcp.middleware.append(AgentIdentityMiddleware())


def _validated_status(tz=""):
    """Return status JSON, or a clear error if a supplied tz is not valid.

    An empty tz means 'use the caller's local zone' and is allowed. A non-empty
    tz must parse as an IANA zone, 'UTC', or a +HH:MM offset; otherwise the
    caller would silently get the server zone and could mistake it for a valid
    conversion.
    """
    if tz and (len(str(tz)) > 64 or not ac.parse_tz(tz)):
        return json.dumps({
            "error": "invalid_timezone",
            "tz": str(tz)[:64],
            "message": "Use an IANA zone (e.g. Africa/Lagos), UTC, or a +HH:MM offset.",
        }, indent=2)
    return json.dumps(ac.status(tz or None), indent=2)


@mcp.tool()
def clock_now(tz: str = "") -> str:
    """Current NTP-derived instant from AgentClock.

    The instant is universal (UTC and Unix). The 'local' rendering uses the
    caller's timezone. Pass an IANA zone like 'America/New_York', a +HH:MM
    offset, or leave empty to use the server's local zone. Returns source tier,
    offset, NTP sources, and UTC. Time is public; no API key is needed.
    """
    usage_log.log_use("clock_now", tz)
    return _validated_status(tz)


@mcp.tool()
def clock_status(tz: str = "") -> str:
    """Alias for clock_now; returns the same status payload."""
    usage_log.log_use("clock_status", tz)
    return _validated_status(tz)


@mcp.tool()
def clock_sync() -> str:
    """Re-sync against external NTP sources and re-anchor the clock.

    Use when the clock is stale or you need a fresh NTP-derived reference.
    Returns the measured offset and the sources that responded. If the clock
    was synced in the last 60 seconds, returns the current anchor without
    querying NTP, to protect the shared clock from repeated forced re-anchors.
    """
    usage_log.log_use("clock_sync")
    with _SYNC_LOCK:
        st = ac.status()
        age = st.get("age_seconds")
        if st.get("has_anchor") and age is not None and 0 <= age < 60:
            return json.dumps({
                "synced": False,
                "deferred": True,
                "reason": "anchor synced in the last 60s; reusing it",
                "offset": st.get("last_sync_offset", 0),
                "utc": st.get("last_sync_utc"),
            }, indent=2)
        a = ac.sync()
    if not a:
        return json.dumps({"synced": False, "reason": ac.get_last_sync_error() or "no NTP source reachable"})
    persisted = bool(a.get("persisted", True))
    out = {
        "synced": persisted,
        "persisted": persisted,
        "offset": round(a["offset"], 4),
        "sources": [s["host"] for s in a["sources"]],
        "utc": a["sync_at_utc"],
    }
    if not persisted:
        out["reason"] = "NTP responded but the anchor could not be written to the state directory; check permissions"
    return json.dumps(out, indent=2)


@mcp.tool()
def clock_gap() -> str:
    """Time since this caller's previous AgentClock tool call, in their own session."""
    usage_log.log_use("clock_gap")
    sec = usage_log.get_last_gap()
    if sec is None or sec < 0:
        return "no previous AgentClock call observed in this session"
    s = int(sec)
    h = f"{s//3600}h{(s%3600)//60:02d}m" if s >= 3600 else (
        f"{s//60}m{s%60:02d}s" if s >= 60 else f"{s}s")
    return f"time since your last AgentClock call: {h}"


@mcp.tool()
def clock_beats() -> str:
    """AgentClock daemon heartbeat count and uptime, proving it is running."""
    usage_log.log_use("clock_beats")
    beat_file = os.path.join(ac.state_dir(), "agentclock_heartbeat.jsonl")
    rec = ac.last_jsonl_record(beat_file)
    if not rec:
        return json.dumps({"heartbeats": 0, "note": "no heartbeat log yet"})
    try:
        n = int(rec.get("tick")) + 1
    except (TypeError, ValueError):
        return json.dumps({"heartbeats": 0, "note": "heartbeat log has no tick counter"})
    out = {"heartbeats": n, "heartbeats_scope": "since_daemon_start"}
    if rec.get("uptime_seconds") is not None:
        out["uptime_seconds"] = rec.get("uptime_seconds")
    if rec.get("utc"):
        out["last_beat_utc"] = rec.get("utc")
        try:
            last = datetime.datetime.fromisoformat(str(rec["utc"]).replace("Z", "+00:00")).timestamp()
            age = max(0, int(time.time() - last))
            out["last_beat_age_seconds"] = age
            out["alive"] = age <= 90
        except Exception:
            pass
    return json.dumps(out, indent=2)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
