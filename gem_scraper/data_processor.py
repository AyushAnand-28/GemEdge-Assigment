# gem_scraper/data_processor.py
# ---------------------------------------------------------------------------
# DataProcessor — Pandas-based cleaning, normalisation, and anomaly-detection
# pipeline that runs on the raw rows collected by GeMScraper.
# ---------------------------------------------------------------------------

import re
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from gem_scraper.config import FINAL_CSV, FINAL_JSON, StatusFlag
from gem_scraper.logger import logger


class DataProcessor:
    """
    Cleans, normalises, and enriches scraped GeM bid data.

    Pipeline stages (called in order by `run`):
        1. build_dataframe   — raw list → DataFrame
        2. normalise_text    — strip / uppercase vendor & buyer names
        3. fill_missing      — replace NaN / empty with "N/A" or None
        4. parse_numerics    — convert price / quantity columns to float
        5. detect_anomalies  — flag bids where winner_price ≠ min vendor price
        6. deduplicate       — drop exact duplicate bid_id + vendor combos
        7. export            — write CSV + JSON
    """

    # Columns that must always be present (even if empty)
    SCHEMA: List[str] = [
        "bid_id",
        "category",
        "buyer",
        "quantity",
        "bid_value",
        "award_date",
        "winner_name",
        "winner_price",
        "num_bidders",
        "vendor_name",
        "vendor_rank",
        "vendor_price",
        "status_flag",
        "is_anomaly",
        "remarks",
        "disqualified",
        "source_url",
        "eval_url",
    ]

    # Text columns to STRIP + UPPERCASE
    TEXT_UPPER_COLS = ["vendor_name", "buyer", "winner_name", "category"]

    # Numeric columns
    NUMERIC_COLS = ["winner_price", "vendor_price", "bid_value", "quantity", "num_bidders"]

    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self._raw_rows = rows
        self.df: Optional[pd.DataFrame] = None

    # ── Public API ───────────────────────────────────────────────────────────

    def run(self) -> pd.DataFrame:
        """Execute the full cleaning pipeline and return the final DataFrame."""
        logger.info(f"DataProcessor: starting pipeline on {len(self._raw_rows)} rows.")

        self.df = self._build_dataframe()
        self._normalise_text()
        self._fill_missing()
        self._parse_numerics()
        self._detect_anomalies()
        self._deduplicate()
        self._export()

        logger.info(
            f"DataProcessor: pipeline complete — "
            f"{len(self.df)} rows, {self.df['is_anomaly'].sum()} anomalies flagged."
        )
        return self.df

    # ── Stage 1: Build DataFrame ─────────────────────────────────────────────

    def _build_dataframe(self) -> pd.DataFrame:
        """Convert raw list-of-dicts to a DataFrame, enforcing schema columns."""
        df = pd.DataFrame(self._raw_rows)

        # Add any missing schema columns as NaN
        for col in self.SCHEMA:
            if col not in df.columns:
                df[col] = np.nan

        # Reorder to schema order (keep extra columns at the end)
        extra = [c for c in df.columns if c not in self.SCHEMA]
        df = df[self.SCHEMA + extra]

        logger.debug(f"Built DataFrame: shape={df.shape}")
        return df

    # ── Stage 2: Text normalisation ──────────────────────────────────────────

    def _normalise_text(self) -> None:
        """
        Strip leading/trailing whitespace and force UPPERCASE on vendor/buyer
        name columns.  Collapses internal runs of whitespace to a single space.
        """
        for col in self.TEXT_UPPER_COLS:
            if col not in self.df.columns:
                continue
            self.df[col] = (
                self.df[col]
                .astype(str)
                .str.strip()
                .str.upper()
                .str.replace(r"\s+", " ", regex=True)
                .replace("NAN", np.nan)
            )
        logger.debug("Text normalisation applied.")

    # ── Stage 3: Fill missing values ─────────────────────────────────────────

    def _fill_missing(self) -> None:
        """
        • Optional free-text fields (remarks, disqualified) → "N/A"
        • Core identifier fields that are empty → None  (preserved in JSON)
        • Boolean / flag fields → False
        """
        optional_text_cols = ["remarks", "disqualified"]
        for col in optional_text_cols:
            if col in self.df.columns:
                self.df[col] = (
                    self.df[col]
                    .replace(r"^\s*$", np.nan, regex=True)
                    .fillna("N/A")
                )

        # Replace empty strings everywhere with NaN first for uniformity
        self.df.replace("", np.nan, inplace=True)
        self.df.replace("nan", np.nan, inplace=True)
        self.df.replace("NAN", np.nan, inplace=True)
        self.df.replace("None", np.nan, inplace=True)

        logger.debug("Missing value fill applied.")

    # ── Stage 4: Numeric coercion ─────────────────────────────────────────────

    def _parse_numerics(self) -> None:
        """
        Convert price / quantity strings like "₹1,23,456.78" or "1.23 Lakh"
        to plain float values.  Invalid values become NaN.
        """
        for col in self.NUMERIC_COLS:
            if col not in self.df.columns:
                continue
            self.df[col] = self.df[col].apply(self._to_float)

        logger.debug("Numeric parsing applied.")

    @staticmethod
    def _to_float(value: Any) -> Optional[float]:
        """
        Best-effort conversion of a scraped price/quantity string to float.

        Handles:
            "₹ 1,23,456.78"  → 123456.78
            "1.23 Lakh"       → 123000.0
            "45 Crore"        → 450000000.0
            "42"              → 42.0
            "--" / "N/A"      → NaN
        """
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return np.nan
        raw = str(value).strip()
        if not raw or raw in ("-", "--", "N/A", "NA", "nan", "None"):
            return np.nan

        # Remove currency symbol and commas
        cleaned = re.sub(r"[₹,\s]", "", raw).lower()

        # Handle lakh / crore suffixes
        multiplier = 1.0
        for suffix, mult in [("crore", 1e7), ("lakh", 1e5), ("k", 1e3)]:
            if suffix in cleaned:
                cleaned = cleaned.replace(suffix, "").strip()
                multiplier = mult
                break

        try:
            return float(cleaned) * multiplier
        except ValueError:
            return np.nan

    # ── Stage 5: Anomaly detection ───────────────────────────────────────────

    def _detect_anomalies(self) -> None:
        """
        Flag `is_anomaly = True` when the declared winner_price does NOT match
        the minimum vendor_price seen across all participating vendors for that
        bid (i.e., the winner is NOT the L1 bidder).

        Also flags bids with status_flag == FAILED_DEEP as anomalies since we
        could not verify them.

        Logic:
            For each bid_id group, compute min(vendor_price).
            If winner_price > min(vendor_price) + tolerance → is_anomaly = True.
        """
        TOLERANCE = 0.01  # ₹ tolerance for floating-point comparison

        if "is_anomaly" not in self.df.columns:
            self.df["is_anomaly"] = False

        # Calculate minimum vendor price per bid
        min_vendor_price = (
            self.df.groupby("bid_id")["vendor_price"]
            .min()
            .rename("_min_vendor_price")
        )
        self.df = self.df.join(min_vendor_price, on="bid_id")

        # Vectorised anomaly check
        price_mismatch = (
            self.df["winner_price"].notna()
            & self.df["_min_vendor_price"].notna()
            & (self.df["winner_price"] > self.df["_min_vendor_price"] + TOLERANCE)
        )
        failed_deep = self.df["status_flag"] == StatusFlag.FAILED_DEEP

        self.df["is_anomaly"] = (price_mismatch | failed_deep).astype(bool)

        # Clean up helper column
        self.df.drop(columns=["_min_vendor_price"], inplace=True, errors="ignore")

        n_anomalies = int(self.df["is_anomaly"].sum())
        logger.info(f"Anomaly detection complete: {n_anomalies} anomalies found.")

    # ── Stage 6: Deduplication ───────────────────────────────────────────────

    def _deduplicate(self) -> None:
        """
        Drop exact duplicate (bid_id, vendor_name) pairs.
        Keep the first occurrence (row order = scraping order).
        """
        before = len(self.df)
        self.df.drop_duplicates(
            subset=["bid_id", "vendor_name"], keep="first", inplace=True
        )
        after = len(self.df)
        if before != after:
            logger.info(f"Deduplication removed {before - after} rows.")

    # ── Stage 7: Export ──────────────────────────────────────────────────────

    def _export(self) -> None:
        """Write the cleaned DataFrame to both CSV and JSON output files."""
        # ── CSV ───────────────────────────────────────────────────────────
        self.df.to_csv(FINAL_CSV, index=False, encoding="utf-8-sig")
        logger.info(f"CSV exported → {FINAL_CSV}")

        # ── JSON (records orient, nicely indented) ────────────────────────
        self.df.to_json(
            FINAL_JSON,
            orient="records",
            indent=2,
            force_ascii=False,
            default_handler=str,
        )
        logger.info(f"JSON exported → {FINAL_JSON}")

    # ── Summary stats ────────────────────────────────────────────────────────

    def summary(self) -> Dict[str, Any]:
        """
        Return a dict of key insight metrics:
            - total_bids
            - pct_more_than_2_bidders
            - avg_l1_l2_price_gap (mean % gap between rank-1 and rank-2 vendor)
            - repeat_winners       (vendor names appearing > 1 time)
            - anomaly_count
        """
        if self.df is None:
            raise RuntimeError("Call .run() before .summary()")

        df = self.df

        total_bids = df["bid_id"].nunique()

        # % of bids with more than 2 participants
        multi = (
            df.groupby("bid_id")["num_bidders"].first()
            .dropna()
            .apply(lambda x: x > 2)
            .mean()
            * 100
        )

        # L1 vs L2 gap per bid
        l1_prices = df[df["vendor_rank"].astype(str).str.upper() == "L1"]["vendor_price"]
        l2_prices = df[df["vendor_rank"].astype(str).str.upper() == "L2"]["vendor_price"]

        # Align by bid_id for gap calculation
        l1 = df[df["vendor_rank"].astype(str).str.upper() == "L1"].set_index("bid_id")["vendor_price"]
        l2 = df[df["vendor_rank"].astype(str).str.upper() == "L2"].set_index("bid_id")["vendor_price"]
        common = l1.index.intersection(l2.index)
        if len(common) > 0:
            gap_pct = ((l2[common] - l1[common]) / l1[common] * 100).mean()
        else:
            gap_pct = None

        # Repeat winners
        winner_counts = (
            df.drop_duplicates("bid_id")["winner_name"]
            .value_counts()
        )
        repeat_winners = winner_counts[winner_counts > 1].to_dict()

        return {
            "total_bids":               total_bids,
            "pct_more_than_2_bidders":  round(float(multi), 2) if pd.notna(multi) else None,
            "avg_l1_l2_price_gap_pct":  round(float(gap_pct), 2) if gap_pct is not None else None,
            "repeat_winners":           repeat_winners,
            "anomaly_count":            int(df["is_anomaly"].sum()),
        }
