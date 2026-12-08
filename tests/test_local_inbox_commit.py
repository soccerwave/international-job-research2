import unittest
from src.runtime.local_inbox_commit import prepare_intent, recover_receipt

class CommitTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a"*64
        self.intent = prepare_intent({"candidate_batch_ids":["1"*32],"records":[]},
            run_id="run-1",previous_generation=5,expected_state_sha256=self.sha)
    def test_exact_verified_current(self):
        r = recover_receipt(self.intent,current_state={"generation":6,"last_run_id":"run-1"},current_sha256=self.sha)
        self.assertEqual(r["batch_ids"],["1"*32])
    def test_pre_commit_crash(self):
        self.assertIsNone(recover_receipt(self.intent,current_state={"generation":5,"last_run_id":"old"},current_sha256=self.sha))
    def test_wrong_digest(self):
        self.assertIsNone(recover_receipt(self.intent,current_state={"generation":6,"last_run_id":"run-1"},current_sha256="b"*64))
    def test_wrong_run(self):
        self.assertIsNone(recover_receipt(self.intent,current_state={"generation":6,"last_run_id":"other"},current_sha256=self.sha))
    def test_later_generation_not_proof(self):
        self.assertIsNone(recover_receipt(self.intent,current_state={"generation":7,"last_run_id":"later"},current_sha256=self.sha))
