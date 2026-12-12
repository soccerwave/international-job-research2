import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tests.test_stage10_preprod import _job, _full_detail, _write_bundle
from src.runtime.preprod import run_preprod_finalization
from src.state.engine import load_state

class MixedInboxTests(unittest.TestCase):
    def run_mixed(self, root, run_id, plan=None, failure=False):
        state_path = root / "state.json"
        cloud = _job("cloud", title="Lecturer in Exercise Physiology", detail=_full_detail())
        _write_bundle(root, run_id, "cloud", [cloud], source_ids=["fixture_direct"])
        prior = load_state(state_path)
        with patch("src.runtime.local_inbox_reader.prepare_inbox",
                   side_effect=OSError("offline") if failure else None,
                   return_value=plan):
            result = run_preprod_finalization(run_id=run_id, artifact_root=root,
                output_root=root, observed_at="2026-12-12T20:00:00+00:00",
                state_backend="LOCAL", state_path=state_path,
                inbox_store=object(), inbox_previous_state=prior)
        return result, load_state(state_path)

    def test_cloud_and_inbox(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            delayed = _job("delayed",source_key="euraxess",source_kind="SHARED_AGGREGATOR",
                title="Postdoctoral Researcher in Neuroscience",detail=_full_detail())
            plan = {"records":[delayed],"candidate_batch_ids":["a"*32],"rejected":[]}
            result,state = self.run_mixed(root,"mixed",plan)
            self.assertEqual(result["status"],"PARTIAL_PASS")
            self.assertEqual(result["state"]["records_observed"],2)
            self.assertEqual(result["state"]["not_observed_inferred_closed"],0)
            self.assertEqual(state["local_inbox"]["committed_batch_ids"],["a"*32])
            self.assertEqual(len(state["jobs"]),2)

    def test_inbox_unavailable_cloud_survives(self):
        with tempfile.TemporaryDirectory() as td:
            result,state = self.run_mixed(Path(td),"offline",failure=True)
            self.assertEqual(result["status"],"PARTIAL_PASS")
            self.assertEqual(result["source_diagnostics"]["local_inbox"]["status"],"ERROR")
            self.assertEqual(result["state"]["records_observed"],1)
            self.assertEqual(len(state["jobs"]),1)
