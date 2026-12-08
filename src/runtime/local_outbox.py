"""Local-only durable batch spool. No production state access."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

SOURCES = {"euraxess", "unijobs"}
VERSION = "LOCAL_INBOX_V1"

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")

def digest(value):
    return hashlib.sha256(value).hexdigest()

def validate(batch):
    if not isinstance(batch, dict) or set(batch) != {"version", "batch_id", "source", "collected_at", "coverage", "records"}:
        raise ValueError("Invalid batch fields")
    if batch["version"] != VERSION or batch["source"] not in SOURCES:
        raise ValueError("Unknown version or source")
    if not isinstance(batch["batch_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", batch["batch_id"]):
        raise ValueError("Invalid batch ID")
    timestamp = datetime.fromisoformat(batch["collected_at"])
    if timestamp.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    if batch["coverage"] not in {"OK", "PARTIAL"}:
        raise ValueError("Invalid coverage")
    records = batch["records"]
    if not isinstance(records, list) or not records:
        raise ValueError("Empty batches are not publishable")
    ids = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid record")
        source = record.get("source", {})
        if source.get("source_key") != batch["source"]:
            raise ValueError("Record source mismatch")
        job_id = source.get("source_job_id")
        if not isinstance(job_id, str) or not job_id or job_id in ids:
            raise ValueError("Missing or duplicate source job ID")
        ids.add(job_id)
    return batch

def atomic_write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def enqueue(root, source, records, coverage, collected_at=None):
    batch = validate({"version": VERSION, "batch_id": uuid.uuid4().hex,
                      "source": source, "collected_at": collected_at or utc_now(),
                      "coverage": coverage, "records": records})
    payload = canonical_bytes(batch)
    path = Path(root) / "pending" / (batch["batch_id"] + ".json")
    atomic_write(path, payload)
    return path

def read_batch(path):
    payload = Path(path).read_bytes()
    batch = validate(json.loads(payload))
    if canonical_bytes(batch) != payload:
        raise ValueError("Noncanonical or corrupted batch")
    if Path(path).stem != batch["batch_id"]:
        raise ValueError("Batch ID mismatch")
    return batch, payload

def object_key(batch, payload):
    validate(batch)
    return f"local-inbox/v1/{batch['source']}/{batch['batch_id']}-{digest(payload)}.json"

def flush_one(path, store):
    """store.put_verified(key, bytes) must verify durable remote bytes or raise.

    A retry after remote success but before local rename uses the identical key.
    No pending data is removed on failed upload.
    """
    path = Path(path)
    batch, payload = read_batch(path)
    key = object_key(batch, payload)
    store.put_verified(key, payload)
    sent = path.parent.parent / "sent" / path.name
    sent.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, sent)
    return key
