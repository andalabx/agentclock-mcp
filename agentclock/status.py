#!/usr/bin/env python3
"""Read AgentClock continuous state.

Usage:
  python -m agentclock.status now
  python -m agentclock.status beats
  python -m agentclock.status sync
"""
import os, json, sys
from . import clock as ac

NOW = os.path.join(ac.state_dir(), "agentclock_now.json")
BEATS = os.path.join(ac.state_dir(), "agentclock_heartbeat.jsonl")


def humanize(s):
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s//60}m{s%60:02d}s"
    if s < 86400:
        return f"{s//3600}h{(s%3600)//60:02d}m"
    return f"{s//86400}d{(s%86400)//3600}h"


def latest_snapshot():
    try:
        with open(NOW) as f:
            return json.load(f)
    except Exception:
        return None


def beat_count():
    rec = ac.last_jsonl_record(BEATS)
    if not rec:
        return 0
    try:
        return int(rec.get("tick")) + 1
    except (TypeError, ValueError):
        return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "now"
    s = latest_snapshot()
    if cmd == "now":
        print(json.dumps(s, indent=2) if s else "AgentClock daemon has no snapshot yet.")
    elif cmd == "beats":
        n = beat_count()
        print(f"heartbeats recorded: {n}")
        if s:
            print(f"daemon uptime: {humanize(s.get('uptime_seconds', 0))}")
    elif cmd == "sync":
        a = ac.sync()
        persisted = bool(a.get("persisted", True)) if a else False
        out = {
            "synced": bool(a) and persisted,
            "persisted": persisted,
            "offset": round(a["offset"], 4) if a else None,
            "sources": [s["host"] for s in a["sources"]] if a else [],
        }
        if not a:
            out["reason"] = ac.get_last_sync_error() or "no NTP source reachable"
        elif not persisted:
            out["reason"] = "NTP responded but the anchor could not be persisted; check state-directory permissions"
        print(json.dumps(out, indent=2))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
