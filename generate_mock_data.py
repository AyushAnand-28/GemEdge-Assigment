# generate_mock_data.py
# ---------------------------------------------------------------------------
# Generates a realistic mock dataset matching the full GeMScraper output schema.
# Run this to produce sample CSV/JSON output without live scraping.
#
# Usage:
#   python generate_mock_data.py               # generates 30 bids × ~3 vendors
#   python generate_mock_data.py --bids 50    # 50 bids
#   python generate_mock_data.py --seed 42    # reproducible output
# ---------------------------------------------------------------------------

import argparse
import json
import random
import math
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import numpy as np

# ── Output paths (mirrors config.py) ─────────────────────────────────────────
OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)
MOCK_CSV  = OUTPUT_DIR / "mock_gem_bids.csv"
MOCK_JSON = OUTPUT_DIR / "mock_gem_bids.json"

# ── Realistic seed data ───────────────────────────────────────────────────────

CATEGORIES = [
    "Computer Hardware & Peripherals",
    "Office Furniture",
    "Medical Equipment",
    "Laboratory Instruments",
    "Electrical Fittings",
    "Sanitation & Cleaning Supplies",
    "Safety & Security Equipment",
    "Stationery & Office Supplies",
    "Networking Equipment",
    "Heavy Machinery & Tools",
    "Solar Power Equipment",
    "Vehicle & Transport",
    "Textile & Garments",
    "Construction Material",
    "IT Software & Licenses",
]

BUYERS = [
    "Ministry of Health and Family Welfare",
    "Department of Defence Production",
    "Central Warehousing Corporation",
    "Indian Railways – Northern Zone",
    "National Highways Authority of India",
    "Govt Medical College Patna",
    "AIIMS New Delhi",
    "Central Reserve Police Force",
    "Department of Atomic Energy",
    "Ministry of Education – Kendriya Vidyalaya",
    "Directorate General of Supplies & Disposals",
    "National Disaster Management Authority",
    "Department of Posts",
    "Municipal Corporation of Delhi",
    "DRDO – Defence Research & Development",
]

VENDORS = [
    "Infosys Technologies Ltd",
    "Tech Mahindra Ltd",
    "Wipro Infrastructure Engineering",
    "HCL Technologies Ltd",
    "Tata Consultancy Services",
    "L&T Technology Services",
    "Bharat Electronics Limited",
    "ECIL – Electronics Corporation of India",
    "Hindustan Aeronautics Limited",
    "Bajaj Electricals Ltd",
    "Siemens India Ltd",
    "ABB India Ltd",
    "Schneider Electric India",
    "Godrej & Boyce Manufacturing",
    "Forbes & Company Ltd",
    "Orient Electric Ltd",
    "Blue Star Ltd",
    "Honeywell Automation India",
    "Kirloskar Electric Co Ltd",
    "Crompton Greaves Consumer Electricals",
    "Havells India Ltd",
    "Voltas Limited",
    "Whirlpool of India Ltd",
    "Panasonic India Pvt Ltd",
    "Samsung India Electronics Pvt Ltd",
]

DISQ_REASONS = [
    "Technical specification not met",
    "EMD not submitted on time",
    "Blacklisted vendor on GeM portal",
    "Documents found to be forged",
    "Financial criteria not fulfilled",
    "N/A",  # most vendors are qualified
]

REMARKS_POOL = [
    "Price matches market benchmark",
    "Lowest quoted price accepted",
    "Vendor verified and compliant",
    "Quality certificate submitted",
    "Site inspection completed",
    "Performance bank guarantee received",
    "N/A",
]


# ── Generator functions ───────────────────────────────────────────────────────

def random_bid_id(n: int) -> str:
    """Generate a realistic GeM Bid/RA number."""
    return f"GEM/2024/B/{''.join([str(random.randint(0,9)) for _ in range(7)])}/{n:04d}"


def random_date(start_year: int = 2023, end_year: int = 2025) -> str:
    """Random date string in DD-MM-YYYY format."""
    start = date(start_year, 1, 1)
    end   = date(end_year, 12, 31)
    delta = (end - start).days
    return (start + timedelta(days=random.randint(0, delta))).strftime("%d-%m-%Y")


def random_price(low: float, high: float) -> float:
    """Random price rounded to 2 decimal places."""
    return round(random.uniform(low, high), 2)


def generate_mock_dataset(num_bids: int = 30, seed: int = None) -> pd.DataFrame:
    """
    Build a mock DataFrame with `num_bids` unique bids, each having 2–5 vendor rows.

    Schema enforced:
        bid_id, category, buyer, quantity, bid_value, award_date,
        winner_name, winner_price, num_bidders,
        vendor_name, vendor_rank, vendor_price,
        status_flag, is_anomaly, remarks, disqualified, source_url, eval_url
    """
    if seed is not None:
        random.seed(seed)
        np.random.seed(seed)

    all_rows = []

    for i in range(1, num_bids + 1):
        bid_id   = random_bid_id(i)
        category = random.choice(CATEGORIES)
        buyer    = random.choice(BUYERS).upper()
        quantity = random.randint(1, 500)
        award_dt = random_date()

        # How many vendors participated in this bid?
        num_vendors = random.randint(2, 5)

        # Inject a FAILED_DEEP bid (≈10% of the time)
        is_failed = random.random() < 0.10

        # ── Generate vendor prices ────────────────────────────────────────
        base_price  = random_price(50_000, 5_000_000)
        # Vendor prices are base_price ± some jitter; sorted ascending (L1 = lowest)
        raw_prices  = sorted([
            round(base_price * random.uniform(1.0, 1.25), 2)
            for _ in range(num_vendors)
        ])

        # Inject anomaly: ≈15% chance the "winner" is NOT the L1 vendor
        inject_anomaly = random.random() < 0.15

        winner_idx   = 0 if not inject_anomaly else random.randint(1, num_vendors - 1)
        winner_price = raw_prices[winner_idx]
        winner_name  = random.choice(VENDORS).upper()

        # Bid value = sum of all vendor prices (approximate contract value)
        bid_value = round(sum(raw_prices) / num_vendors * quantity, 2)

        # ── Build per-vendor rows ─────────────────────────────────────────
        shuffled_vendors = random.sample(VENDORS, min(num_vendors, len(VENDORS)))

        for rank_idx, vendor_price in enumerate(raw_prices):
            rank_label   = f"L{rank_idx + 1}"
            vendor_nm    = shuffled_vendors[rank_idx].upper()

            # Randomly disqualify the last vendor occasionally
            is_disq = (
                rank_idx == num_vendors - 1 and random.random() < 0.20
            )
            disqualified = random.choice(DISQ_REASONS[:-1]) if is_disq else "N/A"
            if is_disq:
                rank_label = "DISQUALIFIED"

            remarks = random.choice(REMARKS_POOL)

            # is_anomaly logic:
            # True if winner_price > min vendor_price (i.e. not L1 winner)
            # or if status is FAILED_DEEP
            is_anomaly = inject_anomaly or is_failed

            status_flag = "FAILED_DEEP" if is_failed else "OK"

            row = {
                "bid_id":       bid_id,
                "category":     category.upper(),
                "buyer":        buyer,
                "quantity":     quantity,
                "bid_value":    bid_value,
                "award_date":   award_dt,
                "winner_name":  winner_name,
                "winner_price": winner_price,
                "num_bidders":  num_vendors,
                "vendor_name":  vendor_nm,
                "vendor_rank":  rank_label,
                "vendor_price": vendor_price,
                "status_flag":  status_flag,
                "is_anomaly":   is_anomaly,
                "remarks":      remarks,
                "disqualified": disqualified,
                "source_url":   f"https://bidplus.gem.gov.in/bid/{bid_id}/view",
                "eval_url":     f"https://bidplus.gem.gov.in/bid/{bid_id}/evaluation",
            }
            all_rows.append(row)

    df = pd.DataFrame(all_rows)
    return df


def print_summary(df: pd.DataFrame) -> None:
    """Print high-level summary statistics about the mock dataset."""
    print("\n" + "=" * 60)
    print(" MOCK DATASET SUMMARY")
    print("=" * 60)
    print(f"  Total rows          : {len(df)}")
    print(f"  Unique bids         : {df['bid_id'].nunique()}")
    print(f"  Total anomalies     : {df['is_anomaly'].sum()}")
    print(f"  FAILED_DEEP bids    : {(df['status_flag'] == 'FAILED_DEEP').sum()}")
    print(f"  Disqualified vendors: {(df['vendor_rank'] == 'DISQUALIFIED').sum()}")
    print(f"  Avg vendors/bid     : {df.groupby('bid_id')['vendor_name'].count().mean():.2f}")
    print(f"  Price range (Rs.)    : {df['vendor_price'].min():,.2f} - {df['vendor_price'].max():,.2f}")
    print("=" * 60)
    print("\nSample rows (first 5):")
    print(df.head().to_string(index=False))
    print()


# ── CLI entrypoint ────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate mock GeM bid dataset matching full schema output."
    )
    parser.add_argument("--bids",  type=int, default=30,  help="Number of bids to generate")
    parser.add_argument("--seed",  type=int, default=None, help="Random seed for reproducibility")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    print(f"Generating mock dataset: {args.bids} bids (seed={args.seed}) ...")
    df = generate_mock_dataset(num_bids=args.bids, seed=args.seed)

    # ── Export CSV ────────────────────────────────────────────────────────
    df.to_csv(MOCK_CSV, index=False, encoding="utf-8-sig")
    print(f"CSV saved  -> {MOCK_CSV}")

    # ── Export JSON ───────────────────────────────────────────────────────
    df.to_json(MOCK_JSON, orient="records", indent=2, force_ascii=False)
    print(f"JSON saved -> {MOCK_JSON}")

    # ── Print summary ─────────────────────────────────────────────────────
    print_summary(df)
