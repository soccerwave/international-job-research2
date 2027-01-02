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

    def test_shared_euraxess_search_does_not_make_unrelated_jobs_stale(self):
        board = "https://euraxess.ec.europa.eu/jobs/search"
        def vacancy(job, time):
            record = row(job, time)
            record["source"].update(listing_url=board, detail_url=f"https://euraxess.ec.europa.eu/jobs/{job}")
            return record
        # A newer observation plus a historical board alias would previously
        # discard all unrelated delayed jobs. Only matching vacancies are stale.
        state = {"jobs": {"a": {"aliases": ["url:" + board, "source_id:euraxess:1"], "last_seen_at": NEW}}}
        delayed = [vacancy(str(i), OLD) for i in range(1, 1800)]
        result = admit_delayed({"records": delayed}, state, [vacancy("2", NEW)])
        self.assertEqual(result["stale_skipped"], 2)
        self.assertEqual(len(result["records"]), 1797)

    def test_real_detail_alias_still_blocks_stale_cross_source_record(self):
        old = row("3", OLD)
        old["source"]["detail_url"] = "https://example.org/vacancy/3"
        new = row("another", NEW)
        new["source"].update(source_key="other", detail_url=old["source"]["detail_url"])
        result = admit_delayed({"records": [old]}, {"jobs": {}}, [new])
        self.assertEqual(result["stale_skipped"], 1)
