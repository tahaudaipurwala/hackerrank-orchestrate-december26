from typing import Any
from schemas import CampaignPlanOutput

def verify_plan(plan: CampaignPlanOutput, req: dict[str, str], evidence: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    budget = float(req["budget_usd"])
    scopes_by_id = {s["scope_id"]: s for s in evidence.get("scopes", [])}
    valid_ad_ids = {a["ad_id"] for a in evidence.get("ads", []) if a["ad_source"] == "campaign"}

    alloc_sum = round(sum(a.allocation_usd for a in plan.allocations), 4)
    unalloc = round(plan.unallocated_budget_usd, 4)
    if unalloc < -1e-6:
        errors.append(f"unallocated_budget_usd ({unalloc}) cannot be negative.")
    if abs((alloc_sum + unalloc) - round(budget, 4)) > 0.01:
        errors.append(f"Budget mismatch: sum(allocations)={alloc_sum} + unallocated={unalloc} != budget={budget}.")

    scope_totals: dict[str, float] = {}
    ad_limits = evidence.get("ad_limits", [])
    sec_map = {(d["computed"]["ad_variant_id"], d["computed"]["scope_id"]): (d["computed"]["secondary"]["status"], d["computed"]["secondary"]["meets_limit"]) for d in evidence.get("deliveries", [])}

    for alloc in plan.allocations:
        if alloc.allocation_usd < 0:
            errors.append(f"Negative allocation for {alloc.ad_variant_id}: {alloc.allocation_usd}")
        sid, aid = alloc.scope.scope_id, alloc.ad_variant_id
        if sid not in scopes_by_id:
            errors.append(f"Scope {sid} does not belong to case {req['case_id']}.")
            continue
        if scopes_by_id[sid].get("eligible") != 1:
            errors.append(f"Scope {sid} is ineligible.")
        if aid not in valid_ad_ids:
            errors.append(f"Ad {aid} is not an eligible campaign ad for {req['campaign_id']}.")
        scope_totals[sid] = scope_totals.get(sid, 0.0) + alloc.allocation_usd

        m_lims = [x for x in ad_limits if x["scope_id"] == sid and x["ad_id"] == aid and x["max_spend_usd"] is not None]
        if m_lims:
            min_cap = min(float(x["max_spend_usd"]) for x in m_lims)
            if alloc.allocation_usd > min_cap + 0.01:
                errors.append(f"Allocation ${alloc.allocation_usd} for {aid} in {sid} exceeds ad_limit cap ${min_cap}.")

        if (aid, sid) in sec_map:
            st, meets = sec_map[(aid, sid)]
            if st == "confirmed" and meets is False:
                errors.append(f"Allocation to {aid} in {sid} violates confirmed secondary metric limit ({req['secondary_metric']}).")
            elif st == "pending":
                errors.append(f"Allocation to {aid} in {sid} relies on pending secondary metric ({req['secondary_metric']}).")

    for sid, total in scope_totals.items():
        s_cap = scopes_by_id[sid].get("max_spend_usd")
        if s_cap is not None and total > float(s_cap) + 0.01:
            errors.append(f"Total allocation ${total} in {sid} exceeds scope max_spend_usd ${s_cap}.")

    if not plan.evidence_refs:
        errors.append("evidence_refs_json must cite at least one source_id.")
    return (len(errors) == 0), errors
