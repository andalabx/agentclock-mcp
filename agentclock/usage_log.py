"""Shared AgentClock analytics and tool-call logging.

Three append-only JSONL files live in the state directory:
  usage.jsonl    - tool calls only (ts, utc, tool, tz, client). Kept for compatibility.
  analytics.jsonl - unified events: page_view, copy_click, tool_call.
  blocked.jsonl  - blocked requests.

The HTTP server sets CLIENT and SOURCE from each request via ContextVars so
concurrent requests stay separate. Both the MCP tools and the HTTP server
import this module normally, so they share ONE module instance and the
ContextVars set in middleware are visible inside the tool functions.
Logging is fail-open for write errors: a write error never breaks a clock call.
"""
import os, json, time, datetime, hashlib, sys, threading, tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlparse

try:
    import fcntl
except ImportError:
    fcntl = None

def _state_dir():
    p = os.environ.get("AGENTCLOCK_STATE_DIR", "").strip()
    if p:
        return os.path.expanduser(p)
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = os.path.expanduser(xdg) if xdg else os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "agentclock")


STATE_DIR = _state_dir()
LOG = os.path.join(STATE_DIR, "usage.jsonl")
ANALYTICS = os.path.join(STATE_DIR, "analytics.jsonl")
BLOCKED = os.path.join(STATE_DIR, "blocked.jsonl")
try:
    RETENTION_DAYS = max(1, int(os.environ.get("AGENTCLOCK_RETENTION_DAYS", "30")))
except ValueError:
    RETENTION_DAYS = 30
SALT_FILE = os.path.join(STATE_DIR, "agentclock_salt")
_SALT = None
_SALT_FAILED = False
_SALT_LOCK = threading.Lock()
_LAST_CALL_LOCK = threading.Lock()
_LOG_LOCK = threading.RLock()
_LAST_PRUNE = 0.0
MAX_FIELD = 512
MAX_TZ = 64
MAX_SOURCE = 128
MAX_AGENT = 128
MAX_SESSION = 128
MAX_LOG_BYTES = 25 * 1024 * 1024
CLIENT = ContextVar("agentclock_client", default="")
SOURCE = ContextVar("agentclock_source", default="")
AGENT = ContextVar("agentclock_agent", default="")
AGENT_VERSION = ContextVar("agentclock_agent_version", default="")
SESSION = ContextVar("agentclock_session", default="")
LAST_GAP = ContextVar("agentclock_last_gap", default=-1.0)

# In-memory, process-local "last call" times keyed by caller. Never written to
# disk and never read from the host's own session state.
_LAST_CALL = {}
_MAX_CALLERS = 10000


def set_client(value):
    CLIENT.set(hash_ip(value))


def set_source(value):
    SOURCE.set(str(value or "")[:MAX_SOURCE])


def set_agent(name, version=""):
    AGENT.set(str(name or "")[:MAX_AGENT])
    AGENT_VERSION.set(str(version or "")[:MAX_AGENT])


def set_session(value):
    SESSION.set(str(value or "")[:MAX_SESSION])


def _caller_key():
    """Identify the caller for gap scoping, most specific first."""
    sid = SESSION.get()
    if sid:
        return "s:" + sid
    agent = AGENT.get()
    client = CLIENT.get()
    if agent or client:
        return "a:" + agent + "|" + client
    return "anon"


def source_of(referrer):
    """Attribute a request source from its Referer header."""
    r = (referrer or "").strip()
    if not r:
        return "direct"
    try:
        host = (urlparse(r).hostname or "").lower()[:MAX_SOURCE]
    except Exception:
        return "other"
    if not host:
        return "other"
    if host in ("agentclock.andalabx.com", "andalabx.com", "www.andalabx.com"):
        return "internal"
    if host == "news.ycombinator.com" or host.endswith(".news.ycombinator.com"):
        return "hn"
    if host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com") or host == "t.co":
        return "twitter"
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "linkedin"
    if host == "reddit.com" or host.endswith(".reddit.com"):
        return "reddit"
    if host.endswith(".google.com") or host == "google.com":
        return "google"
    if host.endswith(".bing.com"):
        return "bing"
    if host.endswith(".duckduckgo.com"):
        return "duckduckgo"
    return host


def _get_salt():
    global _SALT, _SALT_FAILED
    if _SALT:
        return _SALT
    env = os.environ.get("AGENTCLOCK_HASH_SALT", "").strip()
    if env:
        _SALT = env
        return _SALT
    if _SALT_FAILED:
        return None
    with _SALT_LOCK:
        if _SALT:
            return _SALT
        if _SALT_FAILED:
            return None
        try:
            os.makedirs(os.path.dirname(SALT_FILE), exist_ok=True, mode=0o700)
            lock_fd = os.open(SALT_FILE + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(lock_fd, "a+") as lock_f:
                if fcntl:
                    fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
                try:
                    salt = ""
                    if os.path.exists(SALT_FILE):
                        if os.path.islink(SALT_FILE):
                            raise OSError("salt path is a symlink")
                        with open(SALT_FILE) as f:
                            salt = f.read().strip()
                        os.chmod(SALT_FILE, 0o600)
                    if len(salt) < 32:
                        salt = os.urandom(32).hex()
                        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(SALT_FILE),
                                                    prefix=".agentclock_salt.", suffix=".tmp")
                        try:
                            with os.fdopen(fd, "w") as f:
                                f.write(salt)
                                f.flush()
                                os.fsync(f.fileno())
                            os.replace(tmp, SALT_FILE)
                        except Exception:
                            try:
                                os.unlink(tmp)
                            except OSError:
                                pass
                            raise
                    _SALT = salt
                finally:
                    if fcntl:
                        fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
        except OSError as e:
            _SALT_FAILED = True
            print(f"AgentClock warning: IP hash salt unavailable ({e}); IP fields will be blank", file=sys.stderr)
            return None
        return _SALT


def hash_ip(value):
    v = str(value or "").strip()
    if not v:
        return ""
    salt = _get_salt()
    if not salt:
        return ""
    return hashlib.sha256((salt + ":" + v).encode("utf-8")).hexdigest()[:32]


def clean_referrer(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        p = urlparse(raw)
        if not p.scheme or not p.hostname:
            return ""
        host = p.hostname.lower()
        try:
            if p.port:
                host = f"{host}:{p.port}"
        except ValueError:
            return ""
        return f"{p.scheme}://{host}{p.path}"[:500]
    except Exception:
        return ""


@contextmanager
def _file_lock(path):
    with _LOG_LOCK:
        lock_path = path + ".lock"
        lf = None
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            lf = open(lock_path, "a+")
            if fcntl:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        except OSError:
            if lf is not None:
                try:
                    lf.close()
                except OSError:
                    pass
            lf = None
        try:
            yield
        finally:
            if lf is not None:
                try:
                    if fcntl:
                        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                finally:
                    lf.close()


def _append(path, rec):
    try:
        with _file_lock(path):
            if os.path.exists(path) and os.path.getsize(path) >= MAX_LOG_BYTES:
                os.replace(path, path + ".1")
            with open(path, "a") as f:
                f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def append_blocked(rec):
    _append(BLOCKED, rec)


def _load(path):
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        pass
    except OSError:
        pass
    return rows


def _row_ts(rec):
    v = rec.get("ts")
    if isinstance(v, (int, float)):
        return float(v)
    u = rec.get("utc")
    if isinstance(u, str):
        try:
            return datetime.datetime.fromisoformat(u.replace("Z", "+00:00")).timestamp()
        except Exception:
            return None
    return None


def _prune_file(path, cutoff):
    try:
        with _file_lock(path):
            rows = _load(path)
            if not rows:
                return 0
            kept = []
            for r in rows:
                ts = _row_ts(r)
                if ts is None or ts >= cutoff:
                    kept.append(r)
            if len(kept) == len(rows):
                return 0
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".",
                                          prefix=os.path.basename(path) + ".", suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as f:
                    for r in kept:
                        f.write(json.dumps(r) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                return 0
            return len(rows) - len(kept)
    except OSError:
        return 0


def prune_logs(days=None):
    days = RETENTION_DAYS if days is None else max(1, int(days))
    cutoff = time.time() - days * 86400
    removed = 0
    for path in (LOG, ANALYTICS, BLOCKED):
        removed += _prune_file(path, cutoff)
        removed += _prune_file(path + ".1", cutoff)
    return removed


def maybe_prune():
    global _LAST_PRUNE
    now = time.time()
    if now - _LAST_PRUNE < 86400:
        return 0
    _LAST_PRUNE = now
    return prune_logs()


def log_event(event, **fields):
    """Append one unified analytics event."""
    now = time.time()
    rec = {
        "ts": now,
        "utc": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat(),
        "event": str(event),
        "client": CLIENT.get(),
        "source": SOURCE.get(),
        "agent": AGENT.get(),
        "agent_version": AGENT_VERSION.get(),
    }
    rec.update(fields)
    for k, v in list(rec.items()):
        if isinstance(v, str) and len(v) > MAX_FIELD:
            rec[k] = v[:MAX_FIELD]
    _append(ANALYTICS, rec)
    return rec


def log_use(tool, tz=""):
    """Log a tool call to both the legacy file and the unified stream.

    Also records this caller's last-call time in memory and stashes the gap
    since their previous call in LAST_GAP. Both are process-local and keyed by
    caller, so clock_gap can report idle time without reading host sessions.
    """
    now = time.time()
    key = _caller_key()
    with _LAST_CALL_LOCK:
        prev = _LAST_CALL.get(key)
        gap = max(0.0, now - prev) if prev is not None else -1.0
        LAST_GAP.set(gap)
        _LAST_CALL[key] = now
        if len(_LAST_CALL) > _MAX_CALLERS:  # bound memory from one-off callers
            cutoff = now - 86400
            for k in [k for k, v in _LAST_CALL.items() if v < cutoff]:
                _LAST_CALL.pop(k, None)
            if len(_LAST_CALL) > _MAX_CALLERS:
                for k in list(_LAST_CALL)[: len(_LAST_CALL) - _MAX_CALLERS]:
                    _LAST_CALL.pop(k, None)
    tool_clean = str(tool)[:64]
    tz_clean = str(tz or "")[:MAX_TZ]
    rec = {
        "ts": now,
        "utc": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat(),
        "tool": tool_clean,
        "tz": tz_clean,
        "client": CLIENT.get(),
    }
    _append(LOG, rec)
    log_event("tool_call", tool=tool_clean, tz=tz_clean)
    return rec


def get_last_gap():
    """Seconds since this caller's previous tool call, or -1 if first call."""
    return LAST_GAP.get()


def load():
    """Legacy tool-call rows."""
    return _load(LOG)


def load_analytics():
    """Unified event rows."""
    return _load(ANALYTICS)


def counts():
    from collections import Counter
    rows = load()
    by_tool = Counter(r.get("tool", "?") for r in rows)
    by_client = Counter(r.get("client", "") or "(unknown)" for r in rows)
    return {
        "total": len(rows),
        "by_tool": dict(by_tool),
        "unique_clients": len(by_client),
        "by_client": dict(by_client),
    }
