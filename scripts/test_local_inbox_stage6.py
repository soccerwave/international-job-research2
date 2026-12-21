"""Stage 6: real inbox snapshot through central mixed-source finalization.

No production credentials or state reads/writes. The cloud shard is synthetic,
the inbox snapshot is real. Only temporary local State is mutated;
the same immutable snapshot is replayed to check idempotence.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from src.runtime.local_inbox_reader import read_objects
from src.runtime.local_inbox_store import InboxStore
from src.runtime.local_inbox_ledger import ledger_inputs
from src.runtime.preprod import run_preprod_finalization
from src.state.engine import load_state
from tests.test_stage10_preprod import _job, _full_detail, _write_bundle


class ReadOnlyClient:
    def __init__(self, client):
        self._client = client

    def get_paginator(self, operation):
        if operation != "list_objects_v2":
            raise ValueError("Only inbox listing is allowed")
        return self._client.get_paginator(operation)

    def get_object(self, **kwargs):
        return self._client.get_object(**kwargs)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root
    root.mkdir(parents=True, exist_ok=False)
    state_path = root / "shadow-state.json"
    inbox = InboxStore.from_env()
    inbox.client = ReadOnlyClient(inbox.client)
    cutoff = datetime.now(timezone.utc)
    snapshot = tuple(read_objects(inbox))
    require(snapshot, "Empty live inbox")
    digest = hashlib.sha256()
    for key, payload in sorted(snapshot):
        digest.update(key.encode("utf-8") + b"\0" + hashlib.sha256(payload).digest())

    # An independent synthetic shard exercises the same central fan-in path
    # without collecting external cloud sites or accessing production State.
    cloud = _job("stage6-synthetic", source_key="fixture_direct",
                 title="SYNTHETIC TEST ONLY: Lecturer in Exercise Physiology",
                 detail=_full_detail())
    cloud["source"]["retrieved_at"] = cutoff.isoformat()
    cloud["dates"].update({"collected_at": cutoff.isoformat(),
                           "posted_at": cutoff.isoformat(),
                           "deadline_at": (cutoff + timedelta(days=30)).isoformat()})

    def run(run_id):
        _write_bundle(root, run_id, "fixture-cloud", [cloud], source_ids=["fixture_direct"])
        prior = load_state(state_path)
        # Freeze the actual bytes read from R2 so replay cannot be affected
        # by a concurrent upload. Schema, integrity, planning, admission,
        # canonicalization, evaluation, and reporting remain unmocked.
        with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter(snapshot)):
            result = run_preprod_finalization(
                run_id=run_id, artifact_root=root, output_root=root,
                observed_at=cutoff.isoformat(), state_backend="LOCAL",
                state_path=state_path, expected_shards=["fixture-cloud"],
                inbox_store=inbox, inbox_previous_state=prior,
            )
        require(result.get("persistence", {}).get("backend") == "LOCAL_ATOMIC_FILE",
                "Shadow must only use local State")
        state = load_state(state_path)
        diagnostics = result.get("source_diagnostics", {}).get("local_inbox", {})
        consistency = result.get("consistency", {})
        canonical = json.loads((root / run_id / "preprod" / "canonical_records.json").read_text())
        recs = Counter(r["raw_extra"]["evaluation"]["recommendation"] for r in canonical)
        euraxess = [r for r in canonical if "euraxess" in r["provenance"]["observed_by_sources"]]
        with ZipFile(root / run_id / "preprod" / "academic_job_report.xlsx") as report:
            require(report.testzip() is None, "Invalid report workbook")
        summary = {
            "status": result["status"], "inbox_diagnostics": diagnostics,
            "canonical_records": len(canonical), "euraxess_canonical_records": len(euraxess),
            "euraxess_with_detail": sum(bool(r["description"].get("full_jd")) for r in euraxess),
            "euraxess_recommendations": dict(Counter(r["raw_extra"]["evaluation"]["recommendation"] for r in euraxess)),
            "all_recommendations": dict(recs), "new": result["state"].get("NEW"),
            "identity_conflicts": result["state"].get("IDENTITY_CONFLICT"),
            "ledger_status": result["state"].get("local_inbox_commit"),
            "committed_batches": len(ledger_inputs(state)[0]),
            "watermarks": len(ledger_inputs(state)[1]), "state_jobs": len(state["jobs"]),
            "generation": state["generation"], "consistency": consistency,
        }
        print(json.dumps({run_id: summary}, ensure_ascii=True), flush=True)
        require(result["status"] == "PARTIAL_PASS", "Expected incomplete-source status")
        require(diagnostics.get("status") == "PARTIAL", "Inbox ingestion failed")
        require(not diagnostics.get("rejected_batches"), "Invalid batches in snapshot")
        require(consistency.get("absence_inferred_closed") == 0, "Inferred closure")
        require(all(v for k, v in consistency.items() if k != "absence_inferred_closed"),
                "Finalizer consistency failure")
        require(result["state"].get("IDENTITY_CONFLICT") == 0, "Identity conflicts: inspect diagnostics")
        return summary, state

    evidence = {"status": "RUNNING", "scope": "REAL_INBOX_SYNTHETIC_CLOUD_LOCAL_STATE_ONLY",
                "snapshot_objects": len(snapshot), "snapshot_sha256": digest.hexdigest(),
                "cutoff": cutoff.isoformat()}
    try:
        first, state1 = run("stage6-first")
        evidence["first"] = first
        require(first["inbox_diagnostics"]["records"] > 0, "No real inbox records admitted")
        require(first["euraxess_canonical_records"] > 0, "No evaluated EURAXESS records")
        require(first["ledger_status"] == "COMMITTED", "Shadow ledger was not committed")
        require(first["committed_batches"] == first["inbox_diagnostics"]["candidate_batches"],
                "Shadow batch ledger mismatch")
        second, state2 = run("stage6-replay")
        evidence["replay"] = second
        require(second["inbox_diagnostics"]["records"] == 0, "Already acknowledged snapshot replayed")
        require(second["inbox_diagnostics"]["candidate_batches"] == 0, "Already committed batch re-admitted")
        require(second["new"] == 0, "Replay created new jobs")
        require(second["state_jobs"] == first["state_jobs"], "Replay changed durable job count")
        require(ledger_inputs(state2) == ledger_inputs(state1), "Replay altered inbox ledger")
        evidence["status"] = "PASS"
    finally:
        (root / "stage6-summary.json").write_text(json.dumps(evidence, indent=2) + "\n")
        print(json.dumps(evidence, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
