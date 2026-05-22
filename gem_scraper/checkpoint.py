# gem_scraper/checkpoint.py
# ---------------------------------------------------------------------------
# CheckpointManager — append-only JSONL checkpoint file.
# Each successfully scraped bid row is flushed to disk immediately so that
# no data is lost if the process crashes mid-run.
# On resume, already-processed bid IDs are skipped automatically.
# ---------------------------------------------------------------------------

import json
import asyncio
from pathlib import Path
from typing import Any, Dict, Set

import aiofiles

from gem_scraper.config import CHECKPOINT_FILE
from gem_scraper.logger import logger


class CheckpointManager:
    """
    Thread-safe, async-friendly checkpoint manager.

    Usage:
        manager = CheckpointManager()
        await manager.load()                  # load existing progress
        await manager.save(row_dict)          # persist one row
        already_done = manager.processed_ids  # set of bid_ids seen
    """

    def __init__(self, filepath: Path = CHECKPOINT_FILE) -> None:
        self._filepath    = filepath
        self._lock        = asyncio.Lock()
        self.processed_ids: Set[str] = set()
        self._rows: list[Dict[str, Any]] = []

    # ── Public interface ─────────────────────────────────────────────────────

    async def load(self) -> None:
        """
        Load existing checkpoint entries from the JSONL file.
        Populates processed_ids so already-scraped bids are skipped.
        """
        if not self._filepath.exists():
            logger.info("No existing checkpoint found - starting fresh.")
            return

        logger.info(f"Loading checkpoint from {self._filepath} ...")
        async with aiofiles.open(self._filepath, mode="r", encoding="utf-8") as fh:
            async for raw_line in fh:
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    row = json.loads(raw_line)
                    bid_id = row.get("bid_id", "")
                    if bid_id:
                        self.processed_ids.add(str(bid_id))
                        self._rows.append(row)
                except json.JSONDecodeError as exc:
                    logger.warning(f"Skipping corrupt checkpoint line: {exc}")

        logger.info(
            f"Checkpoint loaded - {len(self.processed_ids)} bids already processed."
        )

    async def save(self, row: Dict[str, Any]) -> None:
        """
        Append a single row dict to the JSONL checkpoint file atomically.
        Also tracks the bid_id in processed_ids.
        """
        async with self._lock:
            bid_id = str(row.get("bid_id", ""))
            if bid_id:
                self.processed_ids.add(bid_id)
            self._rows.append(row)

            async with aiofiles.open(
                self._filepath, mode="a", encoding="utf-8"
            ) as fh:
                await fh.write(json.dumps(row, ensure_ascii=False) + "\n")

        logger.debug(f"Checkpoint saved: bid_id={bid_id}")

    def is_processed(self, bid_id: str) -> bool:
        """Return True if this bid_id was already saved to the checkpoint."""
        return str(bid_id) in self.processed_ids

    def all_rows(self) -> list[Dict[str, Any]]:
        """Return the full list of collected rows (for final export)."""
        return list(self._rows)

    async def clear(self) -> None:
        """Delete the checkpoint file and reset in-memory state."""
        async with self._lock:
            self.processed_ids.clear()
            self._rows.clear()
            if self._filepath.exists():
                self._filepath.unlink()
        logger.info("Checkpoint cleared.")
