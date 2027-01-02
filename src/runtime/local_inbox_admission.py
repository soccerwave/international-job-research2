"""Conservative admission of delayed records before canonicalization."""
from .local_inbox_plan import stamp
from src.state.engine import _aliases

# Board search URLs are navigation, not vacancy identity. Never let their
# timestamps suppress different delayed vacancies. This also covers historical
# state aliases created before the board URL was recognised as shared.
_EURAXESS_BOARD_ALIAS = "url:https://euraxess.ec.europa.eu/jobs/search"


def observation_aliases(record):
    source = dict(record.get("source") or {})
    source.pop("listing_url", None)
    return [(rank, alias) for rank, alias in _aliases({**record, "source": source})
            if alias != _EURAXESS_BOARD_ALIAS]


def admit_delayed(plan, state, current_records):
    # Existing canonical aliases may represent newer evidence from another source.
    # Until per-alias observation timestamps exist, last_seen_at is a conservative bound.
    bounds = {}
    for entry in state["jobs"].values():
        t = stamp(entry["last_seen_at"])
        for alias in entry["aliases"]:
            if alias == _EURAXESS_BOARD_ALIAS:
                continue
            if alias not in bounds or t > bounds[alias]:
                bounds[alias] = t
    for record in current_records:
        t = stamp(record["source"]["retrieved_at"])
        for _, alias in observation_aliases(record):
            if alias not in bounds or t > bounds[alias]:
                bounds[alias] = t
    accepted = []
    skipped = 0
    for record in plan["records"]:
        t = stamp(record["source"]["retrieved_at"])
        if any(alias in bounds and t <= bounds[alias] for _, alias in observation_aliases(record)):
            skipped += 1
        else:
            accepted.append(record)
    return {**plan, "records": accepted, "stale_skipped": skipped}
