import importlib.util
import json
import os
import struct
import tempfile
import time
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_core():
    path = os.path.join(ROOT, "agentclock", "clock.py")
    spec = importlib.util.spec_from_file_location("agentclock_time_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AgentClockTimeTests(unittest.TestCase):
    def setUp(self):
        self.ac = load_core()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ac.STATE = os.path.join(self.tmp.name, "state", "agentclock_clock.json")

    def test_sync_creates_state_dir_and_persists(self):
        with mock.patch.object(self.ac, "_ntp_query", return_value=(0.25, 0.01, 1)):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        self.assertTrue(anchor["persisted"])
        self.assertTrue(os.path.exists(self.ac.STATE))
        loaded = self.ac.load_anchor()
        self.assertTrue(loaded["persisted"])
        self.assertAlmostEqual(loaded["offset"], 0.25)

    def test_sync_reports_persistence_failure(self):
        blocker = os.path.join(self.tmp.name, "not_a_dir")
        with open(blocker, "w") as f:
            f.write("x")
        self.ac.STATE = os.path.join(blocker, "agentclock_clock.json")
        with mock.patch.object(self.ac, "_ntp_query", return_value=(0.25, 0.01, 1)):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        self.assertFalse(anchor["persisted"])

    def test_sync_requires_three_samples(self):
        def fake(host):
            if host == "c":
                raise OSError("dead")
            return (0.25, 0.01, 1)
        with mock.patch.object(self.ac, "_ntp_query", side_effect=fake):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        self.assertIsNone(anchor)
        self.assertIn("need 3", self.ac.get_last_sync_error())

    def test_sync_rejects_disagreement(self):
        def fake(host):
            return {"a": 0.0, "b": 10.0, "c": 20.0}[host], 0.01, 1
        with mock.patch.object(self.ac, "_ntp_query", side_effect=fake):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        self.assertIsNone(anchor)
        self.assertIn("quorum", self.ac.get_last_sync_error())

    def test_sync_uses_majority(self):
        def fake(host):
            return {"a": 0.0, "b": 0.0, "c": 0.0, "d": 1800.0, "e": 1800.0}[host], 0.01, 1
        with mock.patch.object(self.ac, "_ntp_query", side_effect=fake):
            anchor = self.ac.sync(servers=["a", "b", "c", "d", "e"])
        self.assertIsNotNone(anchor)
        self.assertAlmostEqual(anchor["offset"], 0.0)
        self.assertEqual(len(anchor["sources"]), 3)

    def test_last_jsonl_record_exact_boundary_and_large_row(self):
        path = os.path.join(self.tmp.name, "beat2.jsonl")
        line1 = json.dumps({"tick": 1})
        line2 = json.dumps({"tick": 2})
        with open(path, "w") as f:
            f.write(line1 + "\n" + line2 + "\n")
        self.assertEqual(self.ac.last_jsonl_record(path, tail_bytes=len(line2) + 1)["tick"], 2)

        big = os.path.join(self.tmp.name, "big.jsonl")
        with open(big, "w") as f:
            f.write(json.dumps({"tick": 7, "pad": "x" * 70000}) + "\n")
        self.assertEqual(self.ac.last_jsonl_record(big)["tick"], 7)

    def test_anchor_boot_id_mismatch_is_rejected(self):
        with mock.patch.object(self.ac, "_ntp_query", return_value=(0.25, 0.01, 1)):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        anchor["boot_id"] = "different-boot"
        with open(self.ac.STATE, "w") as f:
            json.dump(anchor, f)
        self.assertIsNone(self.ac.load_anchor())

    def test_stale_anchor_is_flagged(self):
        with mock.patch.object(self.ac, "_ntp_query", return_value=(0.25, 0.01, 1)):
            anchor = self.ac.sync(servers=["a", "b", "c"])
        anchor["anchor_monotonic"] -= self.ac.STALE_AFTER + 5
        with open(self.ac.STATE, "w") as f:
            json.dump(anchor, f)
        status = self.ac.status()
        self.assertTrue(status["stale"])
        self.assertEqual(status["source"], "ntp+monotonic")

    def test_ntp_rejects_bad_origin_nonce(self):
        ac_mod = self.ac
        class FakeSocket:
            good = False
            def __init__(self):
                self.sent = None
            def settimeout(self, t):
                pass
            def connect(self, addr):
                self.addr = addr
            def send(self, data):
                self.sent = bytes(data)
                return len(data)
            def recv(self, n):
                resp = bytearray(48)
                resp[0] = 0x24
                resp[1] = 1
                resp[24:32] = self.sent[40:48] if self.good else b"\x00" * 8
                ntp = time.time() + ac_mod.NTP_EPOCH_OFFSET
                sec = int(ntp)
                frac = int((ntp - sec) * (2 ** 32))
                struct.pack_into("!II", resp, 32, sec, frac)
                struct.pack_into("!II", resp, 40, sec, frac)
                return bytes(resp)
            def close(self):
                pass

        with mock.patch.object(self.ac.socket, "socket", lambda *a, **k: FakeSocket()):
            with self.assertRaisesRegex(ValueError, "origin nonce mismatch"):
                self.ac._ntp_query("example.com")

        FakeSocket.good = True
        with mock.patch.object(self.ac.socket, "socket", lambda *a, **k: FakeSocket()):
            offset, delay, stratum = self.ac._ntp_query("example.com")
        self.assertLess(abs(offset), 1.0)
        self.assertGreaterEqual(delay, 0.0)
        self.assertEqual(stratum, 1)

    def test_last_jsonl_record_reads_tail(self):
        path = os.path.join(self.tmp.name, "beat.jsonl")
        with open(path, "w") as f:
            for i in range(10000):
                f.write(json.dumps({"tick": i, "pad": "x" * 100}) + "\n")
            f.write(json.dumps({
                "tick": 10000,
                "uptime_seconds": 42,
                "utc": "2026-12-28T09:15:06+00:00",
            }) + "\n")
        rec = self.ac.last_jsonl_record(path)
        self.assertEqual(rec["tick"], 10000)
        self.assertEqual(rec["uptime_seconds"], 42)
        self.assertEqual(rec["utc"], "2026-12-28T09:15:06+00:00")


if __name__ == "__main__":
    unittest.main()
