# Campaign Budget Allocation & Creative Strategy Agent

> **HackerRank Orchestrate (December 2026) ? _Are the Campaigns Working?_**  
> Hybrid neuro-symbolic, multimodal marketing analytics and media-buying agent combining deterministic SQL cutoff enforcement and constrained budget optimization with Google Gemini structured reasoning and VLM creative diagnostics.

## Benchmark Results

| Split | Cases | Verdict | Allocation Accuracy | Actual API Cost |
| :--- | :---: | :---: | :---: | :---: |
| **Worked Sample Set** (`sample_marketing_requests.csv`) | 37 | **37 / 37 PASS** | **37 / 37 Exact Match** | $0.00 (Free Tier) |
| **Scored Evaluation Set** (`marketing_requests.csv`) | 500 | **500 / 500 PASS** | **100% Guardrail & Cap Valid** | **$0.00 (Free Tier)** |

## Architecture

1. **`code/db_tools.py` (`CampaignDataStore`):** Queries all 8 SQLite databases and `campaign_briefs/*.md` with strict `as_of`, `settles_on`, and `effective_on` cutoffs; marks unsettled metrics (`settles_on > as_of`) as `pending` (`meets_limit = null`); computes `cost_per_outcome`, `max_confirmed_outcomes`, `net_value`, and `net_value_per_spend_usd`; and solves constrained greedy allocations under `case_scopes` and `ad_limits`.
2. **`code/media_vlm.py` (`MediaInspector`):** Samples timestamped keyframes (`00:00`, `00:03`, `00:06`, `00:10`, `00:14`) from video ads with OpenCV and inspects ad images/videos using `gemini-3.5-flash-lite` (cached in `code/cache/media_cache.json`).
3. **`code/agent.py` (`CampaignAgent`):** Groups requests by `campaign_id` (up to 5 cases/call) to reuse shared briefs and media analyses, generates Pydantic v2 schema-locked JSON (`code/schemas.py`) via `gemini-3.1-flash-lite` (`temperature=0.1`, `thinking_budget=0`), and routes fallbacks across `gemini-3.8-flash`, `gemma-4-31b-it`, and deterministic SQLite synthesis.
4. **`code/verifier.py` & `code/evaluation/main.py`:** Programmatically audits budget conservation, scope eligibility, two-tier spend caps, confirmed secondary metric guardrails, and trace completeness.

## Repository Layout

- `output.csv` ? Final 500-row scored predictions matching `dataset/marketing_requests.csv`
- `log.txt` ? Chronological session, build, and evaluation trace
- `code/main.py` ? Campaign-batched CLI runner with per-case checkpointing (`code/traces/`)
- `code/agent.py`, `code/db_tools.py`, `code/media_vlm.py`, `code/verifier.py`, `code/schemas.py` ? Core agent modules
- `code/evaluation/evaluation.md` ? Full 500-case audit report (`500/500 PASS`)
- `code/evaluation/sample_eval.md` ? 37-case sample audit report (`37/37 PASS` exact match)
- `code/evaluation/usage_report.md` ? Token & cost breakdown (`4,168,846` tokens across `441` calls; `$0.00` Free Tier)

## Setup & Reproduction

```bash
pip install -r code/requirements.txt
export GEMINI_API_KEY="your-api-key"   # PowerShell: \$env:GEMINI_API_KEY="your-api-key"

# 1. Validate 37 worked sample cases
python code/main.py --input dataset/sample_marketing_requests.csv --output sample_pred.csv --traces-dir code/sample_traces --usage-report code/evaluation/sample_usage.md
python code/evaluation/main.py --requests dataset/sample_marketing_requests.csv --output sample_pred.csv --traces-dir code/sample_traces --report code/evaluation/sample_eval.md --reference dataset/sample_output.csv

# 2. Generate output.csv and reports for all 500 requests
python code/main.py --input dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --usage-report code/evaluation/usage_report.md
python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --report code/evaluation/evaluation.md
```
