# pipeline/enrich_embeddings.py — Batch embedding generation via OpenAI text-embedding-3-small

import asyncio
import json
from typing import Any

from openai import AsyncOpenAI, RateLimitError, APIError

from config import (
    EMBEDDING_MODEL,
    EMBEDDING_DIMENSIONS,
    EMBEDDING_BATCH_SIZE,
    OPENAI_RATE_LIMIT_SLEEP,
    OPENAI_MAX_RETRIES,
)
from utils.logger import get_logger

logger = get_logger("enrich_embeddings")

_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI()
    return _client


def _build_embedding_text(company: dict[str, Any]) -> str:
    """Concatenate all available text for a company into a single embedding input."""
    parts = [
        company.get("one_liner") or "",
        company.get("long_description") or "",
        company.get("ai_summary") or "",
    ]

    app_answers = company.get("app_answers")
    if app_answers:
        if isinstance(app_answers, dict):
            parts.extend(str(v) for v in app_answers.values() if v)
        elif isinstance(app_answers, list):
            for item in app_answers:
                if isinstance(item, dict):
                    parts.extend(str(v) for v in item.values() if v)
                elif item:
                    parts.append(str(item))

    return "\n".join(p for p in parts if p).strip()


async def _embed_batch(texts: list[str]) -> list[list[float]]:
    """Call the OpenAI embeddings API for a batch of texts, with retry on rate limit."""
    client = _get_client()
    for attempt in range(1, OPENAI_MAX_RETRIES + 1):
        try:
            response = await client.embeddings.create(
                model=EMBEDDING_MODEL,
                input=texts,
                dimensions=EMBEDDING_DIMENSIONS,
            )
            return [item.embedding for item in response.data]
        except RateLimitError:
            if attempt == OPENAI_MAX_RETRIES:
                raise
            logger.warning(f"Rate limit hit — sleeping {OPENAI_RATE_LIMIT_SLEEP}s (attempt {attempt}/{OPENAI_MAX_RETRIES})")
            await asyncio.sleep(OPENAI_RATE_LIMIT_SLEEP)
        except APIError as exc:
            logger.error(f"APIError during embedding batch: {exc}")
            raise


async def enrich_embeddings_batch(
    companies: list[dict[str, Any]],
) -> dict[str, list[float]]:
    """
    Generate embeddings for a list of companies.
    Returns {company_id: embedding_vector}.
    Companies with no usable text are skipped.
    """
    results: dict[str, list[float]] = {}

    # Split into batches of EMBEDDING_BATCH_SIZE
    for batch_start in range(0, len(companies), EMBEDDING_BATCH_SIZE):
        batch = companies[batch_start : batch_start + EMBEDDING_BATCH_SIZE]

        ids: list[str] = []
        texts: list[str] = []
        for company in batch:
            cid = str(company["id"])
            text = _build_embedding_text(company)
            if not text:
                logger.debug(f"[{cid}] No text to embed — skipping")
                continue
            ids.append(cid)
            texts.append(text)

        if not texts:
            continue

        logger.info(f"Embedding batch [{batch_start}–{batch_start + len(texts) - 1}] ({len(texts)} companies)…")
        try:
            vectors = await _embed_batch(texts)
            for cid, vector in zip(ids, vectors):
                results[cid] = vector
        except Exception as exc:
            logger.error(f"Embedding batch failed: {exc} — skipping {len(ids)} companies")

    return results
