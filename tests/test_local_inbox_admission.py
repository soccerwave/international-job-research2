import unittest
from src.runtime.local_inbox_admission import admit_delayed
from src.runtime.local_inbox_ledger import commit_plan, ledger_inputs

def row(job, time):
    return {"source":{"source_key":"euraxess","source_job_id":job,"retrieved_at":time}}

OLD="2026-12-10T00:00:00+00:00"
NEW="2026-12-11T00:00:00+00:00"

class AdmissionTests(unittest.TestCase):
    def test_existing_and_current_bounds(self):
        state={"jobs":{"a":{"aliases":["source_id:euraxess:1"],"last_seen_at":NEW}}}
        plan={"records":[row("1",OLD),row("2",OLD),row("3",OLD)],"candidate_batch_ids":["a"*32]}
        admitted=admit_delayed(plan,state,[row("2",NEW)])
        self.assertEqual(admitted["records"],[row("3",OLD)])
        self.assertEqual(admitted["stale_skipped"],2)
        commit_plan(state,admitted)
        ids, times=ledger_inputs(state)
        self.assertEqual(ids,{"a"*32})
        self.assertEqual(times,{("euraxess","3"):OLD})

    def test_newer_allowed(self):
        state={"jobs":{"a":{"aliases":["source_id:euraxess:1"],"last_seen_at":OLD}}}
        self.assertEqual(admit_delayed({"records":[row("1",NEW)]},state,[])["stale_skipped"],0)
