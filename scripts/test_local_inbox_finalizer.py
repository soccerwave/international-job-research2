"""Rehearse the real central processing path without writing production state.

This is a shadow run, not a production acknowledgement. Reuse root for replay tests.
Run serially; no concurrent writers.
"""
import argparse
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from src.runtime.local_inbox_store import InboxStore
from src.runtime.local_inbox_reader import prepare_inbox
from src.runtime.artifacts import write_shard_bundle
from src.runtime.contracts import ShardDiagnostic, ShardStatus
from src.runtime.preprod import run_preprod_finalization
from src.state.engine import load_state
from src.runtime.local_inbox_ledger import ledger_inputs
from src.state.r2_store import R2StateStore, _configure_conditional_headers

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("inbox-shadow"))
    parser.add_argument("--r2-shadow", action="store_true", help="Persist only under a dedicated shadow prefix in the inbox bucket")
    args = parser.parse_args()
    run_id = "shadow-" + uuid.uuid4().hex
    root = args.root / run_id
    now = datetime.now(timezone.utc).isoformat()
    state_path = args.root / "shadow-state.json"
    inbox = InboxStore.from_env()
    shadow = None
    if args.r2_shadow:
        _configure_conditional_headers(inbox.client)
        shadow = R2StateStore(inbox.client, inbox.bucket, prefix="diagnostics/local-inbox-shadow-v1")
        loaded = shadow.load_current(allow_missing=True)
        if not loaded.exists:
            shadow.bootstrap(loaded.state, run_id=run_id + "-bootstrap")
            loaded = shadow.load_current(allow_missing=False)
        previous = loaded.state
    else:
        previous = load_state(state_path)
    committed, watermarks = ledger_inputs(previous)
    plan = prepare_inbox(inbox, committed_ids=committed,
                         watermarks=watermarks, cutoff=now)
    records = plan["records"]
    if not records:
        print(json.dumps({"status":"NO_NEW_RECORDS","rejected":len(plan["rejected"]),
                          "committed_batches":len(committed), "candidate_batches":len(plan["candidate_batch_ids"])}))
        return 0 if not plan["rejected"] and not plan["candidate_batch_ids"] else 2
    sources = sorted({r["source"]["source_key"] for r in records})
    shard = "local-delayed-inbox"
    diagnostic = ShardDiagnostic(shard_id=shard, source_ids=sources,
        status=ShardStatus.PARTIAL, started_at=now, finished_at=now,
        elapsed_ms=0, records_observed=len(records), records_emitted=len(records),
        warnings=["Shadow only; no source completeness or acknowledgement inferred."])
    write_shard_bundle(root=root, run_id=run_id, shard_id=shard,
        source_ids=sources, records=records, diagnostic=diagnostic)
    result = run_preprod_finalization(run_id=run_id, artifact_root=root,
        output_root=root, observed_at=now, state_backend="R2" if shadow else "LOCAL",
        state_path=state_path, r2_store=shadow, expected_shards=[shard], inbox_plan=plan,
        inbox_expected_generation=previous["generation"] if shadow else None)
    print(json.dumps({"status":result["status"],"input_records":len(records),
        "candidate_batches":len(plan["candidate_batch_ids"]),
        "rejected":len(plan["rejected"]),
        "canonical":result.get("evaluated_records"),
        "state":result.get("state"),"consistency":result.get("consistency"),
        "persistence":result.get("persistence"),"output":str(root)}, indent=2))
    return 0 if result["status"] in {"PASS","PARTIAL_PASS"} else 1

if __name__ == "__main__":
    raise SystemExit(main())
