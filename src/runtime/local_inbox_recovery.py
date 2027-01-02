"""One-time, exact-set recovery for the 2027-01-02 EURAXESS admission incident.

The hash was verified against generation 131's immutable backup by the
read-only shadow (run 53282978031). No state or object is deleted or uncommitted.
"""
import hashlib

INCIDENT = "euraxess-2027-01-02"
INCIDENT_GENERATION = 131
INCIDENT_BATCH_COUNT = 37
INCIDENT_IDS_SHA256 = "b12bf8ed32468b6ec7e479a3f77392124ee0ab93750605feed036d49cd38889d"


def incident_ids_match(ids):
    return (len(ids) == INCIDENT_BATCH_COUNT and
            hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest() == INCIDENT_IDS_SHA256)


def recovery_targets(state, committed):
    if state["generation"] < INCIDENT_GENERATION:
        return set()
    if INCIDENT in state.get("local_inbox", {}).get("recovered_incidents", []):
        return set()
    # Do not broaden to arbitrary historical commitments if the ledger changed.
    if incident_ids_match(committed):
        return set(committed)
    if str(state.get("last_run_id", "")).startswith("prod-"):
        raise ValueError("Incident recovery ledger differs from verified set; manual review required")
    return set()


def mark_recovery_plan(plan, targets):
    if targets:
        if not incident_ids_match(targets) or not targets <= set(plan["candidate_batch_ids"]):
            raise ValueError("Incomplete incident recovery; keep original ledger")
        plan["recovery_incident"] = INCIDENT
        plan["recovery_batch_ids"] = sorted(targets)
    return plan
