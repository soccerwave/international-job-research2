"""Pure delayed-inbox planning; no production writes or acknowledgements.

A caller must supply trusted per-source observation watermarks and committed
batch IDs. This module deliberately does not implement the commit protocol.
"""
from datetime import datetime
import json
from .local_outbox import validate, canonical_bytes, object_key

def stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Timezone required")
    return dt

def plan_batches(objects, committed_ids, watermarks, cutoff):
    """objects: iterable of (R2 key, bytes); watermarks: (source, job_id) -> ISO time.

    Returns candidates and diagnostics. A batch with ambiguous or corrupt
    evidence is not eligible for acknowledgement. No input is mutated.
    """
    limit = stamp(cutoff)
    seen_batches = {}
    rejected = []
    for key, payload in objects:
        try:
            batch = validate(json.loads(payload))
            if canonical_bytes(batch) != payload or object_key(batch, payload) != key:
                raise ValueError("Integrity mismatch")
            if stamp(batch["collected_at"]) > limit:
                continue
            bid = batch["batch_id"]
            seen_batches.setdefault(bid, []).append((key, batch))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            rejected.append({"key": key, "reason": str(exc)})
    candidates = {}
    eligible = []
    conflicts = set()
    for bid, entries in sorted(seen_batches.items()):
        if len({key for key, _ in entries}) != 1:
            rejected.append({"batch_id": bid, "reason": "Conflicting batch identity"})
            continue
        if bid in committed_ids:
            continue
        batch = entries[0][1]
        rows = []
        try:
            for record in batch["records"]:
                source = record["source"]
                identity = (source["source_key"], source["source_job_id"])
                observed = stamp(source["retrieved_at"])
                if observed > stamp(batch["collected_at"]):
                    raise ValueError("Record newer than batch")
                prior = watermarks.get(identity)
                if prior is not None and observed <= stamp(prior):
                    continue
                rows.append((identity, observed, record))
        except (ValueError, TypeError, KeyError) as exc:
            rejected.append({"batch_id": bid, "reason": str(exc)})
            continue
        eligible.append(bid)
        for identity, observed, record in rows:
            previous = candidates.get(identity)
            if previous is None or observed > previous[0]:
                candidates[identity] = (observed, record, {bid})
                conflicts.discard(identity)
            elif observed == previous[0]:
                previous[2].add(bid)
                if canonical_bytes(record) != canonical_bytes(previous[1]):
                    conflicts.add(identity)
    blocked = set()
    for identity in conflicts:
        blocked.update(candidates[identity][2])
        rejected.append({"identity": identity, "reason": "Conflicting equal-time observations"})
    return {
        "records": [v[1] for k, v in sorted(candidates.items())
                    if k not in conflicts],
        "candidate_batch_ids": sorted(set(eligible) - blocked),
        "rejected": rejected,
    }
