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

class EnrichmentPriorityTests(unittest.TestCase):
    @staticmethod
    def vacancy(key, title, *, context="", deadline="2030-01-03T00:00:00+00:00",
                retrieved="2026-12-12T12:00:00+00:00"):
        r = record(key)
        r["position"] = {"title_raw": title}
        r["raw_extra"] = {"listing_context": context}
        r["dates"]["deadline_at"] = deadline
        r["source"]["retrieved_at"] = retrieved
        return r

    def test_relevance_precedes_deadline_and_context_is_used(self):
        from src.runtime.local_enrichment_priority import select_pending
        rows = [self.vacancy("a", "Researcher in materials", deadline="2030-01-01"),
                self.vacancy("b", "Postdoc in exercise physiology", deadline="2030-02-01"),
                self.vacancy("c", "Postdoctoral Researcher", context="Intervention in physical activity")]
        chosen = select_pending(rows, 2, today="2030-01-01")
        self.assertEqual([r["source"]["source_job_id"] for r in chosen], ["b", "c"])

    def test_multilingual_title_and_explicit_phd(self):
        from src.runtime.local_enrichment_priority import priority
        core = self.vacancy("a", "Chercheur en activité physique")
        doctoral = self.vacancy("b", "15 doctorants - activité physique")
        mixed = self.vacancy("c", "PhD/Postdoc in Brain Connectivity and Depression")
        generic_phd = self.vacancy("d", "PhD researcher in exercise physiology")
        self.assertGreater(priority(core), priority(doctoral))
        self.assertGreater(priority(mixed), priority(generic_phd))
        self.assertGreater(priority(core)[0], 0)
        self.assertEqual(priority(self.vacancy("e", "Researcher in transport"))[0], 0)

    def test_expired_kept_unknown_and_today_eligible(self):
        from src.runtime.local_enrichment_priority import select_pending
        rows = [self.vacancy("old", "Postdoc exercise physiology", deadline="2029-12-31"),
                self.vacancy("today", "Researcher in sport science", deadline="2030-01-01"),
                self.vacancy("unknown", "Unclear title", deadline=None)]
        before = json.dumps(rows, sort_keys=True)
        chosen = select_pending(rows, 5, today="2030-01-01")
        self.assertEqual({r["source"]["source_job_id"] for r in chosen}, {"today", "unknown"})
        self.assertEqual(json.dumps(rows, sort_keys=True), before)
        self.assertEqual(select_pending(rows, 0, today="2030-01-01"), [])

    def test_exploration_slot_preserves_recall_and_determinism(self):
        from src.runtime.local_enrichment_priority import select_pending
        rows = [self.vacancy(str(i), "Postdoc in physical activity") for i in range(7)]
        rows.append(self.vacancy("unclear", "Research Fellow", retrieved="2026-12-01T10:00:00Z"))
        selected = select_pending(rows, 5, today="2030-01-01")
        self.assertEqual(len(selected), 5)
        self.assertEqual(selected[-1]["source"]["source_job_id"], "unclear")
        self.assertEqual(selected, select_pending(list(reversed(rows)), 5, today="2030-01-01"))
        self.assertEqual(len({r["source"]["source_job_id"] for r in selected}), 5)

    def test_progress_pending_does_not_remove_or_modify_records(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"progress.json"
            p = Progress(path)
            late = self.vacancy("a", "Lecturer in exercise physiology", deadline="9998-12-31")
            unknown = self.vacancy("b", "Researcher", deadline=None)
            p.record("FR", [late, unknown], False)
            before = path.read_bytes()
            self.assertEqual(p.pending(1)[0]["source"]["source_job_id"], "a")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(len(p.data["queue"]), 2)
