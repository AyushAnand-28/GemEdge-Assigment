# gem_scraper/config.py
# ---------------------------------------------------------------------------
# Centralized configuration for the GeMScraper pipeline.
# All tuneable constants live here so nothing is hardcoded in business logic.
# ---------------------------------------------------------------------------

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ── Project paths ────────────────────────────────────────────────────────────
BASE_DIR        = Path(__file__).resolve().parent.parent
OUTPUT_DIR      = BASE_DIR / "output"
CHECKPOINT_DIR  = BASE_DIR / "checkpoints"
LOG_DIR         = BASE_DIR / "logs"

# Ensure directories exist at import time
for _d in (OUTPUT_DIR, CHECKPOINT_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ── Target URLs ──────────────────────────────────────────────────────────────
BASE_URL        = "https://bidplus.gem.gov.in/all-bids"
PORTAL_DOMAIN   = "https://bidplus.gem.gov.in"

# ── Scraping behaviour ───────────────────────────────────────────────────────
# Minimum entries to collect from the listing page
TARGET_BID_COUNT        = 30

# Human-like random delay range (seconds) between page interactions
DELAY_MIN               = 1.0
DELAY_MAX               = 3.0

# Maximum retry attempts for a single page action before giving up
MAX_RETRIES             = 3

# Playwright navigation / wait timeout (ms)
NAV_TIMEOUT_MS          = 60_000     # 60 s
ELEMENT_TIMEOUT_MS      = 15_000     # 15 s
NETWORK_IDLE_TIMEOUT_MS = 30_000     # 30 s

# ── Browser settings ─────────────────────────────────────────────────────────
HEADLESS                = True       # Set False for visual debugging
BROWSER_CHANNEL         = "chromium" # Options: chromium | firefox | webkit
VIEWPORT                = {"width": 1366, "height": 768}

# ── Output file names ────────────────────────────────────────────────────────
CHECKPOINT_FILE         = CHECKPOINT_DIR / "progress.jsonl"
FINAL_CSV               = OUTPUT_DIR    / "gem_bids_final.csv"
FINAL_JSON              = OUTPUT_DIR    / "gem_bids_final.json"
RAW_LISTING_JSON        = OUTPUT_DIR    / "raw_listing.json"

# ── Filters to apply on the portal ──────────────────────────────────────────
FILTER_STATUS           = "Bid/RA"    # Status dropdown value
FILTER_OUTCOME          = "Awarded"   # Outcome dropdown value

# ── User-Agent pool (extended for rotation) ──────────────────────────────────
USER_AGENTS = [
    # Chrome on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Chrome on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    # Firefox on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) "
    "Gecko/20100101 Firefox/125.0",
    # Edge on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
    # Safari on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_1) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4.1 Safari/605.1.15",
    # Chrome on Linux
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    # Chrome on Android
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.6367.82 Mobile Safari/537.36",
]

# ── Status flags used across the pipeline ───────────────────────────────────
class StatusFlag:
    OK              = "OK"
    FAILED_LISTING  = "FAILED_LISTING"
    FAILED_DRILL    = "FAILED_DRILL"
    FAILED_DEEP     = "FAILED_DEEP"
    PARTIAL         = "PARTIAL"
