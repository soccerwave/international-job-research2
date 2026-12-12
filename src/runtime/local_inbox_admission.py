"""Conservative admission of delayed records before canonicalization."""
from .local_inbox_plan import stamp
from src.state.engine import _aliases

def admit_delayed(plan, state, current_records):
    # Existing canonical aliases may represent newer evidence from another source.
    # Until per-alias observation timestamps exist, last_seen_at is a conservative bound.
    bounds = {}
    for entry in state["jobs"].values():
        t = stamp(entry["last_seen_at"])
        for alias in entry["aliases"]:
            if alias not in bounds or t > bounds[alias]:
                bounds[alias] = t
    for record in current_records:
        t = stamp(record["source"]["retrieved_at"])
        for _, alias in _aliases(record):
            if alias not in bounds or t > bounds[alias]:
                bounds[alias] = t
    accepted = []
    skipped = 0
    for record in plan["records"]:
        t = stamp(record["source"]["retrieved_at"])
        if any(alias in bounds and t <= bounds[alias] for _, alias in _aliases(record)):
            skipped += 1
        else:
            accepted.append(record)
    return {**plan, "records": accepted, "stale_skipped": skipped}
