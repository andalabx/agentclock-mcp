#!/usr/bin/env python3
"""AgentClock daemon: NTP-anchored clock sourced from external atomic time.

Runs independently of messages. On start and every SYNC_EVERY seconds it re-syncs
against multiple NTP servers, then advances an anchored time with a monotonic
counter so system-clock changes cannot move it. Ticks into a live snapshot and
a bounded append-only heartbeat log. Runs under systemd --user.
"""
import os, sys, json, time, datetime, tempfile
from . import clock as ac
from . import usage_log

STATE_DIR = ac.state_dir()
NOW_FILE = os.path.join(STATE_DIR, "agentclock_now.json")
BEAT_FILE = os.path.join(STATE_DIR, "agentclock_heartbeat.jsonl")
INTERVAL = 30
MAX_LINES = 5000


def trim_log():
    try:
        with open(BEAT_FILE, "r") as f:
            lines = f.readlines()
        if len(lines) <= MAX_LINES:
            return
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(BEAT_FILE),
                                      prefix=".agentclock_heartbeat.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.writelines(lines[-MAX_LINES:])
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, BEAT_FILE)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except OSError:
        pass


def warn_unpersisted(anchor):
    if anchor and not anchor.get("persisted", True):
        print("AgentClock warning: NTP sync could not persist the anchor; check state-directory permissions", file=sys.stderr)


def main():
    boot_mono = time.monotonic()
    trim_log()
    usage_log.prune_logs()
    a = ac.sync()  # establish anchor from external sources at startup
    warn_unpersisted(a)
    n = 0
    while True:
        u = ac.now_unix()
        dt = datetime.datetime.fromtimestamp(u, datetime.timezone.utc)
        st = ac.status()
        zone = ac.resolve_tz()  # daemon's own zone; consumers may pass their own
        local_dt = datetime.datetime.fromtimestamp(u, zone)
        rec = {
            "tick": n,
            "uptime_seconds": int(time.monotonic() - boot_mono),
            "utc": dt.isoformat(),
            "local": local_dt.isoformat(),
            "local_display": ac._render(local_dt, zone),
            "timezone": ac._tz_name(zone),
            "unix": int(u),
            "source": st.get("source"),
            "offset_from_system_seconds": st.get("offset_from_system_seconds"),
            "sources": st.get("sources", []),
            "anchor_age_seconds": st.get("age_seconds"),
            "pid": os.getpid(),
        }
        try:
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(NOW_FILE),
                                          prefix=".agentclock_now.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(rec, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, NOW_FILE)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            with open(BEAT_FILE, "a") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        n += 1
        if n % 100 == 0:
            trim_log()
        if n % (ac.SYNC_EVERY // INTERVAL) == 0:
            warn_unpersisted(ac.sync())  # periodic re-anchor limits monotonic drift
        if n % (86400 // INTERVAL) == 0:
            usage_log.prune_logs()
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
