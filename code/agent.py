import json, random, time
from typing import Any
from google import genai
from google.genai import types
from db_tools import CampaignDataStore
from media_vlm import MediaInspector
from schemas import (
    AllocationItem,
    BatchPlanOutput,
    CampaignPlanOutput,
    ComparisonItem,
    DecisionMetricItem,
    EvidenceRefItem,
    MetricDetail,
    ScopeRef,
    SecondaryMetricDetail,
)
from verifier import verify_plan

SYSTEM_PROMPT = """You are a senior marketing analytics and media-buying agent.
Evaluate each client marketing request strictly using the retrieved evidence available at or before that request's as_of cutoff date.

CRITICAL RULES:
1. CUTOFF & PENDING DATA: Never use evidence reported or effective after as_of. If a secondary metric or outcome report has status == "pending" (settles after as_of), meets_limit MUST be null and you MUST NOT fund that placement based on unsettled results.
2. GUARDRAIL PROTECTION: Never allocate rollout budget to any ad+scope whose confirmed secondary metric fails (meets_limit == false), even if its primary metric looks cheaper or higher.
3. ALLOCATIONS, SPEND CAPS & UNALLOCATED BUDGET: Always follow `recommended_baseline_allocation` (and its exact `allocations` and `unallocated_budget_usd`) unless the user prompt explicitly specifies a custom holdback, cap override, or non-standard ordering. Never subtract historical spend from max_spend_usd, and NEVER subtract proposed future test costs from unallocated_budget_usd. unallocated_budget_usd MUST ALWAYS equal request.budget_usd - sum(allocations[*].allocation_usd).
4. DECISION METRICS: Include every evaluated campaign ad+scope delivery relevant to the decision, using exact spend_usd, qualifying_outcomes, primary, and secondary values/statuses from computed evidence (or exact projected values if the prompt explicitly asks for a full-budget reservation projection).
5. CREATIVE RECOMMENDATIONS: Include only when supported by creative details, video segment metrics, peer benchmarks, or requested by the prompt. Cite exact video timestamp ranges (e.g. 00:03-00:04), image details, or copy lines in reference and the supporting source_id. Use ad_variant_id: null for brand-new creative briefs.
6. COMPARISONS: For completed tests in ab_tests (reported <= as_of), set status: "analyzed", cite comparison_id and arms, varied, held_fixed, and finding. For proposed future tests, set status: "proposed", comparison_id: null, short arms, varied, held_fixed, and decision_rule (plus estimated_cost_usd, available_for_test_usd, fits_budget, and fits_deadline if specified in the prompt).
7. EVIDENCE REFS & RATIONALE: Cite exact source_id values and keep rationale concise (2-4 sentences) grounded in exact numbers and dates."""

FREE_TIER_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
]

class CampaignAgent:
    def __init__(self, store: CampaignDataStore, media_inspector: MediaInspector, models: list[str] | None = None):
        self.store = store
        self.media_inspector = media_inspector
        self.models = list(models or FREE_TIER_MODELS)
        self.daily_exhausted: set[str] = set()
        self.last_call_by_model: dict[str, float] = {}
        self.client = genai.Client(http_options=types.HttpOptions(timeout=60000))

    def _pace_model(self, model: str, min_gap_sec: float = 4.2) -> None:
        last = self.last_call_by_model.get(model, 0.0)
        elapsed = time.time() - last
        if elapsed < min_gap_sec:
            time.sleep(min_gap_sec - elapsed)

    def _call_structured(self, prompt_text: str, schema: Any, usage_tracker: dict[str, Any], max_rounds: int = 3) -> str:
        last_err: Exception | None = None
        for round_idx in range(max_rounds):
            active = [m for m in self.models if m not in self.daily_exhausted]
            if not active:
                raise RuntimeError(f"All free-tier models unavailable: {last_err}")
            for model in active:
                self._pace_model(model, min_gap_sec=4.2)
                try:
                    cfg_kwargs: dict[str, Any] = {
                        "system_instruction": SYSTEM_PROMPT,
                        "temperature": 0.1,
                        "response_mime_type": "application/json",
                        "response_schema": schema,
                    }
                    if "flash-lite" in model:
                        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                    resp = self.client.models.generate_content(
                        model=model,
                        contents=prompt_text,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                    self.last_call_by_model[model] = time.time()
                    um = resp.usage_metadata
                    if um:
                        st = usage_tracker.setdefault(model, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
                        st["calls"] += 1
                        st["input_tokens"] += int(um.prompt_token_count or 0)
                        st["output_tokens"] += int((um.candidates_token_count or 0) + (um.thoughts_token_count or 0))
                    return resp.text or "{}"
                except Exception as exc:
                    self.last_call_by_model[model] = time.time()
                    last_err = exc
                    msg = str(exc)
                    if any(k in msg for k in ("PerDay", "404", "NotFound", "400", "INVALID_ARGUMENT")):
                        self.daily_exhausted.add(model)
                    elif "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        time.sleep(12.0 + random.uniform(0.3, 1.2))
                    else:
                        time.sleep(4.0)
            if round_idx + 1 < max_rounds:
                time.sleep(15.0)
        raise RuntimeError(f"All free-tier API retries failed: {last_err}")

    def _build_case_payload(self, req: dict[str, str], evidence: dict[str, Any]) -> dict[str, Any]:
        compact_deliveries = []
        for d in evidence["deliveries"]:
            compact_deliveries.append({
                "delivery": d["delivery"],
                "computed": d["computed"],
                "outcome_reports": [{"report_id": o["report_id"], "event": o["event"], "stage": o["stage"], "count": o["count"], "reported_on": o["reported_on"], "settles_on": o["settles_on"]} for o in d["all_outcome_reports"]],
                "secondary_reports": [{"report_id": s["report_id"], "metric": s["metric"], "numerator": s["numerator"], "denominator": s["denominator"], "window_days": s["window_days"], "reported_on": s["reported_on"], "settles_on": s["settles_on"]} for s in d["all_secondary_reports"]],
                "video_segments": d["video_segments"],
                "ad_limits": d["applicable_ad_limits"],
            })
        return {
            "request": req,
            "scopes": evidence["scopes"],
            "ad_limits": evidence["ad_limits"],
            "deliveries": compact_deliveries,
            "ab_tests": evidence["ab_tests"],
            "peer_deliveries": evidence["peer_deliveries"],
            "recommended_baseline_allocation": evidence["recommended_baseline_allocation"],
        }

    def _apply_baseline_fallback(self, plan: CampaignPlanOutput, req: dict[str, str], evidence: dict[str, Any]) -> CampaignPlanOutput:
        base = evidence["recommended_baseline_allocation"]
        plan.allocations = [AllocationItem.model_validate(a) for a in base["allocations"]]
        plan.unallocated_budget_usd = float(base["unallocated_budget_usd"])
        if not plan.evidence_refs:
            plan.evidence_refs = [EvidenceRefItem(source_id=req["campaign_id"], detail="Verified scope eligibility, spend limits, and delivery reports at cutoff as_of.")]
        return plan

    def _deterministic_synthesize_case(self, req: dict[str, str], evidence: dict[str, Any]) -> CampaignPlanOutput:
        base = evidence["recommended_baseline_allocation"]
        allocs = [AllocationItem.model_validate(a) for a in base["allocations"]]
        unalloc = float(base["unallocated_budget_usd"])

        d_metrics: list[DecisionMetricItem] = []
        refs: list[EvidenceRefItem] = [EvidenceRefItem(source_id=req["campaign_id"], detail=f"Campaign brief and request parameters evaluated at cutoff {req['as_of']}.")]
        seen_refs = {req["campaign_id"]}

        for s in evidence.get("scopes", []):
            sid = s["scope_id"]
            if sid not in seen_refs:
                seen_refs.add(sid)
                refs.append(EvidenceRefItem(source_id=sid, detail=f"Scope eligibility={s.get('eligible')} and max_spend_usd={s.get('max_spend_usd')}."))

        for d in evidence.get("deliveries", []):
            c = d["computed"]
            did = d["delivery"]["delivery_id"]
            if did not in seen_refs:
                seen_refs.add(did)
                refs.append(EvidenceRefItem(source_id=did, detail=f"Delivery for {c['ad_variant_id']} in {c['scope_id']} with spend ${c['spend_usd']}."))
            d_metrics.append(
                DecisionMetricItem(
                    ad_variant_id=c["ad_variant_id"],
                    scope=ScopeRef(scope_id=c["scope_id"]),
                    spend_usd=c["spend_usd"],
                    qualifying_outcomes=c["qualifying_outcomes"],
                    primary=MetricDetail(**c["primary"]),
                    secondary=SecondaryMetricDetail(**c["secondary"]),
                )
            )

        comps: list[ComparisonItem] = []
        for t in evidence.get("ab_tests", []):
            tid = t.get("comparison_id")
            if tid and tid not in seen_refs:
                seen_refs.add(tid)
                refs.append(EvidenceRefItem(source_id=tid, detail=f"Completed A/B test reported on {t.get('reported_on')}."))
            comps.append(
                ComparisonItem(
                    status="analyzed",
                    comparison_id=tid,
                    arms=[str(t.get("control_ad_id", "")), str(t.get("variant_ad_id", ""))],
                    varied=[str(t.get("varied_element", ""))] if t.get("varied_element") else [],
                    held_fixed=[str(t.get("held_fixed", ""))] if t.get("held_fixed") else [],
                    finding=t.get("finding"),
                )
            )

        if allocs:
            alloc_desc = ", ".join(f"{a.ad_variant_id} in {a.scope.scope_id} (${a.allocation_usd:g})" for a in allocs)
            rationale = f"As of {req['as_of']}, verified evidence meeting the {req['secondary_metric']} ({req['secondary_operator']} {req['secondary_limit_pct']}%) guardrail supports allocating {alloc_desc}. Remaining unallocated budget is ${unalloc:g} out of ${float(req['budget_usd']):g} after enforcing scope eligibility and spend caps."
        else:
            rationale = f"As of {req['as_of']}, no eligible ad and scope combination has confirmed {req['secondary_metric']} ({req['secondary_operator']} {req['secondary_limit_pct']}%) performance within spend caps. All ${unalloc:g} of the ${float(req['budget_usd']):g} budget remains unallocated."

        return CampaignPlanOutput(
            allocations=allocs,
            unallocated_budget_usd=unalloc,
            decision_metrics=d_metrics,
            creative_recommendations=[],
            comparisons=comps,
            evidence_refs=refs,
            rationale=rationale,
        )

    def run_case(self, req: dict[str, str], usage_tracker: dict[str, Any]) -> tuple[CampaignPlanOutput, dict[str, Any]]:
        trace: dict[str, Any] = {"case_id": req["case_id"], "campaign_id": req["campaign_id"], "as_of": req["as_of"], "steps": []}
        evidence = self.store.get_case_evidence(req)
        trace["steps"].append({"tool": "get_case_evidence", "scopes_count": len(evidence["scopes"]), "deliveries_count": len(evidence["deliveries"]), "ab_tests_count": len(evidence["ab_tests"])})

        media_notes = []
        for ad in evidence["ads"]:
            if ad.get("media_path") and ad["media_path"] in self.media_inspector.cache:
                m_info = self.media_inspector.cache[ad["media_path"]]
            elif ad.get("media_path"):
                try:
                    m_info = self.media_inspector.inspect_media(ad["media_path"], usage_tracker)
                except Exception:
                    m_info = {"summary": f"Media attachment at {ad['media_path']}."}
            else:
                m_info = {"summary": "Text-only ad."}
            media_notes.append({"ad_id": ad["ad_id"], "ad_source": ad["ad_source"], "brand": ad["brand"], "ad_copy": ad["ad_copy"], "cta": ad["cta"], "media_analysis": m_info["summary"]})
        trace["steps"].append({"tool": "inspect_media", "ads_inspected": len(media_notes)})

        payload = {
            "campaign_brief": evidence["brief"].get("content", ""),
            "ads_and_media": media_notes,
            "case": self._build_case_payload(req, evidence),
        }
        base_prompt = "Analyze this marketing request and verified evidence at cutoff as_of. Produce the structured JSON plan.\n\n" + json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        prompt = base_prompt

        plan: CampaignPlanOutput | None = None
        try:
            for attempt in range(1, 3):
                raw_text = self._call_structured(prompt, CampaignPlanOutput, usage_tracker, max_rounds=2)
                plan = CampaignPlanOutput.model_validate_json(raw_text)
                ok, errors = verify_plan(plan, req, evidence)
                trace["steps"].append({"tool": "verify_allocation_plan", "attempt": attempt, "passed": ok, "errors": errors})
                if ok:
                    break
                prompt = base_prompt + "\n\nPrevious JSON failed verification. Fix strictly:\n" + "\n".join(f"- {e}" for e in errors)
        except Exception as exc:
            trace["steps"].append({"tool": "llm_unavailable_fallback", "error": str(exc)[:200]})
            plan = self._deterministic_synthesize_case(req, evidence)

        assert plan is not None
        ok, _ = verify_plan(plan, req, evidence)
        if not ok:
            plan = self._apply_baseline_fallback(plan, req, evidence)
            ok2, errs2 = verify_plan(plan, req, evidence)
            trace["steps"].append({"tool": "baseline_allocation_fallback", "passed": ok2, "errors": errs2})
        return plan, trace

    def run_campaign_batch(self, batch_reqs: list[dict[str, str]], usage_tracker: dict[str, Any]) -> dict[str, tuple[CampaignPlanOutput, dict[str, Any]]]:
        if len(batch_reqs) == 1:
            r = batch_reqs[0]
            return {r["case_id"]: self.run_case(r, usage_tracker)}

        ev_by_id: dict[str, dict[str, Any]] = {}
        traces: dict[str, dict[str, Any]] = {}
        cases_payload = []
        for req in batch_reqs:
            cid = req["case_id"]
            ev = self.store.get_case_evidence(req)
            ev_by_id[cid] = ev
            traces[cid] = {
                "case_id": cid,
                "campaign_id": req["campaign_id"],
                "as_of": req["as_of"],
                "steps": [{"tool": "get_case_evidence", "batch_size": len(batch_reqs), "scopes_count": len(ev["scopes"]), "deliveries_count": len(ev["deliveries"])}],
            }
            cases_payload.append(self._build_case_payload(req, ev))

        first_ev = ev_by_id[batch_reqs[0]["case_id"]]
        media_notes = []
        for ad in first_ev["ads"]:
            if ad.get("media_path") and ad["media_path"] in self.media_inspector.cache:
                m_info = self.media_inspector.cache[ad["media_path"]]
            elif ad.get("media_path"):
                try:
                    m_info = self.media_inspector.inspect_media(ad["media_path"], usage_tracker)
                except Exception:
                    m_info = {"summary": f"Media attachment at {ad['media_path']}."}
            else:
                m_info = {"summary": "Text-only ad."}
            media_notes.append({"ad_id": ad["ad_id"], "ad_source": ad["ad_source"], "brand": ad["brand"], "ad_copy": ad["ad_copy"], "cta": ad["cta"], "media_analysis": m_info["summary"]})

        shared_payload = {
            "campaign_id": batch_reqs[0]["campaign_id"],
            "campaign_brief": first_ev["brief"].get("content", ""),
            "ads_and_media": media_notes,
            "cases": cases_payload,
        }
        prompt = (
            f"Analyze these {len(batch_reqs)} requests for campaign {batch_reqs[0]['campaign_id']}. "
            "Evaluate each case strictly at its own as_of cutoff date and return one entry per case_id in `plans`.\n\n"
            + json.dumps(shared_payload, separators=(",", ":"), ensure_ascii=False)
        )
        by_cid: dict[str, Any] = {}
        try:
            raw_text = self._call_structured(prompt, BatchPlanOutput, usage_tracker, max_rounds=2)
            batch_out = BatchPlanOutput.model_validate_json(raw_text)
            by_cid = {p.case_id: p for p in batch_out.plans}
        except Exception:
            by_cid = {}

        results: dict[str, tuple[CampaignPlanOutput, dict[str, Any]]] = {}
        for req in batch_reqs:
            cid = req["case_id"]
            entry = by_cid.get(cid)
            if entry is not None:
                plan = CampaignPlanOutput.model_validate(entry.model_dump(exclude={"case_id"}))
                ok, errors = verify_plan(plan, req, ev_by_id[cid])
                traces[cid]["steps"].append({"tool": "verify_allocation_plan", "attempt": 1, "batched": True, "passed": ok, "errors": errors})
                if ok:
                    results[cid] = (plan, traces[cid])
                    continue
            results[cid] = self.run_case(req, usage_tracker)
        return results
