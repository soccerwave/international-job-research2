import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.local_inbox_cli import main

class OfflineUploadTests(unittest.TestCase):
    def test_first_failure_preserves_all_pending(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pending = root / "pending"
            pending.mkdir()
            for name in ("a.json", "b.json", "c.json"):
                (pending / name).write_text("{}")
            with patch("sys.argv", ["cli","--root",str(root),"flush"]), patch("scripts.local_inbox_cli.InboxStore.from_env"), patch("scripts.local_inbox_cli.flush_one",side_effect=TimeoutError) as upload:
                self.assertEqual(main(),1)
                self.assertEqual(upload.call_count,1)
            self.assertEqual(len(list(pending.glob("*.json"))),3)
    def test_empty_queue_no_connection(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("sys.argv",["cli","--root",td,"flush"]), patch("scripts.local_inbox_cli.InboxStore.from_env") as connect:
                self.assertEqual(main(),0)
                connect.assert_not_called()
