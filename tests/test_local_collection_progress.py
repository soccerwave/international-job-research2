import tempfile
import json
from email.utils import format_datetime
from unittest.mock import patch
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from src.runtime.local_collection_progress import Progress
from src.sources.shared.euraxess_local_transport import AccessGuard, LocalAccessStopped, cooldown_until

def record(key):
    return {"source":{"source_job_id":key,"retrieved_at":"2026-12-12T12:00:00+00:00"},
            "dates":{"deadline_at":None},"description":{"full_jd":None}}

class Tests(unittest.TestCase):
    def test_checkpoint_and_queue(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"progress.json"
            p = Progress(path)
            p.record("NL",[record("1")],True)
            p.record("DE",[record("2")],False)
            p = Progress(path)
            self.assertFalse(p.due("NL"))
            self.assertTrue(p.due("DE"))
            self.assertEqual(len(p.pending(1)),1)
            p.resolved(record("1"))
            self.assertEqual(len(Progress(path).pending(5)),1)
    def test_retry_after(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(cooldown_until("172800",now),now+timedelta(days=2))
        self.assertEqual(cooldown_until(None,now),now+timedelta(hours=1))
        self.assertEqual(cooldown_until("60",now),now+timedelta(seconds=60))
        self.assertEqual(cooldown_until(None,now,3),now+timedelta(hours=4))
        self.assertEqual(cooldown_until("invalid",now,99),now+timedelta(hours=24))
        rounded = now.replace(microsecond=0)
        target = rounded+timedelta(minutes=20)
        self.assertEqual(cooldown_until(format_datetime(target,usegmt=True),rounded),target)
    def test_guard_persists(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            guard = AccessGuard(path)
            guard.check()
            with self.assertRaises(LocalAccessStopped):
                guard.observe(SimpleNamespace(status=429,headers={"retry-after":"3600"}))
            with self.assertRaises(LocalAccessStopped):
                AccessGuard(path).check()
    def test_telemetry_and_backoff(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            guard = AccessGuard(path)
            with patch("src.sources.shared.euraxess_local_transport.time.sleep"):
                guard.before_request()
            with self.assertRaises(LocalAccessStopped):
                guard.observe(SimpleNamespace(status=429,headers={}))
            info = json.loads(path.read_text())
            self.assertEqual(info["history"][0]["requests_since_limit"],1)
            self.assertEqual(info["policy"],"LOCAL_BACKOFF")
            self.assertIsNone(info["retry_after_raw"])
            with self.assertRaises(LocalAccessStopped):
                guard.observe(SimpleNamespace(status=429,headers={"retry-after":"120"}))
            info = json.loads(path.read_text())
            self.assertEqual(info["strikes"],2)
            self.assertEqual(info["policy"],"SERVER_RETRY_AFTER")
            self.assertEqual(datetime.fromisoformat(info["until"])-datetime.fromisoformat(info["received_at"]),timedelta(seconds=120))
    def test_legacy_pause_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            path.write_text(json.dumps({"status":429,"until":(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),"manual_review":False}))
            with self.assertRaises(LocalAccessStopped):
                AccessGuard(path).check()
    def test_denial_requires_review(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            with self.assertRaises(LocalAccessStopped):
                AccessGuard(path).observe(SimpleNamespace(status=403,headers={}))
            self.assertIn('"manual_review":true',path.read_text())
