"""Read-only comparison of 26 independently discovered adverts with complete R2 State.

Does not mutate R2, publish state, or export raw job data. An absence is strictly
absence from THIS state generation, never proof the job is absent from the web.
"""
import json
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from src.state.r2_store import R2StateStore

INPUT = Path("validation/independent_two_platforms_2026-11-16_29.json")
OUTPUT = Path("independent-26-vs-r2.json")


def norm(value):
    s = unicodedata.normalize("NFKD", str(value or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", s))


def score(a, b):
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def source_aliases(entry):
    return {str(a).lower() for a in entry.get("aliases", []) if isinstance(a, str)}


def describe(sid, entry, reason, similarity=None):
    snap = entry.get("last_snapshot") or {}
    return {
        "state_id": sid,
        "reason": reason,
        "similarity": round(similarity, 3) if similarity is not None else None,
        "title_in_state": str(snap.get("title") or "")[:220],
        "institution_in_state": str(snap.get("institution") or "")[:160],
        "country_in_state": snap.get("country_code"),
        "stored_recommendation": snap.get("recommendation") or None,
        "detail_status": snap.get("detail_status"),
        "lifecycle_status": entry.get("lifecycle_status"),
        "first_seen_at": entry.get("first_seen_at"),
        "last_seen_at": entry.get("last_seen_at"),
        "source_keys": sorted(set(
            a.split(":", 2)[1] for a in source_aliases(entry)
            if a.startswith("source_id:") and len(a.split(":", 2)) == 3
        )),
    }


def compare(state, records):
    jobs = state["jobs"]
    by_alias = defaultdict(list)
    by_country = defaultdict(list)
    for sid, entry in jobs.items():
        for alias in source_aliases(entry):
            if alias.startswith("source_id:"):
                by_alias[alias].append((sid, entry))
        snap = entry.get("last_snapshot") or {}
        country = str(snap.get("country_code") or "").upper()
        if country:
            by_country[country].append((sid, entry))

    results = []
    for ref in records:
        lookup = [(ref["source"], ref.get("source_job_id") or "")]
        lookup.extend((a["source"], a["id"]) for a in ref.get("alternative_ids", []))
        matches = {}
        for source, job_id in lookup:
            if not job_id:
                continue
            alias = f"source_id:{source}:{job_id}".lower()
            for sid, entry in by_alias.get(alias, []):
                matches[sid] = describe(sid, entry, f"EXACT_SOURCE_ID:{source}:{job_id}")
        # Cross-collector title/org matching is intentionally CANDIDATE-only;
        # never describe it as a verified duplicate or automatic canonical merge.
        candidates = []
        for sid, entry in by_country.get(ref.get("country_code") or "", []):
            if sid in matches:
                continue
            snap = entry.get("last_snapshot") or {}
            title_similarity = score(ref["title"], snap.get("title"))
            org_similarity = score(ref["institution"], snap.get("institution"))
            if title_similarity >= .88 and org_similarity >= .68:
                candidates.append((title_similarity * .7 + org_similarity * .3, sid, entry))
            elif title_similarity >= .72 and org_similarity >= .88:
                candidates.append((title_similarity * .7 + org_similarity * .3, sid, entry))
        candidates.sort(reverse=True, key=lambda x:x[0])
        possible = [describe(sid, entry, "FUZZY_CANDIDATE_NOT_VERIFIED", sim)
                    for sim, sid, entry in candidates[:5]]
        exact = list(matches.values())
        verdict = ("EXACT_SOURCE_ID_IN_STATE" if exact else
                   "POTENTIAL_CROSS_SOURCE_MATCH" if possible else
                   "NO_MATCH_FOUND_IN_STATE")
        results.append({
            "reference_id": ref["ref_id"], "group": ref["group"],
            "source": ref["source"], "source_job_id": ref.get("source_job_id") or None,
            "title": ref["title"], "institution": ref["institution"],
            "independent_label": ref["independent_label"],
            "match_status": verdict, "exact_matches": exact[:5],
            "possible_matches": possible, "candidate_count": len(candidates),
            "note": "Potential matches are not verified duplicates."
        })
    return {
        "read_only": True, "state_generation": state["generation"],
        "state_job_count": len(jobs),
        "reference_count": len(records),
        "counts": dict(Counter(x["match_status"] for x in results)),
        "methodology": "Exact source ID aliases first; approximate title/institution/country candidate search second. Last snapshot only. No raw state is exported.",
        "results": results,
    }


def main():
    references = json.loads(INPUT.read_text(encoding="utf-8"))["records"]
    if len(references) != 26 or len({r["ref_id"] for r in references}) != 26:
        raise ValueError("Reference set must contain 26 distinct IDs")
    state = R2StateStore.from_env().load_current(allow_missing=False).state
    result = compare(state, references)
    OUTPUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k:result[k] for k in ("state_generation","state_job_count","reference_count","counts")}))
    print(f"Output: {OUTPUT}")


if __name__ == "__main__":
    main()
