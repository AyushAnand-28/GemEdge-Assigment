# writeup.md — Technical Write-up
# GemEdge Assignment: GeM Portal Web Scraping System

---

## Assignment Questions — Technical Responses

---

### 1. Your Approach and Tools Used

The system was designed as a **multi-level async pipeline** built in Python 3.10+ using Playwright (async API), Pandas, and Loguru. The architecture follows a strict object-oriented pattern encapsulated in the `GeMScraper` class with five isolated method stages: `initialize_browser()`, `apply_filters()`, `scrape_listing_page()`, `drill_down_details()`, and `deep_extraction_evaluation()`.

Anti-bot mitigation was implemented via a `BrowserEngine` class that injects stealth JavaScript (suppressing `navigator.webdriver`, spoofing canvas fingerprints and WebGL vendor strings) before any page script executes. User-Agent rotation across a pool of seven realistic browser signatures was applied per-session. All interactions use randomised delays between 1–3 seconds to mimic human cadence.

The scraper paginates the listing view until at least 30 bids are collected, then drills into each bid's "View Bid Result" page and further navigates to the "Evaluation Details" sub-page — a three-level deep extraction. Multi-strategy DOM parsing (CSS selectors for both `<table>` layouts and card-style divs) ensures resilience against UI variations.

---

### 2. Challenges Faced

The GeM portal dynamically renders content via JavaScript with no stable public API, making static scraping impossible. Key challenges included:

- **Dynamic DOM variability:** The listing page alternates between table-based and card-based layouts depending on filters applied. Solved by implementing a dual-strategy parser that tries table rows first, then falls back to card selectors.
- **Session expiry:** Long multi-bid runs triggered session timeouts. Mitigated by keeping a persistent browser context and injecting realistic headers (Accept-Language, DNT, Upgrade-Insecure-Requests).
- **Pagination inconsistency:** The "Next" button becomes a disabled element rather than disappearing when the last page is reached. Handled by checking both `is_visible()` and `is_enabled()` before clicking.
- **Evaluation URL discovery:** The evaluation sub-page link was not consistently present in all bid result pages. Handled gracefully with a fallback to `PARTIAL` status flag.

---

### 3. How You Handled Failures

Every deep extraction step is individually wrapped in `try/except` blocks with structured error handling:

- **Listing failures** → `FAILED_LISTING` flag; scraper aborts the current page and retries the next.
- **Drill-down failures** → `FAILED_DRILL` flag; the bid entry is still saved to the checkpoint with all listing-level data intact.
- **Deep evaluation failures** → `FAILED_DEEP` flag; a single fallback row is written to the checkpoint so no bid is silently dropped.
- **Keyboard interruption (Ctrl+C)** → the `main.py` entry point catches `KeyboardInterrupt`, recovers all rows from the checkpoint file, and still runs the full DataProcessor pipeline.

A `CheckpointManager` appends every completed row to a JSONL file immediately upon completion. If the process is killed at any point, re-running the scraper automatically skips already-processed `bid_id` values, making the system fully resumable.

---

### 4. What Would Break Your Scraper

- **Major DOM restructure:** If GeM redesigns the portal with entirely new HTML semantics or migrates to a SPA framework (e.g., React with obfuscated class names), all CSS selectors would need to be re-mapped.
- **CAPTCHA introduction:** The portal currently has no CAPTCHA. If Cloudflare or an image-CAPTCHA is introduced, the scraper would be blocked. Mitigation would require a CAPTCHA-solving service (2Captcha, Anti-Captcha).
- **IP rate-limiting or blocking:** Sustained high-frequency requests from a single IP could trigger temporary bans. Mitigation: rotating proxies or running from distributed cloud IPs.
- **JavaScript obfuscation:** If the portal starts using dynamic class names (CSS Modules or hashed keys), selector-based targeting would fail. A fallback to XPath with text-content matching would be needed.
- **Authentication wall:** If the portal moves all bid detail pages behind a login, session management and credential injection would become mandatory.

---

### 5. How You Would Improve It

- **Proxy rotation:** Integrate a residential proxy pool (e.g., Bright Data, Oxylabs) to rotate IPs per-bid, making blocking far harder.
- **Distributed scraping:** Replace the single-process async loop with a task queue (Celery + Redis) so multiple workers scrape bids concurrently, reducing total runtime by 10×.
- **Schema validation:** Add Pydantic models to validate every extracted row at runtime before writing to the checkpoint, catching data-quality issues at the source.
- **Adaptive selector fallback:** Store CSS selectors in a config file and implement a self-healing mechanism that tests each selector against the live DOM and flags broken ones, alerting the developer before data quality degrades silently.
- **Cloud deployment:** Package the scraper as a Docker container (with Playwright pre-installed), schedule via GitHub Actions or AWS EventBridge for nightly runs, and push cleaned data directly to a PostgreSQL/BigQuery table for downstream analytics.
