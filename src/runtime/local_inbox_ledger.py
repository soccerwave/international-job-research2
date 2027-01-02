"""Experimental ledger embedded in the same atomic state document as jobs."""
from .local_inbox_plan import stamp
from .local_inbox_recovery import INCIDENT, incident_ids_match

def ledger_inputs(state):
    ledger = state.get("local_inbox", {})
    return set(ledger.get("committed_batch_ids", [])), {
        (source, job): value
        for source, jobs in ledger.get("watermarks", {}).items()
        for job, value in jobs.items()
    }

def commit_plan(state, plan):
    ids, watermarks = ledger_inputs(state)
    recovered = set(state.get("local_inbox", {}).get("recovered_incidents", []))
    if plan.get("recovery_incident"):
        targets = set(plan["recovery_batch_ids"])
        if (plan["recovery_incident"] != INCIDENT or not incident_ids_match(targets)
                or not targets <= ids or not targets <= set(plan["candidate_batch_ids"])
                or INCIDENT in recovered):
            raise ValueError("Invalid or repeated incident recovery")
        recovered.add(INCIDENT)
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
    if recovered:
        state["local_inbox"]["recovered_incidents"] = sorted(recovered)
    return state
