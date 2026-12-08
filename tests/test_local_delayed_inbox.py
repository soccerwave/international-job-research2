import io
import tempfile
import unittest
from pathlib import Path

from src.runtime.local_outbox import enqueue, flush_one, read_batch, object_key
from src.runtime.local_inbox_store import InboxStore

def record(job_id="1", source="euraxess"):
    return {"source": {"source_key": source, "source_job_id": job_id}}

class FakeError(Exception):
    def __init__(self):
        self.response = {"Error": {"Code": "PreconditionFailed"}}

class FakeClient:
    def __init__(self):
        self.objects = {}
        self.fail = False
        self.corrupt = False
    def put_object(self, **kw):
        if self.fail:
            raise OSError("offline")
        key = (kw["Bucket"], kw["Key"])
        if key in self.objects:
            raise FakeError()
        self.objects[key] = kw["Body"]
    def get_object(self, **kw):
        data = self.objects[(kw["Bucket"], kw["Key"])]
        return {"Body": io.BytesIO(b"wrong" if self.corrupt else data)}

class LocalInboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = FakeClient()
        self.store = InboxStore(self.client, "isolated-inbox", "production")

    def test_roundtrip(self):
        p = enqueue(self.root, "euraxess", [record()], "OK")
        batch, payload = read_batch(p)
        key = flush_one(p, self.store)
        self.assertEqual(key, object_key(batch, payload))
        self.assertFalse(p.exists())
        self.assertTrue((self.root / "sent" / p.name).exists())

    def test_offline_preserves_pending(self):
        p = enqueue(self.root, "euraxess", [record()], "PARTIAL")
        self.client.fail = True
        with self.assertRaises(OSError):
            flush_one(p, self.store)
        self.assertTrue(p.exists())
        self.client.fail = False
        flush_one(p, self.store)

    def test_retry_after_remote_commit(self):
        p = enqueue(self.root, "euraxess", [record()], "OK")
        b, data = read_batch(p)
        self.store.put_verified(object_key(b, data), data)
        flush_one(p, self.store)
        self.assertEqual(len(self.client.objects), 1)

    def test_corruption_preserves_pending(self):
        p = enqueue(self.root, "euraxess", [record()], "OK")
        self.client.corrupt = True
        with self.assertRaises(RuntimeError):
            flush_one(p, self.store)
        self.assertTrue(p.exists())

    def test_validation(self):
        for records in ([], [record(), record()], [record(source="unijobs")]):
            with self.assertRaises(ValueError):
                enqueue(self.root, "euraxess", records, "OK")
        with self.assertRaises(ValueError):
            InboxStore(self.client, "production", "production")

    def test_tampered_local_file(self):
        p = enqueue(self.root, "unijobs", [record(source="unijobs")], "PARTIAL")
        p.write_bytes(p.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            flush_one(p, self.store)
        self.assertEqual(self.client.objects, {})

if __name__ == "__main__":
    unittest.main()
