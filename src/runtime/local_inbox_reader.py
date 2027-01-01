"""Read-only central inbox preparation. No acknowledgement or state writes."""
import json
from pathlib import Path
from .local_inbox_plan import plan_batches

PREFIX = "local-inbox/v1/"
MAX_OBJECT_BYTES = 100 * 1024 * 1024

def read_objects(store):
    paginator = store.client.get_paginator("list_objects_v2")
    prefix = getattr(store, "read_prefix", PREFIX)
    if prefix not in {PREFIX, PREFIX + "euraxess/"}:
        raise ValueError("Unsupported inbox read scope")
    for page in paginator.paginate(Bucket=store.bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not key.startswith(prefix):
                raise ValueError("Inbox object outside read scope")
            if obj["Size"] > MAX_OBJECT_BYTES:
                raise ValueError("Inbox object exceeds size limit")
            response = store.client.get_object(Bucket=store.bucket, Key=key)
            body = response["Body"]
            try:
                payload = body.read(MAX_OBJECT_BYTES + 1)
            finally:
                body.close()
            if len(payload) != obj["Size"] or len(payload) > MAX_OBJECT_BYTES:
                raise ValueError("Inbox object size changed")
            yield key, payload

def prepare_inbox(store, *, committed_ids, watermarks, cutoff):
    from jsonschema import Draft202012Validator, FormatChecker
    schema = json.loads((Path(__file__).resolve().parents[2] / "schemas/vacancy.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    # Validate whole batches before planning; invalid batches remain unacknowledged.
    accepted, rejected = [], []
    for key, payload in read_objects(store):
        try:
            batch = json.loads(payload)
            for record in batch["records"]:
                validator.validate(record)
                if record["record_stage"] != "SHARD_ENRICHED":
                    raise ValueError("Expected shard records")
            accepted.append((key, payload))
        except Exception as exc:
            rejected.append({"key": key, "reason": type(exc).__name__})
    plan = plan_batches(accepted, committed_ids, watermarks, cutoff)
    plan["rejected"].extend(rejected)
    return plan
