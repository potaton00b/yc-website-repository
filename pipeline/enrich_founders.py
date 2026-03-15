# pipeline/enrich_founders.py — OpenAI Responses API web search for founder info

import asyncio
import json
import re
from typing import Any

from openai import AsyncOpenAI, RateLimitError, APIError

from config import (
    OPENAI_MAX_RETRIES,
    OPENAI_RATE_LIMIT_SLEEP,
    OPENAI_WEB_SEARCH_MODEL,
    SOURCE_OPENAI_SEARCH,
)
from utils.logger import get_logger

logger = get_logger("enrich_founders")

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _parse_founders_json(text: str) -> list[dict[str, Any]]:
    """
    Extract a JSON array of founders from the model's response text.
    Tries fenced code block first, then bare JSON array.
    """
    # Try fenced block
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            data = json.loads(m.group(1).strip())
            if isinstance(data, list):
                return _normalise_founders(data)
        except json.JSONDecodeError:
            pass

    # Try first [...] array in the text
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1:
        try:
            data = json.loads(text[start: end + 1])
            if isinstance(data, list):
                return _normalise_founders(data)
        except json.JSONDecodeError:
            pass

    return []


def _normalise_founders(raw: list[Any]) -> list[dict[str, Any]]:
    """Normalise keys to snake_case and filter out entries without a name."""
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = (
            item.get("name")
            or item.get("full_name")
            or item.get("founder_name")
            or ""
        ).strip()
        if not name:
            continue
        linkedin = (
            item.get("linkedin_url")
            or item.get("linkedin")
            or item.get("linkedIn")
            or item.get("linkedin_profile")
        )
        twitter = item.get("twitter_url") or item.get("twitter")
        title = item.get("title") or item.get("role") or item.get("position")
        out.append({
            "name": name,
            "title": title,
            "linkedin_url": linkedin,
            "twitter_url": twitter,
        })
    return out


def _needs_playwright_fallback(founders: list[dict[str, Any]]) -> bool:
    """Return True if the search result is empty or has no LinkedIn URLs at all."""
    if not founders:
        return True
    return all(not f.get("linkedin_url") for f in founders)


async def _search_founders_one(
    client: AsyncOpenAI,
    company: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], bool]:
    """
    Returns (company_id, founders_list, needs_playwright).
    """
    company_id = str(company["id"])
    name = company.get("name", "")
    website = company.get("website", "")

    prompt = (
        f"Find the founders of the YC startup '{name}' (website: {website}). "
        "Return a JSON array where each element has keys: "
        "\"name\" (full name), \"title\" (role, e.g. CEO/CTO), "
        "\"linkedin_url\" (full URL or null), \"twitter_url\" (full URL or null). "
        "Only include people confirmed as founders. If none found, return []."
    )

    for attempt in range(1, OPENAI_MAX_RETRIES + 1):
        try:
            resp = await client.responses.create(
                model=OPENAI_WEB_SEARCH_MODEL,
                tools=[{"type": "web_search_preview"}],
                input=prompt,
            )
            # Extract text output from the response
            text = ""
            for block in (resp.output or []):
                if hasattr(block, "content"):
                    for part in (block.content or []):
                        if hasattr(part, "text"):
                            text += part.text
                elif hasattr(block, "text"):
                    text += block.text

            founders = _parse_founders_json(text)
            needs_fallback = _needs_playwright_fallback(founders)
            logger.info(
                f"[{company_id}] {name}: found {len(founders)} founder(s) via web search"
                + (" → will fallback to Playwright" if needs_fallback else "")
            )
            return company_id, founders, needs_fallback

        except RateLimitError:
            logger.warning(f"[{company_id}] RateLimitError (attempt {attempt}). Sleeping {OPENAI_RATE_LIMIT_SLEEP}s…")
            await asyncio.sleep(OPENAI_RATE_LIMIT_SLEEP)
        except APIError as exc:
            if hasattr(exc, "status_code") and exc.status_code == 400:
                logger.error(f"[{company_id}] Bad request (400): {exc}. Not retrying.")
                return company_id, [], True
            logger.warning(f"[{company_id}] APIError attempt {attempt}: {exc}")
            if attempt == OPENAI_MAX_RETRIES:
                return company_id, [], True
            await asyncio.sleep(5 * attempt)
        except Exception as exc:
            logger.error(f"[{company_id}] Unexpected error: {exc}")
            return company_id, [], True

    return company_id, [], True


FOUNDER_SEARCH_CONCURRENCY = 5  # concurrent web search requests


async def search_founders_batch(
    companies: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """
    Run founder web searches for all companies in parallel, capped at
    FOUNDER_SEARCH_CONCURRENCY concurrent requests to respect rate limits.

    Returns {company_id: {"founders": [...], "needs_playwright": bool, "source": SOURCE_OPENAI_SEARCH}}
    """
    client = AsyncOpenAI()
    semaphore = asyncio.Semaphore(FOUNDER_SEARCH_CONCURRENCY)

    async def _bounded(company: dict[str, Any]) -> tuple[str, list, bool]:
        async with semaphore:
            return await _search_founders_one(client, company)

    tasks = [_bounded(c) for c in companies]
    batch_results = await asyncio.gather(*tasks)

    return {
        company_id: {
            "founders": founders,
            "needs_playwright": needs_playwright,
            "source": SOURCE_OPENAI_SEARCH,
        }
        for company_id, founders, needs_playwright in batch_results
    }


def search_founders_batch_sync(
    companies: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Synchronous wrapper."""
    return asyncio.run(search_founders_batch(companies))
