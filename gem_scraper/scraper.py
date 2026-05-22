# gem_scraper/scraper.py
# ---------------------------------------------------------------------------
# GeMScraper — Production-grade async scraper for Government e-Marketplace.
#
# Pipeline flow:
#   initialize_browser()
#       └─► apply_filters()
#               └─► scrape_listing_page()       [≥30 bids]
#                       └─► drill_down_details() [per bid → View Bid Result]
#                               └─► deep_extraction_evaluation()
#                                       [per bid → Evaluation Details]
#
# Every deep step is wrapped in try/except.  Failures are logged, flagged as
# FAILED_DRILL / FAILED_DEEP, and execution continues with the next bid.
# Every row is flushed to a JSONL checkpoint immediately after extraction.
# ---------------------------------------------------------------------------

import re
import json
import random
import asyncio
from typing import Any, Dict, List, Optional

from playwright.async_api import Page, TimeoutError as PWTimeout

from gem_scraper.browser    import BrowserEngine
from gem_scraper.checkpoint import CheckpointManager
from gem_scraper.config     import (
    BASE_URL,
    PORTAL_DOMAIN,
    TARGET_BID_COUNT,
    ELEMENT_TIMEOUT_MS,
    NAV_TIMEOUT_MS,
    FILTER_STATUS,
    FILTER_OUTCOME,
    RAW_LISTING_JSON,
    StatusFlag,
)
from gem_scraper.logger import logger


class GeMScraper:
    """
    Multi-level async scraper for the GeM bid portal.

    Usage:
        async with GeMScraper() as scraper:
            rows = await scraper.run()
    """

    def __init__(self) -> None:
        self._engine:     Optional[BrowserEngine]    = None
        self._page:       Optional[Page]             = None
        self._checkpoint: CheckpointManager          = CheckpointManager()
        self._rows:       List[Dict[str, Any]]       = []

    # ── Context-manager support ───────────────────────────────────────────────

    async def __aenter__(self) -> "GeMScraper":
        self._engine = BrowserEngine()
        await self._engine.initialize()
        await self._checkpoint.load()
        return self

    async def __aexit__(self, *_) -> None:
        if self._engine:
            await self._engine.close()

    # =========================================================================
    # PUBLIC ENTRY POINT
    # =========================================================================

    async def run(self) -> List[Dict[str, Any]]:
        """
        Execute the full scraping pipeline and return all collected rows.
        Each row is one vendor-level record for a bid.
        """
        logger.info("=" * 60)
        logger.info("GeMScraper pipeline starting ...")
        logger.info("=" * 60)

        # Open a new tab
        self._page = await self._engine.new_page()

        # ── Step 1: Navigate & apply filters ─────────────────────────────
        await self.apply_filters()

        # ── Step 2: Collect listing-level data (≥30 bids) ────────────────
        listing_entries = await self.scrape_listing_page()
        logger.info(f"Listing scraped: {len(listing_entries)} entries collected.")

        # Persist raw listing for auditability
        RAW_LISTING_JSON.write_text(
            json.dumps(listing_entries, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # ── Step 3 & 4: Drill-down + deep evaluation per bid ─────────────
        for idx, entry in enumerate(listing_entries, start=1):
            bid_id = entry.get("bid_id", f"UNKNOWN_{idx}")

            if self._checkpoint.is_processed(bid_id):
                logger.info(f"[{idx}/{len(listing_entries)}] Skipping {bid_id} (already in checkpoint).")
                continue

            logger.info(f"[{idx}/{len(listing_entries)}] Processing bid: {bid_id}")

            # ── Drill-down: View Bid Result page ──────────────────────────
            drill_data = await self.drill_down_details(
                bid_url=entry.get("bid_detail_url", ""),
                bid_id=bid_id,
            )
            entry.update(drill_data)

            # ── Deep extraction: Evaluation Details ───────────────────────
            if entry.get("eval_url"):
                vendor_rows = await self.deep_extraction_evaluation(
                    evaluation_url=entry["eval_url"],
                    base_entry=entry,
                )
            else:
                # No evaluation URL — create a single row with partial data
                vendor_rows = [self._make_row(entry, {}, StatusFlag.PARTIAL)]

            # Checkpoint every vendor row immediately
            for row in vendor_rows:
                await self._checkpoint.save(row)
                self._rows.append(row)

            # Human-like pause between bids
            await self._engine.human_delay()

        logger.info(f"Pipeline complete. Total rows collected: {len(self._rows)}")
        return self._rows

    # =========================================================================
    # STEP 1 — initialize_browser  (handled via BrowserEngine in __aenter__)
    # =========================================================================

    async def initialize_browser(self) -> None:
        """
        Initialise the Playwright browser with anti-fingerprinting.
        Called automatically by __aenter__; exposed as a named method for
        clarity in the class interface.
        """
        # BrowserEngine.initialize() is called in __aenter__
        logger.info("Browser initialised via BrowserEngine (stealth mode ON).")

    # =========================================================================
    # STEP 2 — apply_filters
    # =========================================================================

    async def apply_filters(self) -> None:
        """
        Navigate to the GeM all-bids page and apply checkbox filters:
            • Status  = Bid/RA Status
            • Outcome = Bid /RA Awarded
        """
        logger.info(f"Navigating to {BASE_URL} ...")
        await self._engine.goto(self._page, BASE_URL, wait_until="networkidle")
        await self._engine.human_delay()

        try:
            logger.debug("Toggling filter: Bid/RA Status")
            # Click the label to switch tabs
            bid_ra_status_label = self._page.locator("label:has-text('Bid/RA Status')").first
            await bid_ra_status_label.wait_for(state="visible", timeout=ELEMENT_TIMEOUT_MS)
            await bid_ra_status_label.click()
            await self._engine.human_delay(1.0, 2.0)

            logger.debug("Toggling filter: Bid /RA Awarded")
            # Wait for Bid /RA Awarded checkbox to be visible and enabled
            awarded_label = self._page.locator("label:has-text('Bid /RA Awarded')").first
            await awarded_label.wait_for(state="visible", timeout=ELEMENT_TIMEOUT_MS)
            await awarded_label.click()
            await self._engine.human_delay(2.0, 4.0)

            # Wait for results container
            await self._page.wait_for_selector(
                "#bidCard, .card, [class*='bid']",
                state="visible",
                timeout=NAV_TIMEOUT_MS,
            )
            await self._engine.human_delay()
            logger.info("Filters applied successfully - awarded bids visible.")

        except Exception as exc:
            logger.warning(
                f"Filter application encountered an issue: {exc}\n"
                "Proceeding with page - will attempt to scrape anyway."
            )

    # =========================================================================
    # STEP 3 — scrape_listing_page
    # =========================================================================

    async def scrape_listing_page(self) -> List[Dict[str, Any]]:
        """
        Extract top-level bid details from the listing page.
        Paginates automatically until TARGET_BID_COUNT entries are collected.

        Fields extracted per entry:
            bid_id, category, buyer, quantity, bid_value, award_date,
            bid_detail_url
        """
        entries: List[Dict[str, Any]] = []
        page_num = 1

        while len(entries) < TARGET_BID_COUNT:
            logger.info(f"Scraping listing page {page_num} (collected so far: {len(entries)}) ...")

            page_entries = await self._extract_listing_rows()
            if not page_entries:
                logger.warning("No entries found on this listing page - stopping pagination.")
                break

            entries.extend(page_entries)
            logger.debug(f"Page {page_num}: {len(page_entries)} entries extracted.")

            if len(entries) >= TARGET_BID_COUNT:
                break

            # ── Try to go to next page ────────────────────────────────────
            went_next = await self._go_to_next_page()
            if not went_next:
                logger.info("No more pages available — pagination exhausted.")
                break

            page_num += 1
            await self._engine.human_delay()

        logger.info(f"Total listing entries collected: {len(entries)}")
        return entries[:TARGET_BID_COUNT]   # honour the cap

    async def _extract_listing_rows(self) -> List[Dict[str, Any]]:
        """
        Parse all bid rows visible on the current listing page.
        Handles both <table> layouts and card-style div layouts.
        """
        entries: List[Dict[str, Any]] = []

        # Strategy: Parse Card-style div layouts (used in the current portal)
        cards = await self._page.query_selector_all("#bidCard .card, .card")
        for card in cards:
            entry = await self._parse_card(card)
            if entry:
                entries.append(entry)

        return entries

    async def _parse_table_row(self, row) -> Optional[Dict[str, Any]]:
        """Extract data from a single <tr> element in the listing table."""
        try:
            cells = await row.query_selector_all("td")
            if len(cells) < 4:
                return None

            texts = [
                (await c.inner_text()).strip() for c in cells
            ]

            # Locate the "View" / detail link
            link_el = await row.query_selector("a[href*='bid'], a:has-text('View')")
            href = ""
            if link_el:
                href = await link_el.get_attribute("href") or ""
                if href and not href.startswith("http"):
                    href = PORTAL_DOMAIN + href

            # Try to extract bid number from first cell or link text
            bid_id = self._clean(texts[0]) or self._extract_bid_id_from_url(href)

            return {
                "bid_id":          bid_id,
                "category":        self._clean(texts[1]) if len(texts) > 1 else "N/A",
                "buyer":           self._clean(texts[2]) if len(texts) > 2 else "N/A",
                "quantity":        self._clean(texts[3]) if len(texts) > 3 else "N/A",
                "bid_value":       self._clean(texts[4]) if len(texts) > 4 else "N/A",
                "award_date":      self._clean(texts[5]) if len(texts) > 5 else "N/A",
                "bid_detail_url":  href,
                "status_flag":     StatusFlag.OK,
            }
        except Exception as exc:
            logger.debug(f"Row parse error: {exc}")
            return None

    async def _parse_card(self, card) -> Optional[Dict[str, Any]]:
        """Extract data from a card-style div element."""
        try:
            # 1. Bid ID
            bid_id_el = await card.query_selector(".bid_no_hover")
            if not bid_id_el:
                return None
            bid_id = (await bid_id_el.inner_text()).strip()

            # 2. Bid Detail URL
            link_el = await card.query_selector("a[href*='getSinglePacketResultView']")
            href = ""
            if link_el:
                href = await link_el.get_attribute("href") or ""
                if href and not href.startswith("http"):
                    href = PORTAL_DOMAIN + href

            # 3. Category / Items
            item_el = await card.query_selector("a[data-toggle='popover']")
            category = "N/A"
            if item_el:
                category = await item_el.get_attribute("data-content") or (await item_el.inner_text()).strip()
            else:
                item_row = await card.query_selector("div.row:has-text('Items:')")
                if item_row:
                    text = await item_row.inner_text()
                    category = text.replace("Items:", "").strip()

            # 4. Quantity
            qty_el = await card.query_selector("div.row:has-text('Quantity:')")
            quantity = "N/A"
            if qty_el:
                text = await qty_el.inner_text()
                quantity = text.replace("Quantity:", "").strip()

            # 5. Buyer / Department
            buyer = "N/A"
            buyer_container = await card.query_selector(".col-md-5")
            if buyer_container:
                rows = await buyer_container.query_selector_all(".row")
                if len(rows) > 1:
                    buyer_lines = []
                    for r in rows[1:]:
                        buyer_lines.append((await r.inner_text()).strip())
                    buyer = " / ".join([line for line in buyer_lines if line])
            
            # 6. Dates
            end_dt_el = await card.query_selector(".end_date")
            end_date = (await end_dt_el.inner_text()).strip() if end_dt_el else "N/A"

            return {
                "bid_id":          bid_id,
                "category":        category,
                "buyer":           buyer,
                "quantity":        quantity,
                "bid_value":       "N/A",  # Not visible on cards
                "award_date":      end_date,  # Use End Date as proxy
                "bid_detail_url":  href,
                "status_flag":     StatusFlag.OK,
            }
        except Exception as exc:
            logger.debug(f"Card parse error: {exc}")
            return None

    async def _go_to_next_page(self) -> bool:
        """
        Click the 'Next' pagination control.
        Returns True if navigation succeeded, False otherwise.
        """
        try:
            next_btn = self._page.locator(
                "#light-pagination a.next, .pagination2 a.next, a.next:has-text('Next')"
            ).first
            is_visible = await next_btn.is_visible()
            is_enabled = await next_btn.is_enabled()

            if not (is_visible and is_enabled):
                return False

            await next_btn.click()
            await self._page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
            await self._engine.human_delay(2.0, 4.0)
            return True
        except Exception as exc:
            logger.debug(f"Next-page navigation failed: {exc}")
            return False

    # =========================================================================
    # STEP 4 — drill_down_details
    # =========================================================================

    async def drill_down_details(
        self, bid_url: str, bid_id: str
    ) -> Dict[str, Any]:
        """
        Open the single-packet bid result page and extract:
          • winner_name   — name of the L1 (winning) vendor
          • winner_price  — final L1 price
          • num_bidders   — total participating vendors
          • bid_value     — contract value shown on the result page   [GAP-1 FIX]
          • award_date    — actual Award Date from the result page    [GAP-2 FIX]
          • eval_url      — URL of the separate Evaluation Details    [GAP-3 FIX]
                            sub-page (if present), else falls back to
                            bid_url so deep extraction can still run.
        """
        # bid_value and award_date are intentionally NOT pre-set to None here.
        # They are only added to result{} when actually extracted from the page,
        # so entry.update(drill_data) never overwrites a card-level fallback with None.
        result: Dict[str, Any] = {
            "winner_name":  None,
            "winner_price": None,
            "num_bidders":  None,
            "eval_url":     bid_url,  # GAP-3: default; overwritten if a sub-link found
            "status_flag":  StatusFlag.OK,
        }

        if not bid_url:
            logger.warning(f"[{bid_id}] No bid URL - skipping drill-down.")
            result["status_flag"] = StatusFlag.FAILED_DRILL
            return result

        try:
            drill_page = await self._engine.new_page()
            await self._engine.goto(drill_page, bid_url, wait_until="domcontentloaded")

            try:
                await drill_page.wait_for_selector("table, .table", timeout=10000)
            except PWTimeout:
                logger.warning(f"[{bid_id}] Bid result table not found on page.")

            # ── GAP-1: Extract bid_value from the result page header ──────────
            # Only written to result if found; preserves card fallback otherwise.
            bid_value_raw = await self._extract_text(
                drill_page,
                [
                    "td:has-text('Contract Value') + td",
                    "td:has-text('Bid Value') + td",
                    "td:has-text('Total Value') + td",
                    ".contract-value",
                    "[class*='contract'] [class*='value']",
                    "[class*='bid-value']",
                ]
            )
            if bid_value_raw and bid_value_raw.strip():
                result["bid_value"] = bid_value_raw.strip()
                logger.debug(f"[{bid_id}] bid_value extracted: {bid_value_raw.strip()}")
            else:
                logger.debug(f"[{bid_id}] bid_value not found on result page; keeping card fallback.")

            # ── GAP-2: Extract actual Award Date from the result page ─────────
            # Only written to result if found; preserves card End Date fallback otherwise.
            award_date_raw = await self._extract_text(
                drill_page,
                [
                    "td:has-text('Award Date') + td",
                    "td:has-text('Date of Award') + td",
                    "td:has-text('Awarded On') + td",
                    ".award-date",
                    "[class*='award'][class*='date']",
                    "span:has-text('Award Date') ~ span",
                    "div:has-text('Award Date') ~ div",
                ]
            )
            if award_date_raw and award_date_raw.strip():
                result["award_date"] = award_date_raw.strip()
                logger.debug(f"[{bid_id}] award_date extracted: {award_date_raw.strip()}")
            else:
                logger.debug(f"[{bid_id}] award_date not found on result page; keeping card End Date fallback.")

            # ── GAP-3: Discover the Evaluation Details sub-page URL ───────────
            # The GeM portal exposes this as a tab or anchor link on the result page.
            eval_link_el = await drill_page.query_selector(
                "a[href*='evaluation'], "
                "a:has-text('Evaluation Detail'), "
                "a:has-text('Evaluation Details'), "
                "a:has-text('View Evaluation'), "
                "a[href*='evalDetail'], "
                "a[href*='eval_detail'], "
                "a[href*='getEvaluation'], "
                "a[href*='EvaluationDetails']"
            )
            if eval_link_el:
                eval_href = await eval_link_el.get_attribute("href") or ""
                if eval_href and not eval_href.startswith("http"):
                    eval_href = PORTAL_DOMAIN + eval_href
                if eval_href and eval_href != bid_url:
                    result["eval_url"] = eval_href
                    logger.info(f"[{bid_id}] Evaluation Details sub-page discovered: {eval_href}")
                else:
                    logger.debug(f"[{bid_id}] No distinct eval sub-page found; will reuse bid result page.")
            else:
                logger.debug(f"[{bid_id}] No evaluation link element found on result page.")

            # ── Extract vendor table for winner / num_bidders ─────────────────
            rows = await drill_page.query_selector_all("table tbody tr")
            if not rows:
                rows = await drill_page.query_selector_all("tr")

            winner_name = None
            winner_price = None
            qualified_bidders = []
            all_bidders_count = 0

            for r in rows:
                cells = await r.query_selector_all("td")
                if len(cells) < 5:
                    continue

                texts = [(await c.inner_text()).strip() for c in cells]
                s_no_str = texts[0]
                if not s_no_str.isdigit():
                    continue

                all_bidders_count += 1
                seller_name = texts[1]
                total_price = texts[3]
                rank        = texts[4]
                status      = texts[5] if len(texts) > 5 else ""

                is_disq = any(
                    kw in status.upper()
                    for kw in ("DISQUALIF", "REJECTED", "INVALID", "BANNED")
                )

                clean_seller = re.sub(r"\(.*?\)", "", seller_name).replace("Under PMA", "").strip()

                if rank.upper() == "L1" and not is_disq:
                    winner_name  = clean_seller
                    winner_price = total_price

                if not is_disq:
                    qualified_bidders.append((clean_seller, total_price, rank))

            # Fallback: if L1 was disqualified, use next-lowest qualified vendor
            if not winner_name and qualified_bidders:
                qualified_bidders.sort(key=lambda x: x[2])
                winner_name  = qualified_bidders[0][0]
                winner_price = qualified_bidders[0][1]

            result["winner_name"]  = winner_name
            result["winner_price"] = winner_price
            result["num_bidders"]  = all_bidders_count

            await drill_page.close()
            logger.info(
                f"[{bid_id}] Drill-down OK — winner={winner_name}, "
                f"price={winner_price}, bidders={all_bidders_count}, "
                f"bid_value={result.get('bid_value', '(card fallback)')}, "
                f"award_date={result.get('award_date', '(card fallback)')}, "
                f"eval_url={result['eval_url']}"
            )

        except Exception as exc:
            logger.error(f"[{bid_id}] Drill-down FAILED: {exc}")
            result["status_flag"] = StatusFlag.FAILED_DRILL
            try:
                await drill_page.close()
            except Exception:
                pass

        return result

    # =========================================================================
    # STEP 5 — deep_extraction_evaluation
    # =========================================================================

    async def deep_extraction_evaluation(
        self,
        evaluation_url: str,
        base_entry: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Navigate to the dedicated Evaluation Details sub-page (GAP-3 FIX) and
        extract vendor-wise quoted prices, ranks, disqualification flags, and
        remarks.  The evaluation_url was discovered (and verified to be distinct
        from the bid result URL) during drill_down_details(); if none was found
        it falls back to the bid result URL so extraction still runs.
        """
        bid_id = base_entry.get("bid_id", "UNKNOWN")
        rows: List[Dict[str, Any]] = []

        try:
            eval_page = await self._engine.new_page()
            logger.info(f"[{bid_id}] Navigating to evaluation sub-page: {evaluation_url}")
            await self._engine.goto(eval_page, evaluation_url, wait_until="domcontentloaded")

            try:
                await eval_page.wait_for_selector("table, .table", timeout=10000)
            except PWTimeout:
                logger.warning(f"[{bid_id}] Evaluation table not found on eval page.")

            vendor_rows_raw = await eval_page.query_selector_all("table tbody tr")
            if not vendor_rows_raw:
                vendor_rows_raw = await eval_page.query_selector_all("tr")

            for tr in vendor_rows_raw:
                cells = await tr.query_selector_all("td")
                if len(cells) < 5:
                    continue

                texts = [(await c.inner_text()).strip() for c in cells]
                s_no_str = texts[0]
                if not s_no_str.isdigit():
                    continue

                seller_name  = texts[1]
                offered_item = texts[2]
                total_price  = texts[3]
                rank         = texts[4]
                # Guard: some rows have fewer than 6 columns (no status column)
                status       = texts[5] if len(texts) > 5 else ""

                is_disq = any(
                    kw in status.upper()
                    for kw in ("DISQUALIF", "REJECTED", "INVALID", "BANNED")
                )

                clean_seller = re.sub(r"\(.*?\)", "", seller_name).replace("Under PMA", "").strip()

                row = self._make_row(
                    base_entry,
                    {
                        "vendor_name":  clean_seller,
                        "vendor_rank":  "DISQUALIFIED" if is_disq else rank,
                        "vendor_price": total_price,
                        "disqualified": status if is_disq else "N/A",
                        "remarks":      status,
                        "eval_url":     evaluation_url,
                    },
                    StatusFlag.OK,
                )
                rows.append(row)

            await eval_page.close()

            if not rows:
                logger.warning(f"[{bid_id}] Evaluation page yielded no vendor rows.")
                rows = [self._make_row(base_entry, {}, StatusFlag.PARTIAL)]
            else:
                logger.info(f"[{bid_id}] Deep extraction OK - {len(rows)} vendor rows.")

        except Exception as exc:
            logger.error(f"[{bid_id}] Deep extraction FAILED: {exc}")
            rows = [self._make_row(base_entry, {}, StatusFlag.FAILED_DEEP)]
            try:
                await eval_page.close()
            except Exception:
                pass

        return rows

    # =========================================================================
    # HELPER UTILITIES
    # =========================================================================

    @staticmethod
    def _make_row(
        base: Dict[str, Any],
        overrides: Dict[str, Any],
        status: str,
    ) -> Dict[str, Any]:
        """
        Merge base listing data + drill-down overrides into a single flat row.
        Forces status_flag and fills None for all absent vendor fields.
        """
        row = {
            # ── Listing-level ────────────────────────────────────────────
            "bid_id":       base.get("bid_id"),
            "category":     base.get("category"),
            "buyer":        base.get("buyer"),
            "quantity":     base.get("quantity"),
            "bid_value":    base.get("bid_value"),
            "award_date":   base.get("award_date"),
            # ── Drill-down level ──────────────────────────────────────────
            "winner_name":  base.get("winner_name"),
            "winner_price": base.get("winner_price"),
            "num_bidders":  base.get("num_bidders"),
            # ── Evaluation level ──────────────────────────────────────────
            "vendor_name":  None,
            "vendor_rank":  None,
            "vendor_price": None,
            "disqualified": "N/A",
            "remarks":      "N/A",
            # ── Metadata ─────────────────────────────────────────────────
            "source_url":   base.get("bid_detail_url"),
            "eval_url":     base.get("eval_url"),
            "status_flag":  status,
            "is_anomaly":   False,
        }
        row.update(overrides)          # apply overrides last
        row["status_flag"] = status    # always enforce status
        return row

    @staticmethod
    async def _extract_text(page: Page, selectors: List[str]) -> Optional[str]:
        """
        Try each CSS selector in order; return the first non-empty inner text.
        Returns None if nothing matches.
        """
        for sel in selectors:
            try:
                el = page.locator(sel).first
                text = await el.inner_text(timeout=3_000)
                cleaned = text.strip()
                if cleaned:
                    return cleaned
            except Exception:
                continue
        return None

    @staticmethod
    def _clean(value: str) -> str:
        """Strip whitespace and normalise internal spaces."""
        return re.sub(r"\s+", " ", str(value).strip()) if value else "N/A"

    @staticmethod
    def _extract_bid_id_from_url(url: str) -> str:
        """Best-effort bid ID extraction from a URL string."""
        # e.g. /bid/123456/view → "123456"
        match = re.search(r"[\\/]([\dGEM\-]+)[\\/]?", url, re.IGNORECASE)
        return match.group(1) if match else "UNKNOWN"
