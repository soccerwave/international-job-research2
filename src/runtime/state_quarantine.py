"""Batch identity admission: no ambiguous record may mutate durable state."""
from collections import defaultdict
from src.state.engine import _aliases

def partition_identity(records, previous):
    owners = defaultdict(set)
    for sid, entry in previous["jobs"].items():
        for alias in entry["aliases"]:
            owners[alias].add(sid)
    aliases = [[a for _, a in _aliases(r)] for r in records]
    matches = [set().union(*(owners[a] for a in aa)) for aa in aliases]
    by_alias, by_owner = defaultdict(list), defaultdict(list)
    for i, aa in enumerate(aliases):
        for a in aa:
            by_alias[a].append(i)
        for sid in matches[i]:
            by_owner[sid].append(i)
    bad = set()
    for i, aa in enumerate(aliases):
        if not aa or len(matches[i]) > 1:
            bad.add(i)
    for indices in list(by_alias.values()) + list(by_owner.values()):
        if len(indices) > 1:
            bad.update(indices)
    accepted, conflicts = [], []
    for i, record in enumerate(records):
        if i not in bad:
            accepted.append(record)
            continue
        evidence = {
            "source_record_id": record.get("source_record_id"),
            "canonical_id": record.get("canonical_id"),
            "matched_state_ids": sorted(matches[i]),
            "aliases": aliases[i],
            "alias_owners": {a: sorted(owners[a]) for a in aliases[i] if owners[a]},
            "reason": "AMBIGUOUS_STATE_IDENTITY",
        }
        record.setdefault("raw_extra", {})["state"] = {
            "state_id": None, "seen_status": "IDENTITY_CONFLICT",
            "change_reasons": ["AMBIGUOUS_STATE_IDENTITY"], "quality_events": [],
            "identity_conflict": evidence,
        }
        conflicts.append(evidence)
    return accepted, conflicts

def apply_with_quarantine(records, previous, *, observed_at, run_id):
    from src.state.engine import apply_state, WRITER_ROLE, validate_state
    validate_state(previous)
    accepted, conflicts = partition_identity(records, previous)
    updated, summary = apply_state(accepted, previous, observed_at=observed_at,
                                   run_id=run_id, writer_role=WRITER_ROLE)
    # Invariants checked BEFORE the state writer can publish.
    ids = [r["raw_extra"]["state"]["state_id"] for r in accepted]
    if len(set(ids)) != len(ids) or any(not sid for sid in ids):
        raise RuntimeError("State admission cardinality failure")
    summary.update(records_observed=len(records), records_persisted=len(accepted),
                   IDENTITY_CONFLICT=len(conflicts), identity_conflicts=conflicts)
    return updated, summary
