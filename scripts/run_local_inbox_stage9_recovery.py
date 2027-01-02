"""Read-only rehearsal of January 2 EURAXESS incident recovery.

Only a local State clone can be written. The exact incident ledger is verified
against the immutable generation-131 backup and its published SHA-256.
"""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from scripts.run_local_inbox_stage7 import ReadOnlyClient, require
from src.runtime.local_inbox_ledger import ledger_inputs
from src.runtime.local_inbox_reader import read_objects, prepare_inbox
from src.runtime.local_inbox_store import InboxStore
from src.runtime.preprod import run_preprod_finalization
from src.runtime.production_shards import PRODUCTION_SHARD_IDS
from src.state.engine import validate_state, load_state
from src.state.r2_store import R2StateStore

RUN = "prod-53251361457-1"
BACKUP = "state/backups/g00000131-prod-53251361457-1.json"
BACKUP_SHA = "c3924cbc5be592537756d605744f56e06d599504407a2cabef5ef83be3054085"
CUTOFF = "2027-01-02T06:38:21+00:00"

def main():
    root = Path("stage9-recovery-shadow")
    root.mkdir(exist_ok=False)
    store = R2StateStore.from_env(prefix="")
    store.client = ReadOnlyClient(store.client)
    response = store.client.get_object(Bucket=store.bucket, Key=BACKUP)
    raw = response["Body"].read()
    require(hashlib.sha256(raw).hexdigest() == BACKUP_SHA == response["Metadata"].get("sha256"),
            "Incident backup hash mismatch")
    incident = validate_state(json.loads(raw))
    require(incident["generation"] == 131 and incident["last_run_id"] == RUN, "Wrong incident state")
    targets, incident_watermarks = ledger_inputs(incident)
    require(len(targets) == 37 and not incident_watermarks, "Unexpected incident ledger")
    target_hash = hashlib.sha256("\n".join(sorted(targets)).encode()).hexdigest()
    del incident, raw
    current = store.load_current(allow_missing=False)
    current_ids, current_watermarks = ledger_inputs(current.state)
    require(targets <= current_ids, "Incident ledger not contained in current state")
    require(current.state["generation"] >= 131, "State generation regressed")
    state_path = root / "state.json"
    state_path.write_text(json.dumps(current.state), encoding="utf-8")
    # Change planning view ONLY, not the durable ledger. Keep all watermarks.
    prior = dict(current.state)
    prior["local_inbox"] = dict(current.state["local_inbox"])
    prior["local_inbox"]["committed_batch_ids"] = sorted(current_ids - targets)
    inbox = InboxStore.from_env()
    inbox.client = ReadOnlyClient(inbox.client)
    inbox.read_prefix = "local-inbox/v1/euraxess/"
    snapshot = tuple((key, data) for key, data in read_objects(inbox)
                     if key.rsplit("/", 1)[-1].split("-", 1)[0] in targets)
    require(len(snapshot) == 37, "Missing or duplicate incident objects")
    present = {p.parent.name for p in (Path("artifacts") / RUN / "shards").glob("*/manifest.json")}
    require(present == set(PRODUCTION_SHARD_IDS), "Unexpected shard set")
    with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter(snapshot)):
        plan = prepare_inbox(inbox, committed_ids=current_ids - targets,
                             watermarks=current_watermarks, cutoff=CUTOFF)
    require(set(plan["candidate_batch_ids"]) == targets and not plan["rejected"], "Incident plan incomplete")
    print(json.dumps({"incident_batches":len(targets), "incident_ids_sha256":target_hash,
                      "records_before_admission":len(plan["records"]), "source_state_generation":current.state["generation"]}), flush=True)
    with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter(snapshot)):
        result = run_preprod_finalization(
            run_id=RUN, artifact_root=Path("artifacts"), output_root=root,
            observed_at=CUTOFF, state_backend="LOCAL", state_path=state_path,
            expected_shards=PRODUCTION_SHARD_IDS, inbox_store=inbox,
            inbox_previous_state=prior,
        )
    diagnostics = result["source_diagnostics"]["local_inbox"]
    updated = load_state(state_path)
    ids, watermarks = ledger_inputs(updated)
    summary = {"inbox":diagnostics, "state":{k:result["state"].get(k) for k in
               ("NEW","SEEN","MATERIALLY_CHANGED","IDENTITY_CONFLICT","local_inbox_commit","generation")},
               "consistency":result["consistency"], "incident_ids_sha256":target_hash,
               "committed_ids_unchanged":ids == current_ids, "watermarks_before":len(current_watermarks),
               "watermarks_after":len(watermarks), "canonical_records":result["evaluated_records"]}
    print(json.dumps(summary), flush=True)
    require(diagnostics["status"] == "PARTIAL" and diagnostics["records"] > 0, "No incident records admitted")
    require(diagnostics["candidate_batches"] == 37 and not diagnostics["rejected_batches"], "Incomplete recovery")
    require(result["state"]["local_inbox_commit"] == "COMMITTED" and result["state"]["IDENTITY_CONFLICT"] == 0,
            "Recovery conflicted or not committed")
    require(ids == current_ids and len(watermarks) > len(current_watermarks), "Unexpected ledger result")
    require(result["consistency"]["absence_inferred_closed"] == 0 and
            all(v for k,v in result["consistency"].items() if k != "absence_inferred_closed"), "Consistency failure")
    with ZipFile(root / RUN / "preprod" / "academic_job_report.xlsx") as report:
        require(report.testzip() is None, "Invalid report")
    with patch("src.runtime.local_inbox_reader.read_objects", return_value=iter(snapshot)):
        replay = prepare_inbox(inbox, committed_ids=ids, watermarks=watermarks, cutoff=CUTOFF)
    require(not replay["candidate_batch_ids"] and not replay["records"], "Replay not idempotent")
    require(store.load_current(allow_missing=False).etag == current.etag, "Live state changed during rehearsal")
    print(json.dumps({"status":"PASS","production_state_unchanged":True,"replay_records":0}), flush=True)

if __name__ == "__main__":
    main()
