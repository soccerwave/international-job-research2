"""Bounded real Luna test; never uses R2 cache, evidence or publishing."""
import json
import os
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from src.llm.dual_path_routing import route_dual_path_candidates
from src.llm.full_evaluation_routing import select_full_review_candidates, run_full_evaluations, full_evaluation_summary
from src.llm.openai_transport import OpenAIChatCompletionsTransport, OpenAITransportConfig
from src.llm.production_shadow import select_production_shadow_inputs
from src.llm.source_exclusions import exclude_paid_luna_sources
from src.llm.rescue_triage import RescueTriageEvaluator, RescueTriageError
from src.llm.shadow_evaluator import ShadowEvaluator
from src.reporting.llm_shadow_excel import build_llm_shadow_xlsx
from src.reporting.luna_led_excel import build_luna_led_xlsx

ROOT = Path("stage7-shadow")
OUT = ROOT / "evidence" / "luna"


def main():
    OUT.mkdir(exist_ok=False)
    summary = {"status": "RUNNING", "scope": "LOCAL_ONLY", "max_logical_evaluations": 18}
    try:
        records = json.loads((ROOT / "prod-50731940792-1/preprod/canonical_records.json").read_text())
        local = set(json.loads((ROOT / "local-canonical-ids.json").read_text()))
        prepared = exclude_paid_luna_sources(select_production_shadow_inputs(records)).inputs
        routing = route_dual_path_candidates(prepared.jobs, main_job_ids=prepared.main_job_ids,
                                             rescue_candidate_job_ids=prepared.rescue_candidate_job_ids)
        if routing.missing_main_ids or routing.missing_rescue_ids:
            raise RuntimeError("Missing canonical jobs in routing")
        groups = {}
        selected = {}
        for route, candidates in (("MAIN", routing.main_full_review), ("RESCUE", routing.rescue_triage)):
            for origin in ("LOCAL", "CLOUD"):
                key = origin + "_" + route
                pool = [r for r in candidates if (r.job_id in local) == (origin == "LOCAL")]
                groups[key] = len(pool)
                # With detail first, followed by deterministic job ID order.
                pool.sort(key=lambda r: (not bool(r.job.get("description", {}).get("full_jd")), r.job_id))
                selected[key] = [r.job_id for r in pool[:3]]
        summary["candidate_counts"] = groups
        summary["sample_counts"] = {k: len(v) for k, v in selected.items()}
        if not any(selected[k] for k in ("LOCAL_MAIN", "LOCAL_RESCUE")) or not any(selected[k] for k in ("CLOUD_MAIN", "CLOUD_RESCUE")):
            raise RuntimeError("Both real source origins must be sampled")
        main_ids = selected["LOCAL_MAIN"] + selected["CLOUD_MAIN"]
        rescue_ids = selected["LOCAL_RESCUE"] + selected["CLOUD_RESCUE"]
        ids = set(main_ids + rescue_ids)
        jobs = [r for r in prepared.jobs if str(r.get("canonical_id") or r["source_record_id"]) in ids]
        routing = route_dual_path_candidates(jobs, main_job_ids=main_ids, rescue_candidate_job_ids=rescue_ids)
        profile = json.loads(Path("config/llm_candidate_profile_v1.json").read_text())
        model = os.getenv("LLM_SHADOW_MODEL", "gpt-6-luna")
        summary["model"] = model
        transport = OpenAIChatCompletionsTransport(OpenAITransportConfig(
            api_key=os.environ["OPENAI_API_KEY"], model=model,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")))
        cache = OUT / "cache.jsonl"
        triage = RescueTriageEvaluator(transport=transport, candidate_profile=profile, cache_path=cache)
        triage_records, failures = [], []
        for r in routing.rescue_triage:
            try:
                triage_records.append(triage.evaluate(r.job))
            except RescueTriageError as exc:
                failures.append({"job_id": r.job_id, "error": str(exc)})
        evaluator = ShadowEvaluator(transport=transport, candidate_profile=profile, cache_path=cache,
                                    shadow_path=OUT / "full.jsonl", telemetry_path=OUT / "telemetry.jsonl")
        selection = select_full_review_candidates(routing, rescue_triage_records=triage_records)
        full = run_full_evaluations(selection, evaluator=evaluator)
        failures.extend(full.failures)
        summary.update(triage_completed=len(triage_records),
                       triage_decisions=dict(Counter(str((r.get("llm_result") or {}).get("decision")) for r in triage_records)),
                       full=full_evaluation_summary(selection, full),
                       full_origin_counts=dict(Counter("LOCAL" if r.job_id in local else "CLOUD" for r in full.records)),
                       failure_count=len(failures))
        (OUT / "triage.json").write_text(json.dumps(triage_records, ensure_ascii=False))
        (OUT / "failures.json").write_text(json.dumps(failures, default=str))
        for filename, builder in (("llm_shadow.xlsx", build_llm_shadow_xlsx), ("luna_led.xlsx", build_luna_led_xlsx)):
            builder(jobs, OUT / filename, main_job_ids=main_ids, full_evaluation_records=full.records)
            with ZipFile(OUT / filename) as workbook:
                if workbook.testzip() is not None:
                    raise RuntimeError("Invalid report workbook")
        if failures or not full.records or len(triage_records) != len(rescue_ids) or selection.rescue_missing_triage_ids:
            raise RuntimeError("Luna evaluation incomplete")
        summary["status"] = "PASS"
    finally:
        (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
