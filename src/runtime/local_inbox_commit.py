"""Experimental commit receipt protocol. No production writes.

Caller must serialize finalization, persist the intent before CAS, and recover
it before allowing another state generation. An orphan backup is not proof.
"""
import re
from .local_outbox import canonical_bytes, digest

def prepare_intent(plan, *, run_id, previous_generation, expected_state_sha256):
    ids = sorted(set(plan["candidate_batch_ids"]))
    if not run_id or type(previous_generation) is not int or previous_generation < 0:
        raise ValueError("Invalid run or generation")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_state_sha256):
        raise ValueError("Invalid state digest")
    if any(not re.fullmatch(r"[0-9a-f]{32}", bid) for bid in ids):
        raise ValueError("Invalid batch ID")
    return {"version": "LOCAL_INBOX_COMMIT_V1", "run_id": run_id,
            "generation": previous_generation + 1,
            "state_sha256": expected_state_sha256, "batch_ids": ids,
            "records_sha256": digest(canonical_bytes(plan["records"]))}

def recover_receipt(intent, *, current_state, current_sha256):
    """Use only the verified authoritative current object, never a backup."""
    if current_state.get("generation") != intent["generation"]:
        return None
    if current_state.get("last_run_id") != intent["run_id"]:
        return None
    if current_sha256 != intent["state_sha256"]:
        return None
    return {"version": "LOCAL_INBOX_RECEIPT_V1",
            "intent_sha256": digest(canonical_bytes(intent)),
            "run_id": intent["run_id"], "generation": intent["generation"],
            "state_sha256": current_sha256,
            "batch_ids": list(intent["batch_ids"])}
