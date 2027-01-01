"""Stage 8 deployment gate and authoritative finalizer contract, in-memory R2 only."""
import tempfile
import unittest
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

    def run_finalizer(self, root, run_id, inbox):
        cloud = _job("cloud", title="Lecturer in Exercise Physiology", detail=_full_detail())
        cloud["source"]["retrieved_at"] = "2026-12-08T09:00:00+00:00"
        _write_bundle(root, run_id, "cloud", [cloud], source_ids=["fixture_direct"])
        return run_production_finalization(run_id=run_id, artifact_root=root,
            output_root=root, observed_at="2026-12-09T06:00:00+00:00",
            store=self.store, expected_shards=["cloud"], inbox_store=inbox)["core_result"]

    def test_opt_in_persists_atomic_ledger_and_replay(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter([self.obj])):
                first = self.run_finalizer(root, "first", self.inbox)
            state = self.store.load_current().state
            self.assertEqual(first["source_diagnostics"]["local_inbox"]["records"], 1)
            self.assertEqual(first["state"]["local_inbox_commit"], "COMMITTED")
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
