"""Experimental ledger embedded in the same atomic state document as jobs."""
from .local_inbox_plan import stamp

def ledger_inputs(state):
    ledger = state.get("local_inbox", {})
    return set(ledger.get("committed_batch_ids", [])), {
        (source, job): value
        for source, jobs in ledger.get("watermarks", {}).items()
        for job, value in jobs.items()
    }

def commit_plan(state, plan):
    ids, watermarks = ledger_inputs(state)
    ids.update(plan["candidate_batch_ids"])
    for record in plan["records"]:
        source = record["source"]
        key = (source["source_key"], source["source_job_id"])
        value = source["retrieved_at"]
        if key not in watermarks or stamp(value) > stamp(watermarks[key]):
            watermarks[key] = value
    nested = {}
    for (source, job), value in sorted(watermarks.items()):
        nested.setdefault(source, {})[job] = value
    state["local_inbox"] = {"committed_batch_ids": sorted(ids), "watermarks": nested}
    return state
