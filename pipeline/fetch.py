# pipeline/fetch.py — GET yc-oss all.json with retry logic

import time
from typing import Any

import requests

from config import FETCH_RETRY_BACKOFF, FETCH_RETRY_COUNT, YC_OSS_URL
from utils.logger import get_logger

logger = get_logger("fetch")


def fetch_all_companies() -> list[dict[str, Any]]:
    """
    Download the full yc-oss all.json and return it as a list of company dicts.
    Retries up to FETCH_RETRY_COUNT times with exponential backoff on failure.
    Raises RuntimeError if all retries are exhausted.
    """
    last_exc: Exception | None = None

    for attempt in range(1, FETCH_RETRY_COUNT + 1):
        try:
            logger.info(f"Fetching yc-oss data (attempt {attempt}/{FETCH_RETRY_COUNT}): {YC_OSS_URL}")
            response = requests.get(YC_OSS_URL, timeout=60)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                raise ValueError(f"Expected list, got {type(data).__name__}")
            logger.info(f"Fetched {len(data)} companies from yc-oss")
            return data
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            wait = FETCH_RETRY_BACKOFF * attempt
            logger.warning(f"Fetch attempt {attempt} failed: {exc}. Retrying in {wait}s…")
            time.sleep(wait)

    raise RuntimeError(f"All {FETCH_RETRY_COUNT} fetch attempts failed. Last error: {last_exc}")
