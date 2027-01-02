"""Stage 8 deployment gate and authoritative finalizer contract, in-memory R2 only."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from scripts.local_inbox_rollout_gate import select_canary
from src.runtime.local_inbox_reader import read_objects
from src.runtime.production import run_production_finalization
from src.runtime.state_writer import FinalizerStateWriter
from src.state.engine import empty_state
from src.state.r2_store import R2StateStore
from tests.test_stage8_r2 import FakeR2Client
from tests.test_stage10_preprod import _job, _full_detail, _write_bundle
from tests.test_local_inbox_plan import packet


class LocalInboxRolloutTests(unittest.TestCase):
    def test_explicit_opt_in(self):
        main = "refs/heads/main"
        self.assertFalse(select_canary(ref=main))
        self.assertTrue(select_canary(ref=main, requested=True))
        for arg in ("recover", "bootstrap", "strict"):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                select_canary(ref=main, requested=True, **{arg: True})
        with self.assertRaises(ValueError):
            select_canary(ref=main, requested=True, max_jobs="10")
        for requested in (False, True):
            with self.assertRaises(ValueError):
                select_canary(ref="refs/heads/feature/local-delayed-inbox", requested=requested)

    def test_expiring_automatic_window(self):
        main = "refs/heads/main"
        opts = dict(ref=main, event="workflow_dispatch", attempt="1")
        at = lambda h, m=0: datetime(2027, 1, 3, h, m, tzinfo=timezone.utc)
        self.assertTrue(select_canary(now=at(5), **opts))
        self.assertTrue(select_canary(now=at(5, 59), **opts))
        self.assertFalse(select_canary(now=at(4, 59), **opts))
        self.assertFalse(select_canary(now=at(6), **opts))
        self.assertFalse(select_canary(now=datetime(2027, 1, 2, 5, tzinfo=timezone.utc), **opts))
        self.assertFalse(select_canary(now=at(5), **(opts | {"attempt": "2"})))
        self.assertFalse(select_canary(now=at(5), **(opts | {"event": "push"})))
        for arg in ("recover", "bootstrap", "strict"):
            self.assertFalse(select_canary(now=at(5), **opts, **{arg: True}))
        self.assertFalse(select_canary(now=at(5), **opts, max_jobs="10"))

    def test_incident_recovery_refuses_unverified_production_ledger(self):
        from src.runtime.local_inbox_recovery import recovery_targets, INCIDENT
        state = {"generation": 131, "last_run_id": "prod-fixture"}
        with self.assertRaises(ValueError):
            recovery_targets(state, {"a" * 32})
        state["local_inbox"] = {"recovered_incidents": [INCIDENT]}
        self.assertEqual(recovery_targets(state, {"a" * 32}), set())

    def test_euraxess_prefix_is_enforced(self):
        from unittest.mock import Mock
        client = Mock()
        paginator = client.get_paginator.return_value
        paginator.paginate.return_value = [{"Contents": [{"Key": "local-inbox/v1/unijobs/x", "Size": 1}]}]
        inbox = SimpleNamespace(client=client, bucket="inbox", read_prefix="local-inbox/v1/euraxess/")
        with self.assertRaises(ValueError):
            list(read_objects(inbox))
        paginator.paginate.assert_called_once_with(Bucket="inbox", Prefix="local-inbox/v1/euraxess/")
        client.get_object.assert_not_called()


class LocalInboxProductionContractTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeR2Client()
        self.store = R2StateStore(self.client, "fake-production")
        self.store.bootstrap(empty_state(), run_id="fixture-bootstrap")
        self.inbox = SimpleNamespace(bucket="fake-inbox")
        self.delayed = _job("delayed", source_key="euraxess", source_kind="SHARED_AGGREGATOR",
                            title="Research Fellow in Neuroimaging", detail=_full_detail())
        self.delayed["source"]["retrieved_at"] = "2026-12-08T08:00:00+00:00"
        self.obj = packet(1, [self.delayed])

    def run_finalizer(self, root, run_id, inbox, **kwargs):
        cloud = _job("cloud", title="Lecturer in Exercise Physiology", detail=_full_detail())
        cloud["source"]["retrieved_at"] = "2026-12-08T09:00:00+00:00"
        _write_bundle(root, run_id, "cloud", [cloud], source_ids=["fixture_direct"])
        return run_production_finalization(run_id=run_id, artifact_root=root,
            output_root=root, observed_at="2026-12-09T06:00:00+00:00",
            store=self.store, expected_shards=["cloud"], inbox_store=inbox, **kwargs)["core_result"]

    def test_opt_in_persists_atomic_ledger_and_replay(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])):
                first = self.run_finalizer(root, "first", self.inbox)
            state = self.store.load_current().state
            self.assertEqual(first["source_diagnostics"]["local_inbox"]["records"], 1)
            self.assertEqual(first["state"]["local_inbox_commit"], "COMMITTED")
            self.assertTrue(first["consistency"]["raw_to_canonical_nonexpanding"])
            self.assertEqual(state["local_inbox"]["committed_batch_ids"], [f"{1:032x}"])
            self.assertEqual(len(state["jobs"]), 2)
            self.assertIn("If-Match", self.client.put_log[-1][1])
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])):
                second = self.run_finalizer(root, "second", self.inbox)
            self.assertEqual(second["source_diagnostics"]["local_inbox"]["records"], 0)
            self.assertEqual(second["state"]["NEW"], 0)
            self.assertEqual(len(self.store.load_current().state["jobs"]), 2)
            with patch("src.runtime.local_inbox_reader.read_objects") as reader:
                self.run_finalizer(root, "disabled", None)
                reader.assert_not_called()
            self.assertEqual(self.store.load_current().state["local_inbox"], state["local_inbox"])

    def test_inbox_unavailable_does_not_block_cloud(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("src.runtime.local_inbox_reader.read_objects", side_effect=OSError("offline")):
                core = self.run_finalizer(Path(td), "offline", self.inbox)
            self.assertEqual(core["source_diagnostics"]["local_inbox"]["status"], "ERROR")
            self.assertEqual(core["state"]["records_observed"], 1)
            self.assertNotIn("local_inbox", self.store.load_current().state)

    def test_initialization_failure_does_not_block_cloud(self):
        with tempfile.TemporaryDirectory() as td:
            core = self.run_finalizer(Path(td), "init-error", None, inbox_init_error="ValueError")
            self.assertEqual(core["source_diagnostics"]["local_inbox"]["failure_stage"], "initialization")
            self.assertEqual(core["state"]["records_observed"], 1)
            self.assertNotIn("local_inbox", self.store.load_current().state)

    def test_admission_failure_does_not_block_cloud(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])), patch(
                    "src.runtime.local_inbox_admission.admit_delayed", side_effect=ValueError("invalid")):
                core = self.run_finalizer(Path(td), "admit-error", self.inbox)
            self.assertEqual(core["source_diagnostics"]["local_inbox"]["failure_stage"], "admission")
            self.assertEqual(core["state"]["records_observed"], 1)
            self.assertNotIn("local_inbox", self.store.load_current().state)

    def test_evaluation_failure_retries_cloud_only_before_write(self):
        from src.runtime.preprod import canonicalize_records
        def fail_combined(records):
            if len(records) > 1:
                raise ValueError("invalid optional record")
            return canonicalize_records(records)
        with tempfile.TemporaryDirectory() as td:
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])), patch(
                    "src.runtime.preprod.canonicalize_records", side_effect=fail_combined):
                core = self.run_finalizer(Path(td), "eval-error", self.inbox)
            self.assertEqual(core["source_diagnostics"]["local_inbox"]["failure_stage"], "evaluation_or_projection")
            self.assertEqual(core["state"]["records_observed"], 1)
            self.assertNotIn("local_inbox", self.store.load_current().state)

    def test_incident_recovery_commits_once_without_uncommitting(self):
        import hashlib
        from src.runtime.local_inbox_recovery import INCIDENT
        target = f"{1:032x}"
        digest = hashlib.sha256(target.encode()).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Simulate the original failure: the batch was acknowledged, all rows skipped.
            def faulty_admission(plan, state, cloud):
                return {**plan, "records": [], "stale_skipped": len(plan["records"])}
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])), patch(
                    "src.runtime.local_inbox_admission.admit_delayed", side_effect=faulty_admission):
                self.run_finalizer(root, "bad-first", self.inbox)
            prior = self.store.load_current().state["local_inbox"]
            self.assertEqual(prior["committed_batch_ids"], [target])
            self.assertEqual(prior["watermarks"], {})
            # Narrow the incident proof to this single fixture.
            with patch("src.runtime.local_inbox_recovery.INCIDENT_BATCH_COUNT", 1), patch(
                    "src.runtime.local_inbox_recovery.INCIDENT_IDS_SHA256", digest), patch(
                    "src.runtime.local_inbox_recovery.INCIDENT_GENERATION", 1):
                # Missing incident objects must not consume the recovery or stop cloud.
                with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([])):
                    missing = self.run_finalizer(root, "missing", self.inbox)
                self.assertEqual(missing["source_diagnostics"]["local_inbox"]["status"], "ERROR")
                self.assertEqual(self.store.load_current().state["local_inbox"], prior)
                with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])):
                    recovered = self.run_finalizer(root, "recover", self.inbox)
                self.assertEqual(recovered["source_diagnostics"]["local_inbox"]["records"], 1)
                self.assertEqual(recovered["source_diagnostics"]["local_inbox"]["recovery_batches"], 1)
                self.assertEqual(recovered["state"]["local_inbox_commit"], "COMMITTED")
                ledger = self.store.load_current().state["local_inbox"]
                self.assertEqual(ledger["committed_batch_ids"], [target])
                self.assertEqual(ledger["recovered_incidents"], [INCIDENT])
                self.assertEqual(len(ledger["watermarks"]["euraxess"]), 1)
                with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])):
                    replay = self.run_finalizer(root, "replay", self.inbox)
                self.assertEqual(replay["source_diagnostics"]["local_inbox"]["records"], 0)
                self.assertEqual(replay["source_diagnostics"]["local_inbox"]["recovery_batches"], 0)
                self.assertEqual(self.store.load_current().state["local_inbox"], ledger)

    def test_stale_plan_refuses_mutation(self):
        before = self.store.load_current()
        plan = {"records": [], "candidate_batch_ids": ["a" * 32]}
        with self.assertRaisesRegex(RuntimeError, "generation changed"):
            FinalizerStateWriter.persist_r2([], store=self.store,
                observed_at="2026-12-09T06:00:00+00:00", run_id="stale",
                inbox_plan=plan, expected_generation=before.state["generation"] + 1)
        self.assertEqual(self.store.load_current().etag, before.etag)


if __name__ == "__main__":
    unittest.main()
