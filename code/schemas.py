from typing import Literal, Optional
from pydantic import BaseModel, Field

class ScopeRef(BaseModel):
    scope_id: str

class AllocationItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: float

class MetricDetail(BaseModel):
    name: str
    value: Optional[float] = None
    unit: str
    status: Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]

class SecondaryMetricDetail(BaseModel):
    name: str
    value: Optional[float] = None
    unit: str
    status: Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
    operator: str
    limit: float
    meets_limit: Optional[bool] = None

class DecisionMetricItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    spend_usd: Optional[float] = None
    qualifying_outcomes: Optional[int] = None
    primary: MetricDetail
    secondary: SecondaryMetricDetail

class CreativeRecommendationItem(BaseModel):
    ad_variant_id: Optional[str] = None
    element: str
    proposed_change: str
    reference: Optional[str] = None
    reason: Optional[str] = None
    source_id: Optional[str] = None

class ComparisonItem(BaseModel):
    status: Literal["analyzed", "proposed"]
    comparison_id: Optional[str] = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    estimated_cost_usd: Optional[float] = None
    available_for_test_usd: Optional[float] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None

class EvidenceRefItem(BaseModel):
    source_id: str
    detail: str

class CampaignPlanOutput(BaseModel):
    allocations: list[AllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float
    decision_metrics: list[DecisionMetricItem] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationItem] = Field(default_factory=list)
    comparisons: list[ComparisonItem] = Field(default_factory=list)
    evidence_refs: list[EvidenceRefItem] = Field(default_factory=list)
    rationale: str

class CasePlanEntry(CampaignPlanOutput):
    case_id: str

class BatchPlanOutput(BaseModel):
    plans: list[CasePlanEntry]
