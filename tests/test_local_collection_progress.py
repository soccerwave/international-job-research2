import tempfile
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
        self.assertEqual(cooldown_until(None,now),now+timedelta(days=1))
        self.assertEqual(cooldown_until("60",now),now+timedelta(days=1))
    def test_guard_persists(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            guard = AccessGuard(path)
            guard.check()
            with self.assertRaises(LocalAccessStopped):
                guard.observe(SimpleNamespace(status=429,headers={"retry-after":"3600"}))
            with self.assertRaises(LocalAccessStopped):
                AccessGuard(path).check()
    def test_denial_requires_review(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"pause.json"
            with self.assertRaises(LocalAccessStopped):
                AccessGuard(path).observe(SimpleNamespace(status=403,headers={}))
            self.assertIn('"manual_review":true',path.read_text())
