import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_usage_log():
    path = os.path.join(ROOT, "agentclock", "usage_log.py")
    spec = importlib.util.spec_from_file_location("usage_log_test", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load usage_log.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class UsageLogPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.ul = load_usage_log()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_hash_ip_is_salted_and_short(self):
        self.ul._SALT = "test-salt"
        raw = "203.0.113.5"
        hashed = self.ul.hash_ip(raw)
        self.assertNotEqual(hashed, raw)
        self.assertNotIn(raw, hashed)
        self.assertEqual(len(hashed), 32)
        self.assertEqual(hashed, self.ul.hash_ip(raw))

    def test_clean_referrer_strips_query_fragment_and_userinfo(self):
        self.assertEqual(
            self.ul.clean_referrer("https://example.com/a?x=1#frag"),
            "https://example.com/a",
        )
        self.assertEqual(
            self.ul.clean_referrer("https://alice:secret@example.com/a"),
            "https://example.com/a",
        )
        self.assertEqual(self.ul.clean_referrer(""), "")

    def test_salt_empty_file_is_replaced(self):
        self.ul.SALT_FILE = os.path.join(self.tmp.name, "state", "agentclock_salt")
        os.makedirs(os.path.dirname(self.ul.SALT_FILE), exist_ok=True)
        open(self.ul.SALT_FILE, "w").close()
        self.ul._SALT = None
        self.ul._SALT_FAILED = False
        salt = self.ul._get_salt()
        self.assertGreaterEqual(len(salt), 32)
        with open(self.ul.SALT_FILE) as f:
            self.assertEqual(f.read().strip(), salt)

    def test_salt_failure_fails_closed(self):
        blocker = os.path.join(self.tmp.name, "blocker")
        with open(blocker, "w") as f:
            f.write("x")
        self.ul.SALT_FILE = os.path.join(blocker, "agentclock_salt")
        self.ul._SALT = None
        self.ul._SALT_FAILED = False
        self.assertEqual(self.ul.hash_ip("203.0.113.5"), "")

    def test_log_event_caps_fields(self):
        self.ul.ANALYTICS = os.path.join(self.tmp.name, "analytics.jsonl")
        self.ul._SALT = "test-salt"
        self.ul.set_client("203.0.113.5")
        self.ul.log_event("tool_call", tz="x" * 2000000)
        with open(self.ul.ANALYTICS) as f:
            row = json.loads(f.readline())
        self.assertLessEqual(len(row["tz"]), self.ul.MAX_FIELD)

    def test_append_rotates_at_size_cap(self):
        self.ul.LOG = os.path.join(self.tmp.name, "usage.jsonl")
        self.ul.MAX_LOG_BYTES = 100
        self.ul._append(self.ul.LOG, {"tool": "a" * 200})
        self.ul._append(self.ul.LOG, {"tool": "b" * 200})
        self.assertTrue(os.path.exists(self.ul.LOG + ".1"))
        with open(self.ul.LOG + ".1") as f:
            self.assertIn("a" * 200, f.read())
        with open(self.ul.LOG) as f:
            self.assertIn("b" * 200, f.read())

    def test_prune_preserves_concurrent_appends(self):
        self.ul.LOG = os.path.join(self.tmp.name, "usage.jsonl")
        self.ul.ANALYTICS = os.path.join(self.tmp.name, "analytics.jsonl")
        self.ul.BLOCKED = os.path.join(self.tmp.name, "blocked.jsonl")
        now = time.time()
        with open(self.ul.LOG, "w") as f:
            f.write(json.dumps({"ts": now - 40 * 86400, "tool": "old"}) + "\n")
        barrier = threading.Barrier(3)

        def append_range(start):
            barrier.wait()
            for i in range(start, start + 50):
                self.ul._append(self.ul.LOG, {"ts": now, "tool": f"new{i}"})

        def prune():
            barrier.wait()
            self.ul.prune_logs(30)

        threads = [
            threading.Thread(target=append_range, args=(0,)),
            threading.Thread(target=append_range, args=(50,)),
            threading.Thread(target=prune),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with open(self.ul.LOG) as f:
            rows = [json.loads(line) for line in f if line.strip()]
        new_rows = [r for r in rows if str(r.get("tool", "")).startswith("new")]
        self.assertEqual(len(new_rows), 100)
        self.assertFalse(any(r.get("tool") == "old" for r in rows))

    def test_prune_logs_removes_old_rows(self):
        self.ul.LOG = os.path.join(self.tmp.name, "usage.jsonl")
        self.ul.ANALYTICS = os.path.join(self.tmp.name, "analytics.jsonl")
        self.ul.BLOCKED = os.path.join(self.tmp.name, "blocked.jsonl")
        now = time.time()
        old = now - 40 * 86400
        with open(self.ul.LOG, "w") as f:
            f.write(json.dumps({"ts": old, "tool": "old"}) + "\n")
            f.write(json.dumps({"ts": now, "tool": "new"}) + "\n")
        with open(self.ul.ANALYTICS, "w") as f:
            f.write(json.dumps({"ts": old, "event": "old"}) + "\n")
            f.write(json.dumps({"ts": now, "event": "new"}) + "\n")
        with open(self.ul.BLOCKED, "w") as f:
            f.write(json.dumps({"utc": datetime.fromtimestamp(old, timezone.utc).isoformat(), "path": "/old"}) + "\n")
            f.write(json.dumps({"utc": datetime.fromtimestamp(now, timezone.utc).isoformat(), "path": "/new"}) + "\n")
        removed = self.ul.prune_logs(30)
        self.assertEqual(removed, 3)
        for path in (self.ul.LOG, self.ul.ANALYTICS, self.ul.BLOCKED):
            with open(path) as f:
                rows = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
