import unittest
from copy import deepcopy
from src.runtime.state_quarantine import apply_with_quarantine
from src.runtime.state_writer import FinalizerStateWriter
from src.state.r2_store import R2StateStore
from src.reporting.report import build_reporting_payload
from tests.test_stage8_state import job, apply
from tests.test_stage8_r2 import FakeR2Client

NOW = "2026-12-16T06:00:00Z"

class QuarantineTests(unittest.TestCase):
    def fixture(self):
        a,b=job("1"),job("2")
        a["canonical_id"]="canonical-a"
        return apply([a,b])[0]

    def test_historical_conflict_does_not_abort_or_mutate_history(self):
        previous=self.fixture()
        conflict=job("2")
        conflict["canonical_id"]="canonical-a"
        valid=job("3")
        updated,summary=apply_with_quarantine([conflict,valid],previous,observed_at=NOW,run_id="repair")
        self.assertEqual(summary["IDENTITY_CONFLICT"],1)
        self.assertEqual(summary["records_persisted"],1)
        self.assertEqual(summary["records_observed"],2)
        self.assertEqual(summary["NEW"],1)
        self.assertEqual(len(summary["identity_conflicts"][0]["matched_state_ids"]),2)
        self.assertEqual(conflict["raw_extra"]["state"]["seen_status"],"IDENTITY_CONFLICT")
        self.assertIsNone(conflict["raw_extra"]["state"]["state_id"])
        for sid,entry in previous["jobs"].items():
            self.assertEqual(updated["jobs"][sid],entry)
        report=build_reporting_payload([conflict,valid],run_id="repair",state_summary=summary)
        self.assertEqual(report["summary"]["events"]["IDENTITY_CONFLICT"],1)
        self.assertEqual(len(report["audit"]),2)
        self.assertTrue(any(r["seen_status"]=="IDENTITY_CONFLICT" for r in report["today_actionable"]))

    def test_two_records_claim_same_historical_identity_order_independent(self):
        previous=self.fixture()
        a,b=job("1"),job("3")
        b["canonical_id"]="canonical-a"
        for rows in ([a,b],[b,a]):
            updated,summary=apply_with_quarantine(deepcopy(rows),previous,observed_at=NOW,run_id="repair")
            self.assertEqual(summary["IDENTITY_CONFLICT"],2)
            self.assertEqual(updated["jobs"],previous["jobs"])

    def test_duplicate_historical_alias_not_treated_as_new(self):
        previous=self.fixture()
        for entry in previous["jobs"].values():
            entry["aliases"].append("url:https://example.org/shared/duplicate")
        record=job("3")
        record["source"]["apply_url"]="https://example.org/shared/duplicate"
        updated,summary=apply_with_quarantine([record],previous,observed_at=NOW,run_id="repair")
        self.assertEqual(summary["IDENTITY_CONFLICT"],1)
        self.assertEqual(updated["jobs"],previous["jobs"])

    def test_current_batch_alias_conflict(self):
        a,b=job("1"),job("2")
        a["canonical_id"]=b["canonical_id"]="shared"
        from src.state.engine import empty_state
        updated,summary=apply_with_quarantine([a,b,job("3")],empty_state(),observed_at=NOW,run_id="repair")
        self.assertEqual(summary["IDENTITY_CONFLICT"],2)
        self.assertEqual(len(updated["jobs"]),1)

    def test_r2_writer_commits_only_safe_records(self):
        store=R2StateStore(FakeR2Client(),"bucket")
        previous=self.fixture()
        store.bootstrap(previous,run_id="bootstrap")
        conflict=job("2")
        conflict["canonical_id"]="canonical-a"
        result=FinalizerStateWriter.persist_r2([conflict,job("3")],store=store,observed_at=NOW,run_id="repair")
        self.assertEqual(result.summary["IDENTITY_CONFLICT"],1)
        current=store.load_current(allow_missing=False).state
        self.assertEqual(len(current["jobs"]),3)
        self.assertEqual(current["generation"],previous["generation"]+1)
        for sid,entry in previous["jobs"].items():
            self.assertEqual(current["jobs"][sid]["aliases"],entry["aliases"])
            self.assertEqual(current["jobs"][sid]["last_seen_at"],entry["last_seen_at"])

    def test_inbox_receipt_deferred_if_any_identity_is_quarantined(self):
        store=R2StateStore(FakeR2Client(),"bucket")
        previous=self.fixture()
        store.bootstrap(previous,run_id="bootstrap")
        conflict=job("2")
        conflict["canonical_id"]="canonical-a"
        valid=job("3")
        plan={"candidate_batch_ids":["a"*32],"records":[valid]}
        result=FinalizerStateWriter.persist_r2([conflict,valid],store=store,
            observed_at=NOW,run_id="repair",inbox_plan=plan,
            expected_generation=previous["generation"])
        self.assertEqual(result.summary["local_inbox_commit"],"DEFERRED_IDENTITY_CONFLICT")
        current=store.load_current(allow_missing=False).state
        self.assertNotIn("a"*32,current.get("local_inbox",{}).get("committed_batch_ids",[]))
        self.assertEqual(len(current["jobs"]),3)
