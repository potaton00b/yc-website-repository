# pipeline/filter.py — Filter companies to batch year >= 2018

import re
from typing import Any, Optional

from config import MIN_BATCH_YEAR
from utils.logger import get_logger

logger = get_logger("filter")

# Matches batch strings like "Winter 2024", "Summer 2018", "W24", "S18"
_BATCH_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_BATCH_SHORT_RE = re.compile(r"\b[WS](\d{2})\b", re.IGNORECASE)


def extract_batch_year(batch: Optional[str]) -> Optional[int]:
    """
    Parse a batch string and return the 4-digit year, or None if unparseable.

    Examples:
        "Winter 2024"   → 2024
        "Summer 2018"   → 2018
        "W24"           → 2024
        "S18"           → 2018
        None / ""       → None
    """
    if not batch:
        return None

    # Try full year first (e.g. "Winter 2024")
    m = _BATCH_YEAR_RE.search(batch)
    if m:
        return int(m.group(1))

    # Try short form (e.g. "W24", "S18")
    m = _BATCH_SHORT_RE.search(batch)
    if m:
        short = int(m.group(1))
        # 00–25 → 2000–2025, 26–99 → 1926–1999 (YC didn't exist pre-2005, so safe)
        year = 2000 + short if short <= 25 else 1900 + short
        return year

    return None


def filter_companies(
    companies: list[dict[str, Any]],
    min_year: int = MIN_BATCH_YEAR,
    batch_name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """
    Filter companies to those with batch_year >= min_year.

    Optionally further filter to a specific batch_name (e.g. "Winter 2024").
    Attaches `batch_year` int to each company dict in-place.

    Returns filtered list sorted by batch_year desc, then name asc.
    """
    result: list[dict[str, Any]] = []
    skipped_no_year = 0

    for company in companies:
        batch = company.get("batch") or company.get("all_batch")
        year = extract_batch_year(batch)

        if year is None:
            skipped_no_year += 1
            continue

        company["batch_year"] = year

        if year < min_year:
            continue

        if batch_name and not _batch_matches(batch, batch_name):
            continue

        result.append(company)

    result.sort(key=lambda c: (-c["batch_year"], c.get("name", "")))

    logger.info(
        f"Filtered {len(result)} companies (>= {min_year}) "
        f"from {len(companies)} total; {skipped_no_year} had no parseable batch year"
    )
    return result


def _batch_matches(batch: Optional[str], target: str) -> bool:
    """Case-insensitive substring match for batch filtering."""
    if not batch:
        return False
    return target.lower() in batch.lower()
