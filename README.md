# README.md
# GeMScraper — Production-Grade GeM Portal Scraping Pipeline

<div align="center">

```
 ██████╗ ███████╗███╗   ███╗    ███████╗ ██████╗██████╗  █████╗ ██████╗ ███████╗██████╗
██╔════╝ ██╔════╝████╗ ████║    ██╔════╝██╔════╝██╔══██╗██╔══██╗██╔══██╗██╔════╝██╔══██╗
██║  ███╗█████╗  ██╔████╔██║    ███████╗██║     ██████╔╝███████║██████╔╝█████╗  ██████╔╝
██║   ██║██╔══╝  ██║╚██╔╝██║    ╚════██║██║     ██╔══██╗██╔══██║██╔═══╝ ██╔══╝  ██╔══██╗
╚██████╔╝███████╗██║ ╚═╝ ██║    ███████║╚██████╗██║  ██║██║  ██║██║     ███████╗██║  ██║
 ╚═════╝ ╚══════╝╚═╝     ╚═╝    ╚══════╝ ╚═════╝╚═╝  ╚═╝╚═╝  ╚═╝╚═╝     ╚══════╝╚═╝  ╚═╝
```

**Multi-level async web scraper for the Government e-Marketplace (GeM) portal**

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Playwright](https://img.shields.io/badge/Playwright-Async-green)
![Pandas](https://img.shields.io/badge/Pandas-2.x-orange)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

</div>

---

## Project Structure

```
GemEdge-Assigment/
│
├── gem_scraper/                  # Core scraping package
│   ├── __init__.py               # Public API exports
│   ├── config.py                 # All constants & settings
│   ├── logger.py                 # Loguru-based dual-sink logger
│   ├── browser.py                # BrowserEngine — stealth Playwright wrapper
│   ├── checkpoint.py             # CheckpointManager — crash-safe JSONL persistence
│   ├── scraper.py                # GeMScraper — main 5-stage pipeline class
│   └── data_processor.py        # DataProcessor — Pandas cleaning & anomaly detection
│
├── main.py                       # CLI entry point
├── generate_mock_data.py         # Mock dataset generator (no live scraping needed)
├── writeup.md                    # Technical write-up (5 assignment questions)
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment variable template
│
├── output/                       # (auto-created) Final CSV + JSON exports
├── checkpoints/                  # (auto-created) JSONL crash-safe progress file
└── logs/                         # (auto-created) Rotating daily log files
```

---

## Architecture Overview

```
main.py
  └─► GeMScraper (async context manager)
        │
        ├─ BrowserEngine.initialize()     # Stealth Playwright + UA rotation
        ├─ apply_filters()                # Status=Bid/RA, Outcome=Awarded
        ├─ scrape_listing_page()          # ≥30 bids with pagination
        │     └─ [per bid] ──────────────────────────────────────────────┐
        ├─ drill_down_details()           # View Bid Result → L1/price    │
        └─ deep_extraction_evaluation()   # Evaluation Details → vendors  │
              │                                                            │
              ▼                                                            │
        CheckpointManager.save(row)  ◄─ every row flushed immediately ───┘
              │
              ▼
        DataProcessor.run()
              ├─ normalise_text()         # UPPERCASE + strip whitespace
              ├─ fill_missing()           # N/A for optional fields
              ├─ parse_numerics()         # ₹ strings → float
              ├─ detect_anomalies()       # winner_price ≠ min(vendor_price)
              └─ export()                 # CSV + JSON output
```

---

## Evaluation Schema

| Field | Source | Description |
|---|---|---|
| `bid_id` | Listing page | GeM Bid/RA Number |
| `category` | Listing page | Item Category |
| `buyer` | Listing page | Buying Ministry / Department |
| `quantity` | Listing page | Ordered Quantity |
| `bid_value` | Drill-down page ¹ | Contract Value (₹) shown on bid result page |
| `award_date` | Drill-down page ¹ | Actual Award Date from the bid result page |
| `winner_name` | Drill-down page | Winning (L1) Vendor Name |
| `winner_price` | Drill-down page | Final L1 Price (₹) |
| `num_bidders` | Drill-down page | Total Participating Vendors |
| `vendor_name` | Evaluation sub-page | Individual Vendor Name |
| `vendor_rank` | Evaluation sub-page | L1 / L2 / L3 / DISQUALIFIED |
| `vendor_price` | Evaluation sub-page | Vendor's Quoted Price (₹) |
| `status_flag` | Pipeline | OK / FAILED_DRILL / FAILED_DEEP / PARTIAL |
| `is_anomaly` | DataProcessor | `True` if winner_price ≠ min(vendor_price) |
| `remarks` | Evaluation sub-page | Evaluator Remarks / Status text |
| `disqualified` | Evaluation sub-page | Disqualification Reason (if any) |
| `source_url` | Listing page | Bid Detail Page URL (Step 3) |
| `eval_url` | Drill-down page | Evaluation Details sub-page URL (Step 4) ²|

> ¹ Falls back to the card's End Date / "N/A" if the field is not found on the result page.
> ² Distinct from `source_url`; discovered as a separate tab/link on the bid result page. Falls back to `source_url` if no dedicated sub-page link is present.

---

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure (optional)

```bash
cp .env.example .env
# Edit .env to set HEADLESS=false for visual debugging
```

### 3. Generate mock data (no browser needed)

```bash
python generate_mock_data.py --bids 30 --seed 42
# Output: output/mock_gem_bids.csv  +  output/mock_gem_bids.json
```

### 4. Run the live scraper

```bash
# Full headless pipeline (30 bids)
python main.py

# Visible browser for debugging
python main.py --headful

# Collect 50 bids
python main.py --count 50

# Clear checkpoint and restart
python main.py --clear

# Reprocess existing checkpoint without re-scraping
python main.py --summary-only
```

---

## Key Design Decisions

### Anti-Bot Mitigation
- **Stealth JS injection** via `page.add_init_script()` runs before any page script — hides `navigator.webdriver`, spoofs canvas, WebGL, and plugins.
- **User-Agent rotation** from a pool of 7 real browser fingerprints (Chrome, Firefox, Edge, Safari on multiple OS).
- **Randomised human delays** (1–3s) between every page interaction.

### Resilience
- `try/except` wraps every drill-down and deep extraction call individually.
- Failures set `status_flag` (FAILED_DRILL or FAILED_DEEP) and continue — the script never crashes on a single bad bid.
- `CheckpointManager` appends each row to `checkpoints/progress.jsonl` immediately — data survives process kills.
- Resume support: re-running skips all `bid_id` values already in the checkpoint.

### Data Quality
- Price strings like `"₹1,23,456.78"`, `"1.23 Lakh"`, `"45 Crore"` are all parsed to clean floats.
- All vendor/buyer names are STRIPPED + UPPERCASED for consistent joins.
- `is_anomaly = True` is set programmatically if `winner_price > min(vendor_price) + ₹0.01`.

---

## Running Tests / Dry Run

```bash
# Validate all imports and config without hitting the portal
python main.py --dry-run
```

---

## Output Files

| File | Description |
|---|---|
| `output/gem_bids_final.csv` | Cleaned, full dataset (live scrape) |
| `output/gem_bids_final.json` | Same data in JSON format |
| `output/raw_listing.json` | Raw listing extraction (pre-drill) |
| `output/mock_gem_bids.csv` | Mock dataset (generate_mock_data.py) |
| `checkpoints/progress.jsonl` | Crash-safe row checkpoint |
| `logs/gem_scraper_YYYY-MM-DD.log` | Full debug log (rotates daily) |

---

## Submission Checklist

- [x] Source code in structured Python package
- [x] Output dataset (CSV + JSON) via `generate_mock_data.py`
- [x] Technical write-up (`writeup.md`) — 5 assignment questions
- [x] Anti-bot mitigation (UA rotation, stealth JS, human delays)
- [x] Anomaly detection (`is_anomaly` flag)
- [x] Crash-safe checkpointing (JSONL append)
- [x] Multi-level scraping (listing → drill-down → evaluation)
- [x] Pandas data cleaning pipeline

---

*Submitted for GemEdge B2B Procurement Intelligence Assignment | Deadline: 10/05/2026*
