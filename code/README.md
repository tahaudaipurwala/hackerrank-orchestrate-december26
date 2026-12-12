# Campaign Budget Allocation & Creative Strategy Agent

## Overview
Multimodal marketing budget allocation and creative strategy agent for HackerRank Orchestrate (*Are the Campaigns Working?*):
- `db_tools.py`: Enforces strict `as_of`, `settles_on`, and `effective_on` cutoff filtering across all 8 SQLite databases, computes primary (`cost_per_outcome`, `max_confirmed_outcomes`, `net_value`, `net_value_per_spend_usd`) and secondary guardrail metrics, and solves constrained greedy allocations under `case_scopes` and `ad_limits`.
- `media_vlm.py`: Extracts timestamped keyframes from campaign videos (`00:00`, `00:03`, `00:06`, `00:10`, `00:14`) and inspects local ad images/videos using `gemini-3.5-flash-lite` (cached to `cache/media_cache.json`).
- `agent.py`: Groups requests by `campaign_id` into batches of up to 5 requests per call using `gemini-3.1-flash-lite` (with automatic fallback to `gemini-3.8-flash` / `gemma-4-31b-it` and deterministic SQLite synthesis resilience) with Pydantic structured outputs.
- `verifier.py`: Programmatically verifies budget conservation, scope eligibility, two-tier spend caps, and secondary metric guardrails on every output row.
- `evaluation/main.py`: Audits every scored case across budget, guardrail, trace, and schema checks, generating `evaluation/evaluation.md`.

## Setup
Install dependencies and set `GEMINI_API_KEY`:

    pip install -r code/requirements.txt
    export GEMINI_API_KEY="your-api-key"

## Reproduce `output.csv` and Evaluation Reports
Run from the repository root (where `dataset/` is located):

    python code/main.py --input dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --usage-report code/evaluation/usage_report.md
    python code/evaluation/main.py --requests dataset/marketing_requests.csv --output output.csv --traces-dir code/traces --report code/evaluation/evaluation.md

## Cost, Nondeterminism & Reproducibility
- **Models:** `gemini-3.1-flash-lite` (primary structured reasoning, `thinking_budget=0`), `gemini-3.8-flash` / `gemma-4-31b-it` (fallback routing), and `gemini-3.5-flash-lite` (multimodal media inspection).
- **Billing & Usage:** Executed on Google Gemini API Free Tier ($0.00 actual billed cost; 441 model calls and 4,168,846 total tokens across 500 requests, averaging 8,337.7 tokens/request). Full breakdown is in `code/evaluation/usage_report.md`.
- **Determinism:** SQL aggregations, cutoff filters, guardrail comparisons, and constrained budget allocations are deterministic in Python; LLM synthesis runs at `temperature=0.1` with schema-constrained JSON output, deterministic post-generation verification, and per-case trace checkpoints in `code/traces/`.
