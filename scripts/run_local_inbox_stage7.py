"""Replay a real cloud run and live delayed inbox against a local State clone."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from collections import Counter
from zipfile import ZipFile

from src.runtime.artifacts import verify_shard_bundle
from src.runtime.production_shards import PRODUCTION_SHARD_IDS
from src.runtime.local_inbox_admission import admit_delayed
from src.runtime.local_inbox_reader import read_objects
from src.runtime.local_inbox_store import InboxStore
from src.runtime.preprod import run_preprod_finalization
from src.state.engine import validate_state, load_state
from src.state.r2_store import R2StateStore

RUN = "prod-50731940792-1"
BACKUP = "state/backups/g00000118-prod-50583584677-1.json"
ROOT = Path("stage7-shadow")
EVIDENCE = ROOT / "evidence"


class ReadOnlyClient:
    def __init__(self, client):
        self._client = client

    def get_object(self, **kwargs):
        return self._client.get_object(**kwargs)

    def get_paginator(self, operation):
        if operation != "list_objects_v2":
            raise ValueError("Only listing is allowed")
        return self._client.get_paginator(operation)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=False)
    summary = {"status": "RUNNING", "cloud_run": RUN, "state_backup": BACKUP,
               "scope": "REAL_CLOUD_REAL_INBOX_LOCAL_STATE_ONLY"}
    try:
        shard_root = Path("artifacts") / RUN / "shards"
        present = {p.parent.name for p in shard_root.glob("*/manifest.json")}
        require(present == set(PRODUCTION_SHARD_IDS), "Unexpected shard set")
        cloud_count = 0
        for shard in sorted(present):
            manifest, records, _ = verify_shard_bundle(shard_root / shard)
            require(manifest.run_id == RUN and manifest.shard_id == shard, "Shard identity mismatch")
            cloud_count += len(records)
        summary.update(cloud_shards=len(present), cloud_records=cloud_count)
        store = R2StateStore.from_env(prefix="")
        store.client = ReadOnlyClient(store.client)
        response = store.client.get_object(Bucket=store.bucket, Key=BACKUP)
        raw = response["Body"].read()
        digest = hashlib.sha256(raw).hexdigest()
        require(response["Metadata"].get("sha256") == digest, "State backup hash mismatch")
        prior = validate_state(json.loads(raw))
        require(prior["generation"] == 118 and prior["last_run_id"] == "prod-50583584677-1",
                "Unexpected baseline State")
        state = ROOT / "local-state.json"
        state.write_bytes(raw)
        summary.update(baseline_generation=prior["generation"], baseline_jobs=len(prior["jobs"]),
                       baseline_sha256=digest)
        inbox = InboxStore.from_env()
        inbox.client = ReadOnlyClient(inbox.client)
        snapshot = tuple(read_objects(inbox))
        cutoff = datetime.now(timezone.utc).isoformat()
        summary["snapshot_objects"] = len(snapshot)
        summary["cutoff"] = cutoff
        admitted = set()

        def capture(plan, old_state, cloud):
            result = admit_delayed(plan, old_state, cloud)
            admitted.update(str(r["source"]["source_job_id"]) for r in result["records"]
                            if r["source"]["source_key"] == "euraxess" and r["source"].get("source_job_id"))
            return result

        with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter(snapshot)), \
             patch("src.runtime.local_inbox_admission.admit_delayed", side_effect=capture):
            result = run_preprod_finalization(
                run_id=RUN, artifact_root=Path("artifacts"), output_root=ROOT,
                observed_at=cutoff, state_backend="LOCAL", state_path=state,
                expected_shards=PRODUCTION_SHARD_IDS, inbox_store=inbox,
                inbox_previous_state=prior,
            )
        diagnostics = result.get("source_diagnostics", {}).get("local_inbox", {})
        consistency = result.get("consistency", {})
        summary.update(finalizer_status=result["status"], inbox=diagnostics,
                       consistency=consistency, persistence=result.get("persistence", {}).get("backend"),
                       identity_conflicts=result.get("state", {}).get("IDENTITY_CONFLICT"),
                       ledger_status=result.get("state", {}).get("local_inbox_commit"),
                       evaluated_records=result.get("evaluated_records"))
        require(summary["persistence"] == "LOCAL_ATOMIC_FILE", "State is not local")
        require(result["status"] == "PARTIAL_PASS", "Unexpected finalizer status")
        require(diagnostics.get("status") == "PARTIAL" and diagnostics.get("records", 0) > 0,
                "No real inbox records admitted")
        require(not diagnostics.get("rejected_batches"), "Invalid inbox batches")
        require(summary["identity_conflicts"] == 0 and summary["ledger_status"] == "COMMITTED",
                "State conflict or ledger not committed")
        require(consistency.get("absence_inferred_closed") == 0 and
                all(v for k, v in consistency.items() if k != "absence_inferred_closed"), "Consistency failure")
        final = load_state(state)
        require(final["generation"] == 119, "Unexpected local generation")
        summary.update(local_generation=final["generation"], local_jobs=len(final["jobs"]))
        canonical = json.loads((ROOT / RUN / "preprod" / "canonical_records.json").read_text())
        local_ids = set()
        for row in canonical:
            observations = row.get("raw_extra", {}).get("canonicalization", {}).get("source_observations", [])
            for obs in [row["source"], *observations]:
                if obs.get("source_key") == "euraxess" and str(obs.get("source_job_id")) in admitted:
                    local_ids.add(str(row["canonical_id"]))
                    break
        require(local_ids, "Admitted local records not found in canonical output")
        (ROOT / "local-canonical-ids.json").write_text(json.dumps(sorted(local_ids)))
        summary["local_canonical_records"] = len(local_ids)
        summary["local_recommendations"] = dict(Counter(
            r["raw_extra"]["evaluation"]["recommendation"] for r in canonical if r["canonical_id"] in local_ids))
        with ZipFile(ROOT / RUN / "preprod" / "academic_job_report.xlsx") as report:
            require(report.testzip() is None, "Invalid report workbook")
        summary["status"] = "PASS"
    finally:
        (EVIDENCE / "integration-summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
