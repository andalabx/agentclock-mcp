import json
import os
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except Exception:
    HAVE_MCP = False


@unittest.skipUnless(HAVE_MCP, "mcp is not installed")
class AgentClockMcpTests(unittest.TestCase):
    def setUp(self):
        from agentclock import mcp_server as mod
        self.mod = mod
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ac = self.mod.ac
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.ac.STATE = os.path.join(self.ac.state_dir(), "agentclock_clock.json")
        self.beat_file = os.path.join(self.ac.state_dir(), "agentclock_heartbeat.jsonl")
        os.makedirs(os.path.dirname(self.beat_file), exist_ok=True)
        p = mock.patch.object(self.mod.usage_log, "log_use", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def test_clock_beats_reads_last_tick(self):
        with open(self.beat_file, "w") as f:
            f.write(json.dumps({"tick": 0, "uptime_seconds": 30}) + "\n")
            f.write(json.dumps({
                "tick": 10000,
                "uptime_seconds": 300000,
                "utc": "2026-12-28T09:15:06+00:00",
            }) + "\n")
        out = json.loads(self.mod.clock_beats())
        self.assertEqual(out["heartbeats"], 10001)
        self.assertEqual(out["uptime_seconds"], 300000)
        self.assertEqual(out["last_beat_utc"], "2026-12-28T09:15:06+00:00")

    def test_clock_sync_reports_persistence_failure(self):
        anchor = {
            "offset": 0.1,
            "sources": [{"host": "test"}],
            "sync_at_utc": "2026-12-28T09:15:06+00:00",
            "persisted": False,
        }
        with mock.patch.object(self.ac, "status", return_value={"has_anchor": False}), \
             mock.patch.object(self.ac, "sync", return_value=anchor):
            out = json.loads(self.mod.clock_sync())
        self.assertFalse(out["synced"])
        self.assertFalse(out["persisted"])
        self.assertIn("reason", out)

    def test_clock_sync_reports_success(self):
        anchor = {
            "offset": 0.1,
            "sources": [{"host": "test"}],
            "sync_at_utc": "2026-12-28T09:15:06+00:00",
            "persisted": True,
        }
        with mock.patch.object(self.ac, "status", return_value={"has_anchor": False}), \
             mock.patch.object(self.ac, "sync", return_value=anchor):
            out = json.loads(self.mod.clock_sync())
        self.assertTrue(out["synced"])
        self.assertTrue(out["persisted"])

    def test_clock_sync_defers_without_claiming_sync(self):
        status = {
            "has_anchor": True,
            "age_seconds": 10,
            "last_sync_offset": 0.1,
            "last_sync_utc": "2026-12-28T09:15:06+00:00",
        }
        with mock.patch.object(self.ac, "status", return_value=status), \
             mock.patch.object(self.ac, "sync") as sync:
            out = json.loads(self.mod.clock_sync())
        self.assertFalse(out["synced"])
        self.assertTrue(out["deferred"])
        sync.assert_not_called()


if __name__ == "__main__":
    unittest.main()
