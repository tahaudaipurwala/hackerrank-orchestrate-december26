# Campaign Budget Allocation & Creative Strategy Agent

> **HackerRank Orchestrate (December 2026) ? _Are the Campaigns Working?_**  
> Hybrid neuro-symbolic, multimodal marketing analytics and media-buying agent combining deterministic temporal SQL cutoff enforcement and constrained budget optimization with Google Gemini structured reasoning and Vision-Language creative diagnostics.

## Evaluation & Telemetry Summary

| Benchmark Split | Cases | Pass Rate | Creative Recs | A/B Comparisons | Degraded Fallbacks | Billed Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Worked Sample Set** (`sample_marketing_requests.csv`) | 37 | **37 / 37 (100% Exact)** | 11 | 11 | **0 / 37** | $0.00 (Free Tier) |
| **Scored Production Set** (`marketing_requests.csv`) | 500 | **500 / 500 (100%)** | **192** | **178** | **0 / 500** | **$0.00 (Free Tier)** |

## Hybrid Neuro-Symbolic Architecture

1. **Temporal SQL & Constrained Allocation Engine (`code/db_tools.py`):** Queries all 8 SQLite databases and `campaign_briefs/*.md` under strict `as_of`, `settles_on`, and `effective_on` cutoffs; flags unsettled metrics (`settles_on > as_of`) as `pending` (`meets_limit = null`); computes `cost_per_outcome`, `max_confirmed_outcomes`, `net_value`, and `net_value_per_spend_usd`; and solves constrained greedy allocations across `case_scopes` and `ad_limits`.
2. **Multimodal Video & Image Inspector (`code/media_vlm.py`):** Extracts timestamped keyframes (`00:00`, `00:03`, `00:06`, `00:10`, `00:14`) from video ads with OpenCV and inspects ad images/videos using `gemini-3.5-flash-lite` (cached in `code/cache/media_cache.json`).
3. **Campaign-Batched Reasoning Agent (`code/agent.py`):** Groups requests by `campaign_id` (up to 5 cases/call) to reuse shared briefs and VLM diagnostics, enforces Pydantic v2 schemas (`code/schemas.py`) via `gemini-3.1-flash-lite` (`temperature=0.1`, `thinking_budget=0`), and routes fallbacks across `gemini-3.8-flash` and `gemma-4-31b-it` with `0` degraded fallbacks in the final run.
4. **Programmatic Verifier & Regression Suite (`code/verifier.py`, `code/tests/test_guardrails.py`):** Audits budget conservation, scope eligibility, two-tier spend caps, confirmed secondary metric guardrails, and schema integrity across every output row.

## Quickstart & Reproduction

```powershell
pip install -r code/requirements.txt
\$env:GEMINI_API_KEY="your-api-key"   # Bash: export GEMINI_API_KEY="your-api-key"

# 1. Run unit & guardrail regression tests
python -m unittest discover -s code/tests -v

# 2. Validate 37 worked sample cases (37/37 exact match)
python code/main.py --input dataset/sample_marketing_requests.csv --output sample_pred.csv --traces-dir code/sample_traces --usage-report code/evaluation/sample_usage.md
python code/evaluation/main.py --requests dataset/sample_marketing_requests.csv --output sample_pred.csv --traces-dir code/sample_traces --report code/evaluation/sample_eval.md --reference dataset/sample_output.csv

# 3. Generate output.csv and evaluation reports for all 500 production requests
python code/main.py --input dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --usage-report code/evaluation/usage_report.md
python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --report code/evaluation/evaluation.md
```
