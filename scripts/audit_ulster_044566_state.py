"""One-off read-only check for the exact Ulster University vacancy 044566."""
import json
import re
import unicodedata
from pathlib import Path
from src.state.r2_store import R2StateStore

OUTPUT = Path("ulster-044566-r2-check.json")
def norm(s):
    v=unicodedata.normalize("NFKD",str(s or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+","".join(c for c in v if not unicodedata.combining(c))))

def main():
    state=R2StateStore.from_env().load_current(allow_missing=False).state
    results=[]
    for sid, entry in state["jobs"].items():
        snap=entry.get("last_snapshot") or {}
        title=norm(snap.get("title"))
        org=norm(snap.get("institution"))
        aliases=[str(a) for a in entry.get("aliases") or []]
        aliastext=" ".join(aliases).lower()
        exact_ref = any(x in aliastext for x in ("044566","lecturer-in-sport-and-exercise-science-health-promotion"))
        title_match = ("lecturer" in title and "sport" in title and "exercise" in title
                       and ("health" in title or "promotion" in title))
        broad_ulster = ("ulster" in org or "ulster" in aliastext) and (
            "sport" in title or "exercise" in title or "health promotion" in title)
        if exact_ref or title_match or broad_ulster:
            keys=sorted({a.split(":",2)[1] for a in aliases if a.startswith("source_id:") and len(a.split(":",2))==3})
            results.append({
                "state_id":sid, "exact_reference_or_slug":exact_ref,
                "same_title_pattern":title_match, "ulster_relevant":broad_ulster,
                "title":str(snap.get("title") or "")[:230],
                "institution":str(snap.get("institution") or "")[:150],
                "country_code":snap.get("country_code"),
                "sources":keys,
                "stored_recommendation":snap.get("recommendation"),
                "first_seen_at":entry.get("first_seen_at"),"last_seen_at":entry.get("last_seen_at"),
                "matching_aliases":[a[:260] for a in aliases if "044566" in a.lower() or "ulster" in a.lower() or "health-promotion" in a.lower()][:8]
            })
    results.sort(key=lambda x:(not x["exact_reference_or_slug"],not x["same_title_pattern"],not x["ulster_relevant"]))
    out={"read_only":True,"state_generation":state["generation"],"total_state_jobs":len(state["jobs"]),
         "target":"Ulster University Lecturer in Sport & Exercise Science (Health Promotion) 044566",
         "exact_reference_matches":sum(x["exact_reference_or_slug"] for x in results),
         "title_pattern_matches":sum(x["same_title_pattern"] for x in results),
         "related_ulster_matches":sum(x["ulster_relevant"] for x in results),
         "matches":results[:100],"truncated":len(results)>100}
    OUTPUT.write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in out.items() if k not in ("matches",)},ensure_ascii=False))
if __name__=="__main__":
    main()
