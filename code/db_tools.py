import glob, os, sqlite3
from typing import Any

class CampaignDataStore:
    def __init__(self, dataset_dir: str = "dataset"):
        self.dataset_dir = dataset_dir
        self.briefs_by_campaign: dict[str, dict[str, str]] = {}
        for path in glob.glob(os.path.join(self.dataset_dir, "campaign_briefs", "*.md")):
            text = open(path, encoding="utf-8").read()
            for line in text.splitlines():
                if "Campaign ID" in line and "`" in line:
                    cid = line.split("`")[1].strip()
                    self.briefs_by_campaign[cid] = {"file": os.path.basename(path), "content": text}
                    break

    def _query(self, db_name: str, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        conn = sqlite3.connect(os.path.join(self.dataset_dir, db_name))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def _solve_baseline_allocation(self, req: dict[str, str], scopes: list[dict[str, Any]], ad_limits: list[dict[str, Any]], enriched: list[dict[str, Any]]) -> dict[str, Any]:
        budget = float(req["budget_usd"])
        obj = req["objective"]
        elig_scopes = {s["scope_id"]: s for s in scopes if s.get("eligible") == 1}
        ad_caps: dict[tuple[str, str], float] = {}
        for x in ad_limits:
            if x.get("max_spend_usd") is not None:
                k = (x["ad_id"], x["scope_id"])
                ad_caps[k] = min(ad_caps.get(k, float("inf")), float(x["max_spend_usd"]))

        candidates: list[tuple[float, str, str, float]] = []
        for d in enriched:
            c = d["computed"]
            sid, aid = c["scope_id"], c["ad_variant_id"]
            if sid not in elig_scopes:
                continue
            p, s = c["primary"], c["secondary"]
            if s["status"] != "confirmed" or s["meets_limit"] is not True:
                continue
            if p["status"] != "confirmed" or p["value"] is None:
                continue
            if obj == "net_value" and p["value"] <= 0:
                continue
            cap = ad_caps.get((aid, sid), float("inf"))
            if cap <= 0:
                continue
            spend = float(c["spend_usd"]) if c.get("spend_usd") else 0.0
            if obj == "cost_per_outcome":
                rank_key = float(p["value"])
            elif obj == "net_value":
                rank_key = -(float(p["value"]) / spend) if spend > 0 else -float(p["value"])
            else:
                rank_key = -(float(p["value"]) / spend) if spend > 0 else -float(p["value"])
            candidates.append((rank_key, aid, sid, cap))

        candidates.sort(key=lambda x: (x[0], x[1], x[2]))
        rem_budget = budget
        rem_scope = {sid: (float(s["max_spend_usd"]) if s.get("max_spend_usd") is not None else float("inf")) for sid, s in elig_scopes.items()}
        allocs = []
        for _, aid, sid, ad_cap in candidates:
            if rem_budget <= 1e-6:
                break
            amt = min(rem_budget, rem_scope[sid], ad_cap)
            if amt > 1e-6:
                val = int(round(amt)) if abs(amt - round(amt)) < 1e-6 else round(amt, 2)
                allocs.append({"ad_variant_id": aid, "scope": {"scope_id": sid}, "allocation_usd": val})
                rem_budget -= amt
                rem_scope[sid] -= amt
        unalloc = int(round(rem_budget)) if abs(rem_budget - round(rem_budget)) < 1e-6 else round(rem_budget, 2)
        return {"allocations": allocs, "unallocated_budget_usd": unalloc}

    def get_case_evidence(self, req: dict[str, str]) -> dict[str, Any]:
        case_id, campaign_id, as_of = req["case_id"], req["campaign_id"], req["as_of"]
        success_event, secondary_metric = req["success_event"], req["secondary_metric"]
        sec_op, sec_limit = req["secondary_operator"], float(req["secondary_limit_pct"])
        outcome_val = float(req["outcome_value_usd"]) if req.get("outcome_value_usd") else None
        incentive_cost = float(req["incentive_cost_usd"]) if req.get("incentive_cost_usd") else 0.0

        brief = self.briefs_by_campaign.get(campaign_id, {"file": None, "content": ""})
        scopes = self._query("case_scopes.sqlite", "SELECT * FROM case_scopes WHERE case_id = ?", (case_id,))
        scope_ids = [s["scope_id"] for s in scopes]
        ads = self._query("ads.sqlite", "SELECT * FROM ads WHERE campaign_id = ?", (campaign_id,))
        ads_by_id = {a["ad_id"]: a for a in ads}
        if not scope_ids:
            return {"brief": brief, "scopes": [], "ads": ads, "ad_limits": [], "deliveries": [], "ab_tests": [], "peer_deliveries": [], "recommended_baseline_allocation": {"allocations": [], "unallocated_budget_usd": float(req["budget_usd"])}}

        ph = ",".join("?" for _ in scope_ids)
        deliveries = self._query("delivery_report.sqlite", f"SELECT * FROM delivery_report WHERE scope_id IN ({ph}) AND delivery_date <= ?", (*scope_ids, as_of))
        ad_limits = self._query("ad_limits.sqlite", f"SELECT * FROM ad_limits WHERE scope_id IN ({ph}) AND reported_on <= ? AND effective_on <= ?", (*scope_ids, as_of, as_of))
        d_ids = [d["delivery_id"] for d in deliveries]

        outs_by_d, secs_by_d, vids_by_d, ab_tests = {}, {}, {}, []
        if d_ids:
            dph = ",".join("?" for _ in d_ids)
            for r in self._query("outcome_reports.sqlite", f"SELECT * FROM outcome_reports WHERE delivery_id IN ({dph}) AND reported_on <= ? ORDER BY reported_on ASC", (*d_ids, as_of)):
                outs_by_d.setdefault(r["delivery_id"], []).append(r)
            for r in self._query("secondary_reports.sqlite", f"SELECT * FROM secondary_reports WHERE delivery_id IN ({dph}) AND reported_on <= ? ORDER BY reported_on ASC", (*d_ids, as_of)):
                secs_by_d.setdefault(r["delivery_id"], []).append(r)
            for r in self._query("video_segment_metrics.sqlite", f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({dph}) AND reported_on <= ? ORDER BY segment_start_ms ASC", (*d_ids, as_of)):
                vids_by_d.setdefault(r["delivery_id"], []).append(r)
            ab_tests = self._query("ab_tests.sqlite", f"SELECT * FROM ab_tests WHERE delivery_id IN ({dph}) AND reported_on <= ?", (*d_ids, as_of))

        peer_ids = [a["ad_id"] for a in ads if a["ad_source"] == "peer"]
        peer_deliveries = []
        if peer_ids:
            pph = ",".join("?" for _ in peer_ids)
            for pd in self._query("delivery_report.sqlite", f"SELECT * FROM delivery_report WHERE ad_id IN ({pph}) AND delivery_date <= ?", (*peer_ids, as_of)):
                pid = pd["delivery_id"]
                peer_deliveries.append({
                    "delivery": pd,
                    "scope": self._query("case_scopes.sqlite", "SELECT * FROM case_scopes WHERE scope_id = ?", (pd["scope_id"],)),
                    "outcomes": self._query("outcome_reports.sqlite", "SELECT * FROM outcome_reports WHERE delivery_id = ? AND reported_on <= ?", (pid, as_of)),
                    "secondary": self._query("secondary_reports.sqlite", "SELECT * FROM secondary_reports WHERE delivery_id = ? AND reported_on <= ?", (pid, as_of)),
                    "video_segments": self._query("video_segment_metrics.sqlite", "SELECT * FROM video_segment_metrics WHERE delivery_id = ? AND reported_on <= ? ORDER BY segment_start_ms ASC", (pid, as_of)),
                })

        enriched = []
        for d in deliveries:
            did = d["delivery_id"]
            d_outs, d_secs, d_vids = outs_by_d.get(did, []), secs_by_d.get(did, []), vids_by_d.get(did, [])
            m_outs = [o for o in d_outs if o["event"] == success_event]
            l_out = m_outs[-1] if m_outs else None
            q_count, out_status = None, "unavailable"
            if l_out:
                if l_out["count"] is None or (l_out["settles_on"] and l_out["settles_on"] > as_of):
                    out_status = "pending"
                else:
                    out_status, q_count = "confirmed", int(l_out["count"])

            obj, spend = req["objective"], float(d["spend_usd"])
            prim_val, prim_status, net_per_spend = None, out_status, None
            prim_unit = "USD" if obj in ("cost_per_outcome", "net_value") else "count"
            if out_status == "confirmed" and q_count is not None:
                if obj == "cost_per_outcome":
                    prim_val = round(spend / q_count, 4) if q_count > 0 else None
                    if q_count == 0:
                        prim_status = "unavailable"
                elif obj == "max_confirmed_outcomes":
                    prim_val = q_count
                elif obj == "net_value":
                    if outcome_val is not None:
                        prim_val = round(q_count * (outcome_val - incentive_cost) - spend, 4)
                        if spend > 0:
                            net_per_spend = round(prim_val / spend, 4)
                    else:
                        prim_status = "projected"

            m_secs = [s for s in d_secs if s["metric"] == secondary_metric]
            l_sec = m_secs[-1] if m_secs else None
            sec_val, sec_status, meets_limit = None, "unavailable", None
            if l_sec:
                if l_sec["numerator"] is None or (l_sec["settles_on"] and l_sec["settles_on"] > as_of):
                    sec_status = "pending"
                elif l_sec["denominator"] and l_sec["denominator"] > 0:
                    sec_status = "confirmed"
                    sec_val = round((l_sec["numerator"] / l_sec["denominator"]) * 100.0, 2)
                    meets_limit = (sec_val <= sec_limit) if sec_op == "<=" else (sec_val >= sec_limit)

            enriched.append({
                "delivery": d,
                "ad": ads_by_id.get(d["ad_id"]),
                "all_outcome_reports": d_outs,
                "all_secondary_reports": d_secs,
                "video_segments": d_vids,
                "applicable_ad_limits": [x for x in ad_limits if x["scope_id"] == d["scope_id"] and x["ad_id"] == d["ad_id"]],
                "computed": {
                    "ad_variant_id": d["ad_id"],
                    "scope_id": d["scope_id"],
                    "spend_usd": spend,
                    "qualifying_outcomes": q_count,
                    "net_value_per_spend_usd": net_per_spend,
                    "primary": {"name": obj, "value": prim_val, "unit": prim_unit, "status": prim_status},
                    "secondary": {"name": secondary_metric, "value": sec_val, "unit": "percent", "status": sec_status, "operator": sec_op, "limit": sec_limit, "meets_limit": meets_limit},
                },
            })
        baseline = self._solve_baseline_allocation(req, scopes, ad_limits, enriched)
        return {"brief": brief, "scopes": scopes, "ads": ads, "ad_limits": ad_limits, "deliveries": enriched, "ab_tests": ab_tests, "peer_deliveries": peer_deliveries, "recommended_baseline_allocation": baseline}
