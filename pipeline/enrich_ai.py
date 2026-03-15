# pipeline/enrich_ai.py — GPT-5-nano AI summaries (async, batched)

import asyncio
from datetime import datetime, timezone
from typing import Any

from openai import AsyncOpenAI, RateLimitError, APIError

from config import (
    AI_SUMMARY_BATCH_SIZE,
    AI_SUMMARY_MAX_WORDS,
    OPENAI_AI_SUMMARY_MODEL,
    OPENAI_MAX_RETRIES,
    OPENAI_RATE_LIMIT_SLEEP,
)
from utils.logger import get_logger

logger = get_logger("enrich_ai")


def _build_prompt(company: dict[str, Any]) -> str:
    name = company.get("name", "")
    one_liner = company.get("one_liner") or company.get("tagline") or ""
    description = company.get("long_description") or company.get("description") or ""

    parts = [f"Company: {name}"]
    if one_liner:
        parts.append(f"One-liner: {one_liner}")
    if description:
        parts.append(f"Description: {description}")

    return "\n".join(parts)


async def _summarise_one(
    client: AsyncOpenAI,
    company: dict[str, Any],
) -> tuple[str, str | None]:
    """
    Returns (company_id, summary_text | None).
    None means the call failed after retries.
    """
    company_id = str(company["id"])
    prompt = _build_prompt(company)

    system = (
        "You are writing a plain-English summary of a startup for a general audience. "
        "Write exactly 3 sentences. Each sentence must be short and standalone — no semicolons, no comma-chained clauses. "
        "Sentence 1 (max 20 words): what the company does and who it's for. "
        "Sentence 2 (max 25 words): the specific problem it solves — be concrete. "
        "Sentence 3 (max 25 words): what makes it different from existing tools or approaches. "
        "Write like you're explaining it to a smart friend — plain English, no jargon, no hype. "
        "Do not use: 'revolutionize', 'leverage', 'innovative', 'cutting-edge', 'game-changing', 'seamlessly', or 'empower'. "
        "Return only the 3 sentences, nothing else."
    )

    for attempt in range(1, OPENAI_MAX_RETRIES + 1):
        try:
            resp = await client.chat.completions.create(
                model=OPENAI_AI_SUMMARY_MODEL,
                messages=[
                    {"role": "developer", "content": system},
                    {"role": "user", "content": prompt},
                ],
                max_completion_tokens=40000,
            )
            text = resp.choices[0].message.content or ""
            logger.debug(f"[{company_id}] raw response content: {repr(text[:100])}")
            if not text.strip():
                logger.warning(f"[{company_id}] API returned empty content. finish_reason={resp.choices[0].finish_reason}")
                return company_id, None
            return company_id, text.strip()
        except RateLimitError:
            logger.warning(f"[{company_id}] RateLimitError (attempt {attempt}). Sleeping {OPENAI_RATE_LIMIT_SLEEP}s…")
            await asyncio.sleep(OPENAI_RATE_LIMIT_SLEEP)
        except APIError as exc:
            # 400 errors are permanent (bad params) — don't retry
            if hasattr(exc, "status_code") and exc.status_code == 400:
                logger.error(f"[{company_id}] Bad request (400): {exc}. Not retrying.")
                return company_id, None
            logger.warning(f"[{company_id}] APIError attempt {attempt}: {exc}")
            if attempt == OPENAI_MAX_RETRIES:
                return company_id, None
            await asyncio.sleep(5 * attempt)
        except Exception as exc:
            logger.error(f"[{company_id}] Unexpected error: {exc}")
            return company_id, None

    return company_id, None


async def enrich_ai_batch(
    companies: list[dict[str, Any]],
) -> dict[str, str]:
    """
    Generate AI summaries for a list of companies in batches of AI_SUMMARY_BATCH_SIZE.
    Returns {company_id: summary_text} — only includes successes.
    """
    client = AsyncOpenAI()
    results: dict[str, str] = {}
    total = len(companies)

    for batch_start in range(0, total, AI_SUMMARY_BATCH_SIZE):
        batch = companies[batch_start: batch_start + AI_SUMMARY_BATCH_SIZE]
        logger.info(
            f"AI summary batch {batch_start // AI_SUMMARY_BATCH_SIZE + 1}: "
            f"companies {batch_start + 1}–{min(batch_start + AI_SUMMARY_BATCH_SIZE, total)} of {total}"
        )
        tasks = [_summarise_one(client, c) for c in batch]
        batch_results = await asyncio.gather(*tasks)

        for company_id, summary in batch_results:
            if summary:
                results[company_id] = summary
            else:
                logger.warning(f"[{company_id}] No summary generated — will mark failed")

    logger.info(f"AI summaries: {len(results)}/{total} succeeded")
    return results


def enrich_ai_batch_sync(companies: list[dict[str, Any]]) -> dict[str, str]:
    """Synchronous wrapper around enrich_ai_batch."""
    return asyncio.run(enrich_ai_batch(companies))
