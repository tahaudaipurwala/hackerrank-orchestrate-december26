import argparse, csv, json, os
from typing import Any
from agent import CampaignAgent
from db_tools import CampaignDataStore
from media_vlm import MediaInspector
from schemas import CampaignPlanOutput

CSV_HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
MODEL_PRICING_PER_1M = {
    "gemini-3.5-flash": {"input": 0.75, "output": 3.75},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75},
    "gemma-4-31b-it": {"input": 0.0, "output": 0.0},
}

def fmt_num(val: float) -> str:
    return str(int(round(val))) if abs(val - round(val)) < 1e-6 else str(round(val, 2))

def compact_json(items: list[Any]) -> str:
    return json.dumps(items, separators=(",", ":"), ensure_ascii=False)

def plan_to_csv_row(case_id: str, plan: CampaignPlanOutput) -> dict[str, str]:
    allocs = [a.model_dump() for a in plan.allocations]
    for a in allocs:
        if abs(a["allocation_usd"] - round(a["allocation_usd"])) < 1e-6:
            a["allocation_usd"] = int(round(a["allocation_usd"]))
    comps = []
    for c in plan.comparisons:
        d = c.model_dump()
        d.pop("decision_rule" if d["status"] == "analyzed" else "finding", None)
        for k in ("estimated_cost_usd", "available_for_test_usd", "fits_budget", "fits_deadline"):
            if d.get(k) is None:
                d.pop(k, None)
        comps.append(d)
    return {
        "case_id": case_id,
        "allocations_json": compact_json(allocs),
        "unallocated_budget_usd": fmt_num(plan.unallocated_budget_usd),
        "decision_metrics_json": compact_json([d.model_dump() for d in plan.decision_metrics]),
        "creative_recommendations_json": compact_json([c.model_dump() for c in plan.creative_recommendations]),
        "comparisons_json": compact_json(comps),
        "evidence_refs_json": compact_json([r.model_dump() for r in plan.evidence_refs]),
        "rationale": " ".join(plan.rationale.split()),
    }

def write_usage_report(path: str, usage_tracker: dict[str, Any], num_requests: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = [
        "# Token Usage and Cost Analysis",
        "",
        f"- **Scored Requests Processed:** {num_requests}",
        "- **Billing Tier:** Google Gemini API Free Tier ($0.00 actual billed cost; standard API list-price equivalent shown below)",
        "",
        "| Provider | Model | Model Calls | Input Tokens | Output Tokens | Total Tokens | List-Price Equiv. (USD) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    g_calls = g_in = g_out = 0
    g_cost = 0.0
    for model, st in sorted(usage_tracker.items()):
        calls, inp, out = st["calls"], st["input_tokens"], st["output_tokens"]
        rates = MODEL_PRICING_PER_1M.get(model, {"input": 0.30, "output": 2.50})
        cost = (inp / 1e6) * rates["input"] + (out / 1e6) * rates["output"]
        g_calls += calls; g_in += inp; g_out += out; g_cost += cost
        lines.append(f"| Google Gemini | `{model}` | {calls} | {inp:,} | {out:,} | {inp+out:,} | ${cost:.4f} |")
    g_tot = g_in + g_out
    lines.extend([
        f"| **Total** | **All Models** | **{g_calls}** | **{g_in:,}** | **{g_out:,}** | **{g_tot:,}** | **${g_cost:.4f} ($0.00 Free Tier)** |",
        "",
        "## Per-Request Averages",
        "",
        f"- **Average Tokens per Request:** {(g_tot/num_requests if num_requests else 0):,.1f} tokens",
        f"- **Estimated Cost per Request:** ${(g_cost/num_requests if num_requests else 0):.5f} ($0.00 Free Tier)",
    ])
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="dataset/marketing_requests.csv")
    p.add_argument("--output", default="output.csv")
    p.add_argument("--dataset-dir", default="dataset")
    p.add_argument("--traces-dir", default="code/traces")
    p.add_argument("--usage-report", default="code/evaluation/usage_report.md")
    p.add_argument("--batch-size", type=int, default=5)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--force", action="store_true")
    args = p.parse_args()

    agent = CampaignAgent(CampaignDataStore(args.dataset_dir), MediaInspector(args.dataset_dir))
    requests = list(csv.DictReader(open(args.input, encoding="utf-8")))
    if args.limit > 0:
        requests = requests[:args.limit]
    os.makedirs(args.traces_dir, exist_ok=True)
    usage_tracker: dict[str, Any] = {}
    rows_by_cid: dict[str, dict[str, str]] = {}

    pending_by_camp: dict[str, list[dict[str, str]]] = {}
    for req in requests:
        cid = req["case_id"]
        trace_path = os.path.join(args.traces_dir, f"{cid}.json")
        if os.path.exists(trace_path) and not args.force:
            saved = json.load(open(trace_path, encoding="utf-8"))
            rows_by_cid[cid] = saved["output"]
            for mod, st in saved.get("usage_delta", {}).items():
                m = usage_tracker.setdefault(mod, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
                m["calls"] += st["calls"]
                m["input_tokens"] += st["input_tokens"]
                m["output_tokens"] += st["output_tokens"]
        else:
            pending_by_camp.setdefault(req["campaign_id"], []).append(req)

    print(f"Loaded {len(rows_by_cid)} cached cases; {len(requests) - len(rows_by_cid)} pending across {len(pending_by_camp)} campaigns.")
    batches: list[list[dict[str, str]]] = []
    for camp_reqs in pending_by_camp.values():
        for i in range(0, len(camp_reqs), max(1, args.batch_size)):
            batches.append(camp_reqs[i : i + max(1, args.batch_size)])

    for b_idx, batch in enumerate(batches, start=1):
        snap_before = {k: dict(v) for k, v in usage_tracker.items()}
        batch_res = agent.run_campaign_batch(batch, usage_tracker)
        batch_delta: dict[str, dict[str, int]] = {}
        for mod, st in usage_tracker.items():
            prev = snap_before.get(mod, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
            if st["calls"] > prev["calls"]:
                batch_delta[mod] = {
                    "calls": st["calls"] - prev["calls"],
                    "input_tokens": st["input_tokens"] - prev["input_tokens"],
                    "output_tokens": st["output_tokens"] - prev["output_tokens"],
                }
        for i, req in enumerate(batch):
            cid = req["case_id"]
            plan, trace = batch_res[cid]
            row = plan_to_csv_row(cid, plan)
            rows_by_cid[cid] = row
            trace_path = os.path.join(args.traces_dir, f"{cid}.json")
            with open(trace_path, "w", encoding="utf-8", newline="\n") as tf:
                json.dump({"request": req, "output": row, "trace": trace, "usage_delta": (batch_delta if i == 0 else {})}, tf, indent=2, ensure_ascii=False)
        print(f"[Batch {b_idx}/{len(batches)}] Completed {len(rows_by_cid)}/{len(requests)} cases")

    rows_out = [rows_by_cid[r["case_id"]] for r in requests]
    with open(args.output, "w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=CSV_HEADER, lineterminator="\n")
        w.writeheader()
        w.writerows(rows_out)
    write_usage_report(args.usage_report, usage_tracker, len(requests))
    print(f"Wrote {len(rows_out)} rows to {args.output}")

if __name__ == "__main__":
    main()
