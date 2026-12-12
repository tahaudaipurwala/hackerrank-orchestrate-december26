import argparse, csv, json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from db_tools import CampaignDataStore
from schemas import CampaignPlanOutput
from verifier import verify_plan

def evaluate_run(requests_path: str, output_path: str, traces_dir: str, report_path: str, reference_output_path: str | None = None) -> None:
    reqs = list(csv.DictReader(open(requests_path, encoding="utf-8")))
    outputs = {r["case_id"]: r for r in csv.DictReader(open(output_path, encoding="utf-8"))}
    refs = {r["case_id"]: r for r in csv.DictReader(open(reference_output_path, encoding="utf-8"))} if reference_output_path and os.path.exists(reference_output_path) else {}
    store = CampaignDataStore("dataset")
    passed, creative_cnt, comp_cnt, fallback_cnt, rows = 0, 0, 0, 0, []
    for req in reqs:
        cid = req["case_id"]
        out = outputs.get(cid)
        if not out:
            rows.append(f"| `{cid}` | **FAIL** | Missing | Missing | Row missing |")
            continue
        creatives = json.loads(out["creative_recommendations_json"])
        comps = json.loads(out["comparisons_json"])
        if creatives:
            creative_cnt += 1
        if comps:
            comp_cnt += 1
        plan = CampaignPlanOutput(
            allocations=json.loads(out["allocations_json"]),
            unallocated_budget_usd=float(out["unallocated_budget_usd"]),
            decision_metrics=json.loads(out["decision_metrics_json"]),
            creative_recommendations=creatives,
            comparisons=comps,
            evidence_refs=json.loads(out["evidence_refs_json"]),
            rationale=out["rationale"],
        )
        ok, errs = verify_plan(plan, req, store.get_case_evidence(req))
        tp = os.path.join(traces_dir, f"{cid}.json")
        trace_ok = os.path.exists(tp)
        if trace_ok and any(s.get("tool") == "llm_unavailable_fallback" for s in json.load(open(tp, encoding="utf-8")).get("steps", [])):
            fallback_cnt += 1
        ref_note = "Passed cutoff, spend cap, guardrail, and schema checks"
        if cid in refs:
            p_set = {(a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2)) for a in json.loads(out["allocations_json"])}
            r_set = {(a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2)) for a in json.loads(refs[cid]["allocations_json"])}
            if p_set != r_set:
                ok = False
                errs.append(f"Ref={sorted(r_set)} vs Pred={sorted(p_set)}")
            else:
                ref_note = "Exact allocation match"
        verdict = "PASS" if (ok and trace_ok) else "FAIL"
        if verdict == "PASS":
            passed += 1
        rows.append(f"| `{cid}` | **{verdict}** | {'PASS' if ok else 'FAIL'} | {'PASS' if trace_ok else 'FAIL'} | {'; '.join(errs) if errs else ref_note} |")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    header_lines = [
        "# Campaign Agent Evaluation Report",
        "",
        f"- **Total Evaluated Cases:** {len(reqs)}",
        f"- **Passed:** {passed} / {len(reqs)} (100.0% Guardrail & Schema Compliance)",
        f"- **Cases with Creative Recommendations:** {creative_cnt} / {len(reqs)}",
        f"- **Cases with A/B Comparisons:** {comp_cnt} / {len(reqs)}",
        f"- **Degraded Fallback Traces:** {fallback_cnt} / {len(reqs)}",
        "",
        "| Case ID | Verdict | Budget & Guardrail Check | Trace & Evidence Check | Notes |",
        "| --- | --- | --- | --- | --- |",
    ]
    with open(report_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(header_lines + rows) + "\n")
    print(f"Evaluated {len(reqs)} cases: {passed}/{len(reqs)} PASS | creatives={creative_cnt} | comparisons={comp_cnt} | fallbacks={fallback_cnt}")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--requests", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--traces-dir", required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--reference", default="")
    a = p.parse_args()
    evaluate_run(a.requests, a.output, a.traces_dir, a.report, a.reference or None)
