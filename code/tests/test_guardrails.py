import csv, json, sys, unittest
sys.path.insert(0, "code")
from db_tools import CampaignDataStore
from schemas import AllocationItem, CampaignPlanOutput, EvidenceRefItem, ScopeRef
from verifier import verify_plan

class TestCampaignGuardrails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = CampaignDataStore("dataset")
        cls.reqs = {r["case_id"]: r for r in csv.DictReader(open("dataset/sample_marketing_requests.csv", encoding="utf-8"))}
        cls.refs = {r["case_id"]: r for r in csv.DictReader(open("dataset/sample_output.csv", encoding="utf-8"))}

    def test_sample_baseline_matches_all_37_exact(self):
        for cid, req in self.reqs.items():
            ev = self.store.get_case_evidence(req)
            base = ev["recommended_baseline_allocation"]
            pred = {(a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2)) for a in base["allocations"]}
            ref = {(a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2)) for a in json.loads(self.refs[cid]["allocations_json"])}
            self.assertEqual(pred, ref, f"Mismatch on {cid}")

    def test_verifier_rejects_budget_overflow(self):
        req = self.reqs["case_01"]
        ev = self.store.get_case_evidence(req)
        bad_plan = CampaignPlanOutput(
            allocations=[AllocationItem(ad_variant_id="ad_01", scope=ScopeRef(scope_id="scope_01"), allocation_usd=999999.0)],
            unallocated_budget_usd=0.0,
            evidence_refs=[EvidenceRefItem(source_id=req["campaign_id"], detail="Test")],
            rationale="Overflow test.",
        )
        ok, errs = verify_plan(bad_plan, req, ev)
        self.assertFalse(ok)
        self.assertTrue(len(errs) > 0)

if __name__ == "__main__":
    unittest.main()
