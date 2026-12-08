import unittest
from src.runtime.local_outbox import canonical_bytes, object_key
from src.runtime.local_inbox_plan import plan_batches

def packet(n, records, collected="2026-12-08T12:00:00+00:00"):
    b = dict(version="LOCAL_INBOX_V1", batch_id=f"{n:032x}",
             source="euraxess", collected_at=collected, coverage="OK",
             records=records)
    raw = canonical_bytes(b)
    return object_key(b, raw), raw

def rec(job="1", hour=8, title="Researcher"):
    return {"source": {"source_key": "euraxess", "source_job_id": job,
            "retrieved_at": f"2026-12-08T{hour:02d}:00:00+00:00"},
            "position": {"title_raw": title}}

class PlannerTests(unittest.TestCase):
    def plan(self, objects, committed=(), watermarks=None, cutoff="2026-12-09T06:00:00+00:00"):
        return plan_batches(objects, committed, watermarks or {}, cutoff)

    def test_latest_observation_and_other_jobs(self):
        p = self.plan([packet(2,[rec(hour=9)]),packet(1,[rec(),rec("2")])])
        self.assertEqual(p["records"], [rec(hour=9),rec("2")])
        self.assertEqual(len(p["candidate_batch_ids"]),2)

    def test_committed_excluded(self):
        self.assertEqual(self.plan([packet(1,[rec()])], committed={f"{1:032x}"})["records"], [])

    def test_watermark(self):
        p=self.plan([packet(1,[rec()])],watermarks={("euraxess","1"):"2026-12-08T09:00:00+00:00"})
        self.assertEqual(p["records"],[])
        self.assertEqual(len(p["candidate_batch_ids"]),1)

    def test_future_batch(self):
        p=self.plan([packet(1,[rec()])],cutoff="2026-12-08T11:00:00+00:00")
        self.assertEqual(p["candidate_batch_ids"],[])

    def test_corruption(self):
        key,raw=packet(1,[rec()])
        p=self.plan([(key,raw+b" ")])
        self.assertEqual(len(p["rejected"]),1)
        self.assertEqual(p["candidate_batch_ids"],[])

    def test_conflict(self):
        p=self.plan([packet(1,[rec()]),packet(2,[rec(title="Different")])])
        self.assertEqual(p["records"],[])
        self.assertEqual(p["candidate_batch_ids"],[])
        self.assertEqual(len(p["rejected"]),3)

    def test_conflict_quarantines_whole_batches(self):
        p=self.plan([packet(1,[rec(),rec("2",hour=9)]),
                     packet(2,[rec(title="Different")]),
                     packet(3,[rec("2")]),packet(4,[rec("3")])])
        self.assertEqual(p["records"],[rec("2"),rec("3")])
        self.assertEqual(p["candidate_batch_ids"],[f"{3:032x}",f"{4:032x}"])

    def test_missing_timestamp(self):
        r=rec()
        del r["source"]["retrieved_at"]
        p=self.plan([packet(1,[r])])
        self.assertEqual(p["candidate_batch_ids"],[])
        self.assertEqual(len(p["rejected"]),1)

    def test_duplicate_batch_delivery(self):
        obj=packet(1,[rec()])
        p=self.plan([obj,obj])
        self.assertEqual(len(p["records"]),1)
        self.assertEqual(len(p["candidate_batch_ids"]),1)

    def test_record_after_collection(self):
        p=self.plan([packet(1,[rec(hour=13)])])
        self.assertEqual(p["candidate_batch_ids"],[])
        self.assertEqual(len(p["rejected"]),1)

if __name__ == "__main__":
    unittest.main()
