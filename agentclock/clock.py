#!/usr/bin/env python3
"""AgentClock core: an independently sourced, disciplined wall clock.

The instant is universal. The timezone is a display layer that belongs to the
agent, never to this module. resolve_tz() re-reads the environment on every
call, so an agent's TZ change takes effect immediately without a restart.
An explicit tz argument always wins over the environment.

This does not trust the operating system clock as its source of truth. It
queries NTP servers directly, computes a median offset, sets an anchor as
NTP-derived Unix time, and advances it with a monotonic counter. After the
anchor is set, changes or jumps in the system clock do not move AgentClock.

Physical note: no software generates time. Every clock is a physical oscillator
that drifts. This derives time from external atomic references over NTP and
holds over between syncs with the machine's monotonic counter.
"""
import concurrent.futures, os, json, re, socket, struct, time, datetime, statistics, tempfile
from zoneinfo import ZoneInfo

HOME = os.path.expanduser("~")


def state_dir():
    p = os.environ.get("AGENTCLOCK_STATE_DIR", "").strip()
    if p:
        return os.path.expanduser(p)
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = os.path.expanduser(xdg) if xdg else os.path.join(HOME, ".local", "state")
    return os.path.join(base, "agentclock")


STATE = os.path.join(state_dir(), "agentclock_clock.json")
NTP_EPOCH_OFFSET = 2208988800  # seconds between 1900-01-01 and 1970-01-01
SERVERS = [
    "time.google.com",
    "time.cloudflare.com",
    "pool.ntp.org",
    "time.facebook.com",
    "ntp.ubuntu.com",
]
SYNC_EVERY = 300
STALE_AFTER = 900
MIN_SAMPLES = 3
MIN_AGREE = 2
MAX_DEVIATION = 2.0
MAX_SAMPLE_OFFSET = 86400 * 7

_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")
LAST_SYNC_ERROR = ""


def _boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        return None


def _monotonic_name():
    try:
        time.clock_gettime(time.CLOCK_BOOTTIME)
        return "boottime"
    except (AttributeError, OSError):
        return "monotonic"


def _monotonic():
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return time.monotonic()


def parse_tz(name):
    """Parse an IANA zone, 'UTC', or a +HH:MM offset into a tzinfo. None if bad."""
    if name is None:
        return None
    s = str(name).strip().lstrip(":")
    if not s:
        return None
    if s.upper() in ("UTC", "GMT", "Z", "ETC/UTC", "GMT0"):
        return datetime.timezone.utc
    m = _OFFSET_RE.match(s)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hh, mm = int(m.group(2)), int(m.group(3))
        if hh > 23 or mm > 59:
            return None
        return datetime.timezone(sign * datetime.timedelta(hours=hh, minutes=mm))
    try:
        return ZoneInfo(s)
    except Exception:
        return None


def resolve_tz(tz=None):
    """Resolve the agent's timezone, freshly on every call.

    Order: explicit tz argument, then the TZ environment variable, then the
    system local zone, then UTC. Nothing is cached, so a TZ change takes effect
    on the next call inside the same process.
    """
    if tz:
        z = parse_tz(tz)
        if z:
            return z
    env = os.environ.get("TZ")
    if env:
        z = parse_tz(env)
        if z:
            return z
    try:
        local = datetime.datetime.now().astimezone().tzinfo
        if local is not None:
            return local
    except Exception:
        pass
    return datetime.timezone.utc


def _tz_name(zone):
    return getattr(zone, "key", None) or (zone.tzname(None) if hasattr(zone, "tzname") else "UTC")


def _render(dt, zone):
    """Format a localized datetime with a readable zone abbreviation."""
    abbr = dt.tzname() or _tz_name(zone)
    return dt.strftime("%a %Y-%m-%d %H:%M:%S ") + abbr


def now_local(tz=None):
    """NTP-derived instant rendered in the resolved zone."""
    zone = resolve_tz(tz)
    return datetime.datetime.fromtimestamp(now_unix(), zone)


def _ntp_query(host, timeout=3.0):
    """Return (offset, delay, stratum) measured against the system clock."""
    pkt = bytearray(48)
    pkt[0] = 0x23  # LI=0, VN=4, mode=3 (client)
    nonce = os.urandom(8)
    pkt[40:48] = nonce
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.connect((host, 123))
        t1 = time.time()
        s.send(bytes(pkt))
        data = s.recv(1024)
        t4 = time.time()
        if len(data) < 48:
            raise ValueError("short reply")
        first = data[0]
        if ((first >> 6) & 0x03) == 3:
            raise ValueError("server is unsynchronized")
        w = struct.unpack("!12I", data[:48])
        mode = first & 0x07
        stratum = data[1]
        if mode != 4 or not (1 <= stratum <= 15):
            raise ValueError(f"bad mode/stratum mode={mode} stratum={stratum}")
        if data[24:32] != nonce:
            raise ValueError("origin nonce mismatch")
        t2 = w[8] + w[9] / 2 ** 32
        t3 = w[10] + w[11] / 2 ** 32
        if t3 <= NTP_EPOCH_OFFSET:
            raise ValueError("bad transmit timestamp")
        t2 -= NTP_EPOCH_OFFSET
        t3 -= NTP_EPOCH_OFFSET
        offset = ((t2 - t1) + (t3 - t4)) / 2.0
        delay = (t4 - t1) - (t3 - t2)
        if delay < 0:
            raise ValueError("negative delay")
        return offset, delay, stratum
    finally:
        s.close()


def sync(servers=None):
    """Query servers, require a quorum, write a new disciplined anchor."""
    global LAST_SYNC_ERROR
    servers = list(servers or SERVERS)
    samples = []
    if servers:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(servers))) as pool:
            futs = {pool.submit(_ntp_query, host): host for host in servers}
            for fut in concurrent.futures.as_completed(futs):
                host = futs[fut]
                try:
                    off, delay, stratum = fut.result()
                except Exception:
                    continue
                if delay < 0 or abs(off) > MAX_SAMPLE_OFFSET:
                    continue
                samples.append({"host": host, "offset": off, "delay": delay,
                                "stratum": stratum})
    if len(samples) < MIN_SAMPLES:
        LAST_SYNC_ERROR = f"only {len(samples)} of {len(servers)} NTP servers responded; need {MIN_SAMPLES}"
        return None
    offsets = [float(s["offset"]) for s in samples]
    med = statistics.median(offsets)
    kept = [s for s in samples if abs(float(s["offset"]) - med) <= MAX_DEVIATION]
    if len(kept) < MIN_AGREE:
        LAST_SYNC_ERROR = "NTP quorum failed: fewer than two sources agree within 2s"
        return None
    offset = statistics.median([float(s["offset"]) for s in kept])
    mono = _monotonic()
    sys_now = time.time()
    anchor = {
        "anchor_ntp_unix": sys_now + offset,
        "anchor_monotonic": mono,
        "offset": offset,
        "sources": kept,
        "sync_at_system": sys_now,
        "sync_at_utc": datetime.datetime.fromtimestamp(
            sys_now + offset, datetime.timezone.utc).isoformat(),
        "boot_id": _boot_id(),
        "monotonic_clock": _monotonic_name(),
    }
    anchor["persisted"] = True
    state_dir = os.path.dirname(STATE)
    try:
        os.makedirs(state_dir, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".agentclock_clock.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(anchor, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, STATE)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        anchor["persisted"] = False
    LAST_SYNC_ERROR = ""
    return anchor


def get_last_sync_error():
    return LAST_SYNC_ERROR


def _valid_anchor(a):
    if not isinstance(a, dict):
        return False
    for key in ("anchor_ntp_unix", "anchor_monotonic", "offset"):
        v = a.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return False
    if a.get("monotonic_clock") != _monotonic_name():
        return False
    if a.get("boot_id") != _boot_id():
        return False
    sources = a.get("sources", [])
    if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
        return False
    now_mono = _monotonic()
    if a["anchor_monotonic"] < 0 or a["anchor_monotonic"] > now_mono + 1.0:
        return False
    return True


def load_anchor():
    try:
        with open(STATE) as f:
            a = json.load(f)
    except Exception:
        return None
    return a if _valid_anchor(a) else None


def _last_jsonl_in_window(path, window):
    try:
        size = os.path.getsize(path)
        start = max(0, size - window)
        with open(path, "rb") as f:
            prev = b"\n"
            if start > 0:
                f.seek(start - 1)
                prev = f.read(1)
            f.seek(start)
            data = f.read()
    except OSError:
        return None
    lines = [line for line in data.splitlines() if line.strip()]
    if start > 0 and prev != b"\n" and lines:
        lines = lines[1:]
    for line in reversed(lines):
        try:
            obj = json.loads(line.decode("utf-8", "replace"))
        except Exception:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def last_jsonl_record(path, tail_bytes=65536):
    """Return the last valid JSON object in a JSONL file, reading only its tail."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    window = max(1, tail_bytes)
    while True:
        rec = _last_jsonl_in_window(path, window)
        if rec is not None:
            return rec
        if window >= size:
            return None
        window = min(size, window * 4)


def now_with_source():
    """Return (unix_time, source_tier). Tier 1 ntp+monotonic, tier 2 system."""
    a = load_anchor()
    if not a:
        return time.time(), "system"
    try:
        return (a["anchor_ntp_unix"] + (_monotonic() - a["anchor_monotonic"]),
                "ntp+monotonic")
    except (KeyError, TypeError):
        return time.time(), "system"


def now_unix():
    """Best-available Unix time from the active tier."""
    return now_with_source()[0]


def now_utc():
    return datetime.datetime.fromtimestamp(now_unix(), datetime.timezone.utc)


def status(tz=None):
    """Timezone-neutral status. The instant is UTC/unix; local is the agent zone."""
    a = load_anchor()
    sys_now = time.time()
    ac, source = now_with_source()
    zone = resolve_tz(tz)
    local_dt = datetime.datetime.fromtimestamp(ac, zone)
    out = {
        "source": source,
        "has_anchor": bool(a),
        "utc": datetime.datetime.fromtimestamp(
            ac, datetime.timezone.utc).isoformat(),
        "unix": int(ac),
        "timezone": _tz_name(zone),
        "local": local_dt.isoformat(),
        "local_display": _render(local_dt, zone),
        "system_utc": datetime.datetime.fromtimestamp(
            sys_now, datetime.timezone.utc).isoformat(),
        "offset_from_system_seconds": round(ac - sys_now, 3),
    }
    if a:
        out["last_sync_utc"] = a.get("sync_at_utc")
        out["last_sync_offset"] = round(float(a.get("offset", 0)), 4)
        out["sources"] = [s.get("host", "") for s in a.get("sources", [])]
        age = max(0, int(_monotonic() - a["anchor_monotonic"]))
        out["age_seconds"] = age
        out["stale"] = age > STALE_AFTER
        out["stale_after_seconds"] = STALE_AFTER
    return out


def main():
    import sys
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    tz = args[1] if len(args) > 1 else None
    if cmd == "sync":
        a = sync()
        if not a:
            print("sync failed: " + (get_last_sync_error() or "no NTP source reachable"))
            raise SystemExit(1)
        print(json.dumps({
            "offset": round(a["offset"], 4),
            "sources": [s["host"] for s in a["sources"]],
            "utc": a["sync_at_utc"],
        }, indent=2))
    elif cmd == "now":
        print(_render(now_local(tz), resolve_tz(tz)))
    else:
        print(json.dumps(status(tz), indent=2))


if __name__ == "__main__":
    main()
