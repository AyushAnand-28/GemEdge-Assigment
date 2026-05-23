# main.py
# ---------------------------------------------------------------------------
# Entry point for the GeMScraper pipeline.
#
# Usage:
#   python main.py                  # Run full scraping pipeline
#   python main.py --headful        # Run with visible browser
#   python main.py --clear          # Clear checkpoint and restart from scratch
#   python main.py --dry-run        # Validate config/imports without scraping
# ---------------------------------------------------------------------------

import asyncio
import argparse
import json
import sys
import time
from pathlib import Path

from gem_scraper.scraper        import GeMScraper
from gem_scraper.data_processor import DataProcessor
from gem_scraper.checkpoint     import CheckpointManager
from gem_scraper.config         import (
    OUTPUT_DIR,
    CHECKPOINT_FILE,
    FINAL_CSV,
    FINAL_JSON,
)
from gem_scraper.logger import logger
import gem_scraper.config as cfg


# ── CLI argument parsing ──────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="GeMScraper — Production scraper for Government e-Marketplace",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                   Run full pipeline (headless)
  python main.py --headful         Run with visible browser window
  python main.py --clear           Wipe checkpoint and re-scrape everything
  python main.py --dry-run         Validate setup without hitting the portal
  python main.py --count 50        Collect 50 bids (default: 30)
        """,
    )
    parser.add_argument(
        "--headful", action="store_true",
        help="Run browser in non-headless mode (visible window)"
    )
    parser.add_argument(
        "--clear", action="store_true",
        help="Clear existing checkpoint and start fresh"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Validate config and imports, then exit without scraping"
    )
    parser.add_argument(
        "--count", type=int, default=None,
        help="Number of bids to collect (overrides config TARGET_BID_COUNT)"
    )
    parser.add_argument(
        "--summary-only", action="store_true",
        help="Skip scraping; run DataProcessor on existing checkpoint and print summary"
    )
    return parser.parse_args()


# ── Main async pipeline ───────────────────────────────────────────────────────

async def main() -> int:
    """
    Orchestrates the full pipeline:
        1. Argument processing
        2. Checkpoint management
        3. GeMScraper execution
        4. DataProcessor cleaning + export
        5. Summary insights printing
    Returns 0 on success, 1 on fatal error.
    """
    args = parse_args()

    # ── Apply CLI overrides to config ──────────────────────────────────────
    if args.headful:
        cfg.HEADLESS = False
        logger.info("Running in headful (visible browser) mode.")

    if args.count:
        cfg.TARGET_BID_COUNT = args.count
        logger.info(f"Target bid count overridden to: {args.count}")

    # ── Dry-run check ─────────────────────────────────────────────────────
    if args.dry_run:
        logger.info("Dry-run mode: all imports and config validated successfully.")
        logger.info(f"  Output directory:     {OUTPUT_DIR}")
        logger.info(f"  Checkpoint file:      {CHECKPOINT_FILE}")
        logger.info(f"  Target bid count:     {cfg.TARGET_BID_COUNT}")
        logger.info(f"  Browser headless:     {cfg.HEADLESS}")
        return 0

    # ── Summary-only mode (process existing checkpoint) ───────────────────
    if args.summary_only:
        logger.info("Summary-only mode: loading checkpoint …")
        manager = CheckpointManager()
        await manager.load()
        rows = manager.all_rows()
        if not rows:
            logger.error("No checkpoint data found. Run the scraper first.")
            return 1
        _run_processor_and_print(rows)
        return 0

    # ── Clear checkpoint if requested ─────────────────────────────────────
    if args.clear:
        logger.info("--clear flag detected: wiping existing checkpoint …")
        manager = CheckpointManager()
        await manager.clear()

    # ─────────────────────────────────────────────────────────────────────
    # PHASE 1 — SCRAPING
    # ─────────────────────────────────────────────────────────────────────
    start_time = time.perf_counter()
    rows: list = []

    try:
        logger.info("=" * 60)
        logger.info(" PHASE 1 — Web Scraping")
        logger.info("=" * 60)

        async with GeMScraper() as scraper:
            rows = await scraper.run()

    except KeyboardInterrupt:
        logger.warning("Scraping interrupted by user (Ctrl+C). Proceeding to data processing with collected data …")
        # Load whatever was checkpointed before interruption
        manager = CheckpointManager()
        await manager.load()
        rows = manager.all_rows()

    except Exception as exc:
        logger.critical(f"Fatal scraper error: {exc}", exc_info=True)
        # Attempt to recover from checkpoint
        logger.info("Attempting to recover from checkpoint …")
        manager = CheckpointManager()
        await manager.load()
        rows = manager.all_rows()
        if not rows:
            logger.error("No checkpoint data available. Exiting.")
            return 1

    elapsed_scrape = time.perf_counter() - start_time
    logger.info(f"Scraping phase complete in {elapsed_scrape:.1f}s — {len(rows)} rows collected.")

    if not rows:
        logger.error("No data was collected. Check logs for scraping errors.")
        return 1

    # ─────────────────────────────────────────────────────────────────────
    # PHASE 2 — DATA PROCESSING
    # ─────────────────────────────────────────────────────────────────────
    logger.info("=" * 60)
    logger.info(" PHASE 2 — Data Processing & Export")
    logger.info("=" * 60)

    _run_processor_and_print(rows)

    total_elapsed = time.perf_counter() - start_time
    logger.info(f"Total pipeline time: {total_elapsed:.1f}s")
    logger.info(f"Final CSV  → {FINAL_CSV}")
    logger.info(f"Final JSON → {FINAL_JSON}")

    return 0


def _run_processor_and_print(rows: list) -> None:
    """Run DataProcessor pipeline and print the summary insights table."""
    processor = DataProcessor(rows)
    df = processor.run()

    print("\n" + "=" * 60)
    print(" SUMMARY INSIGHTS")
    print("=" * 60)

    try:
        summary = processor.summary()
        print(f"  Total unique bids scraped     : {summary['total_bids']}")
        print(f"  Bids with >2 participants (%) : {summary['pct_more_than_2_bidders']}")
        print(f"  Avg L1→L2 price gap (%)       : {summary['avg_l1_l2_price_gap_pct']}")
        print(f"  Anomalies detected            : {summary['anomaly_count']}")
        if summary["repeat_winners"]:
            print("  Repeat Winners:")
            for vendor, count in summary["repeat_winners"].items():
                print(f"    • {vendor}: {count} wins")
        else:
            print("  Repeat Winners                : None")
    except Exception as exc:
        logger.warning(f"Summary generation failed: {exc}")

    print("=" * 60)
    print(f"  DataFrame shape: {df.shape}")
    print(f"  Columns: {list(df.columns)}")
    print("=" * 60 + "\n")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
