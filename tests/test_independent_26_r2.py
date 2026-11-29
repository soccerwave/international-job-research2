import unittest
from scripts.audit_independent_26_r2 import compare

def make_entry(sid, aliases, title, org, country="BE", recommendation="REVIEW"):
    return sid, {
        "aliases": aliases, "last_snapshot": {
            "title": title, "institution": org, "country_code": country,
            "recommendation": recommendation, "detail_status": "FULL",
        }, "first_seen_at": "2026-11-20T00:00:00Z",
        "last_seen_at": "2026-11-25T00:00:00Z", "lifecycle_status": "UNKNOWN",
    }

class Independent26Tests(unittest.TestCase):
    def test_exact_and_cross_source_and_unmatched(self):
        sid1, e1 = make_entry("job_1", ["source_id:academicpositions:255567"],
            "Post doctoral assistant Department of Rehabilitation Sciences", "Ghent University")
        sid2, e2 = make_entry("job_2", ["source_id:linkedin_mads:abc"],
            "Professor in Strength and Conditioning", "KU Leuven")
        state = {"generation": 91, "jobs": {sid1:e1, sid2:e2}}
        refs = [
            {"ref_id":1, "source":"academicpositions", "source_job_id":"255567",
             "title":"Post doctoral assistant Department of Rehabilitation Sciences",
             "institution":"Ghent University", "country_code":"BE", "group":"main", "independent_label":"APPLY"},
            {"ref_id":2, "source":"academicpositions", "source_job_id":"250633",
             "title":"Professor in Strength and Conditioning", "institution":"KU Leuven",
             "country_code":"BE", "group":"main", "independent_label":"REVIEW"},
            {"ref_id":3, "source":"euraxess", "source_job_id":"123456",
             "title":"Exercise Neuroscience", "institution":"Unknown University",
             "country_code":"PL", "group":"main", "independent_label":"APPLY"},
        ]
        rows = compare(state,refs)["results"]
        self.assertEqual([x["match_status"] for x in rows], [
            "EXACT_SOURCE_ID_IN_STATE", "POTENTIAL_CROSS_SOURCE_MATCH", "NO_MATCH_FOUND_IN_STATE"
        ])
        self.assertEqual(rows[1]["possible_matches"][0]["source_keys"], ["linkedin_mads"])

if __name__ == "__main__":
    unittest.main()
