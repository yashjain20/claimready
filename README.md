# ClaimReady

Medicare Part B wound care billing triage pipeline for skilled nursing facilities.

Pulls patient records from PointClickCare (PCC), extracts wound data from clinical notes and assessments, and routes each patient to a billing decision.

---

## What it does

```
PointClickCare API  →  fast_fetcher.py  →  data/
                                               ↓
                        pipeline.py  →  data/results.json
                                               ↓
                        dashboard.py  →  Streamlit biller UI
```

- Fetches 300 patients across 3 facilities (async, cache-first, 429-resilient)
- Extracts wound fields from structured assessments and narrative notes (3 regex formats + LLM fallback)
- Routes each patient: `auto_accept` / `flag_for_review` / `reject`
- Displays results in a biller dashboard with KPI tiles, a worklist table, and per-patient detail cards

---

## Quickstart

```bash
pip install -r requirements.txt

# optional — only needed for LLM fallback on unstructured notes
export ANTHROPIC_API_KEY=your_key_here

python fast_fetcher.py       # fetch + cache all patient data
python pipeline.py           # extract wound fields + route
streamlit run dashboard.py   # open the biller dashboard
```

Dashboard runs at **http://localhost:8501**

---

## Files

| File | Purpose |
|---|---|
| `fast_fetcher.py` | Async fetch from PCC API, cached to `data/` |
| `pipeline.py` | Load cache → extract → route → `data/results.json` |
| `dashboard.py` | Streamlit biller UI, reads `results.json` |
| `requirements.txt` | `aiohttp requests anthropic pandas streamlit` |

---

## Routing

Gates evaluated in order, first match wins:

| Gate | Check | Decision |
|---|---|---|
| 0 | Duplicate claim signals | `flag_for_review` |
| 1 | Primary payer = MCB | `reject` if not |
| 2 | MCB coverage active | `reject` if not |
| 3 | Active qualifying wound ICD-10 | `reject` if not |
| 4 | Notes or assessments exist | `reject` if not |
| 5 | Extraction succeeded | `reject` if not |
| 6 | Required fields present | `flag_for_review` if missing |
| 7 | Low confidence / LLM source | `flag_for_review` |
| — | All clear | `auto_accept` |

---

## Extraction sources (priority order)

1. Structured assessment sections (WOUND / LOCATION / DRAINAGE)
2. WOUND_INFO slash-delimited narrative
3. Envive structured note
4. Prose shorthand with multi-wound detection
5. LLM fallback via Claude — only when regex finds zero measurements
