#!/usr/bin/env python3
# run_pipeline.py — Single entry point for the YC Explorer data pipeline

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

from config import (
    DEV_MODE,
    MIN_BATCH_YEAR,
    SOURCE_NONE,
    SOURCE_PLAYWRIGHT_SCRAPE,
    SOURCE_OPENAI_SEARCH,
    STATUS_COMPLETE,
    STATUS_FAILED,
    STATUS_PENDING,
)
from pipeline.fetch import fetch_all_companies
from pipeline.filter import filter_companies
from pipeline.store import (
    get_supabase_client,
    get_processed_ids,
    upsert_company,
    upsert_founders,
    update_ai_summary,
    update_embedding,
    mark_company_complete,
    mark_company_failed,
    log_pipeline_run,
)
from utils.checkpoint import Checkpoint
from utils.logger import get_logger

logger = get_logger("pipeline")


# ── Cost estimate ──────────────────────────────────────────────────────────────

COST_PER_AI_SUMMARY = 0.0001        # ~$0.20 / 2000 companies
COST_PER_EMBEDDING = 0.00001        # ~$0.02 / 2000 companies (text-embedding-3-small)


def print_cost_estimate(n: int) -> None:
    ai_cost = n * COST_PER_AI_SUMMARY
    emb_cost = n * COST_PER_EMBEDDING
    total = ai_cost + emb_cost
    print(f"\nEstimated cost for {n} companies:")
    print(f"  AI summaries (GPT-5-nano):              ${ai_cost:.2f}")
    print(f"  Embeddings (text-embedding-3-small):    ${emb_cost:.2f}")
    print(f"  Founder data (Playwright/YC):            $0.00  ← scraped directly from YC pages")
    print(f"  Total:                                   ${total:.2f}\n")


def confirm_run(n: int) -> bool:
    print_cost_estimate(n)
    answer = input("Proceed? [y/N] ").strip().lower()
    return answer in ("y", "yes")


# ── Argument parsing ───────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="YC Explorer data pipeline — fetch, enrich, and store YC company data.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_pipeline.py                          # full run, 2018+
  python run_pipeline.py --batch "Winter 2024"    # test run, one batch
  python run_pipeline.py --limit 50               # cap at 50 companies
  python run_pipeline.py --skip-ai --skip-scraper # dry run (fetch/filter/store only)
  python run_pipeline.py --resume                 # explicit resume (also the default)
        """,
    )
    parser.add_argument(
        "--batch",
        type=str,
        default=None,
        help='Filter to a specific batch, e.g. "Winter 2024"',
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Cap the number of companies processed",
    )
    parser.add_argument(
        "--skip-ai",
        action="store_true",
        help="Skip AI summary generation",
    )
    parser.add_argument(
        "--skip-founders",
        action="store_true",
        help="Skip founder search (OpenAI web search)",
    )
    parser.add_argument(
        "--skip-scraper",
        action="store_true",
        help="Skip Playwright fallback scraper",
    )
    parser.add_argument(
        "--skip-embeddings",
        action="store_true",
        help="Skip embedding generation (text-embedding-3-small)",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        default=True,
        help="Resume from last checkpoint (default: True)",
    )
    parser.add_argument(
        "--no-resume",
        dest="resume",
        action="store_false",
        help="Start fresh, ignoring previous checkpoint",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip cost confirmation prompt",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        default=None,
        help="Force-reset DB before running (overrides DEV_MODE in config.py)",
    )
    parser.add_argument(
        "--no-reset",
        dest="reset",
        action="store_false",
        help="Force-preserve DB before running (overrides DEV_MODE in config.py)",
    )
    return parser.parse_args()


# ── Main pipeline ──────────────────────────────────────────────────────────────

async def run_pipeline(args: argparse.Namespace) -> None:
    started_at = datetime.now(tz=timezone.utc)
    logger.info("=== YC Explorer Pipeline starting ===")
    logger.info(f"Args: {vars(args)}")

    # 1. Connect to Supabase
    client = get_supabase_client()

    # 1b. Reset DB — driven by DEV_MODE in config.py; CLI flags can override
    should_reset = DEV_MODE if args.reset is None else args.reset
    if should_reset:
        logger.info("--reset: truncating companies, founders, pipeline_runs tables…")
        try:
            client.rpc("truncate_pipeline_tables", {}).execute()
        except Exception:
            # RPC may not exist yet — fall back to sequential deletes
            client.table("founders").delete().neq("id", 0).execute()
            client.table("companies").delete().neq("id", "").execute()
            client.table("pipeline_runs").delete().neq("id", 0).execute()
        logger.info("DB reset complete.")
        # Clear local checkpoint so it stays in sync with the wiped DB
        Checkpoint().reset()

    # 2. Fetch + filter companies
    logger.info("Fetching yc-oss data…")
    all_companies = fetch_all_companies()

    companies = filter_companies(
        all_companies,
        min_year=MIN_BATCH_YEAR,
        batch_name=args.batch,
    )

    if args.limit:
        companies = companies[: args.limit]
        logger.info(f"Capped to {len(companies)} companies (--limit {args.limit})")

    if not companies:
        logger.warning("No companies to process after filtering. Exiting.")
        return

    # 3. Cost prompt for full runs
    is_full_run = not args.batch and not args.limit
    if is_full_run and not args.skip_ai and not args.yes:
        if not confirm_run(len(companies)):
            logger.info("Aborted by user.")
            return

    # 4. Checkpoint / resume
    checkpoint = Checkpoint()
    if args.resume:
        db_statuses = get_processed_ids(client)
        checkpoint.hydrate_from_db(db_statuses)

    completed_ids = checkpoint.get_completed_ids()
    to_process = [c for c in companies if str(c["id"]) not in completed_ids]
    skipped = len(companies) - len(to_process)
    if skipped:
        logger.info(f"Skipping {skipped} already-complete companies (checkpoint)")

    # 5. Log pipeline run start
    run_id = log_pipeline_run(
        client,
        run_id=None,
        started_at=started_at.isoformat(),
        status="running",
        total_companies=len(to_process),
        cli_args=vars(args),
    )

    # 6. Counters
    counts = {
        "processed": 0,
        "ai_enriched": 0,
        "founders_found": 0,
        "scraped": 0,
        "failed": 0,
        "skipped": skipped,
        "embeddings_stored": 0,
    }

    # ── Process each company ──────────────────────────────────────────────────

    # ── Step 1: Upsert all company rows first (founders FK depends on this) ──────
    failed_ids: set[str] = set()
    for company in to_process:
        cid = str(company["id"])
        ok = upsert_company(client, company)
        if not ok:
            counts["failed"] += 1
            mark_company_failed(client, cid)
            failed_ids.add(cid)

    # ── Steps 2 & 3: AI summaries + founder scraping run concurrently ────────
    needs_ai = [
        c for c in to_process
        if not args.skip_ai
        and str(c["id"]) not in failed_ids
        and not checkpoint.is_done(str(c["id"]), "ai_summary")
    ]
    needs_founders = [
        c for c in to_process
        if not args.skip_founders
        and str(c["id"]) not in failed_ids
        and not checkpoint.is_done(str(c["id"]), "founder_search")
    ]

    from pipeline.enrich_ai import enrich_ai_batch
    from pipeline.scraper import scrape_founders_for_companies
    from pipeline.enrich_embeddings import enrich_embeddings_batch
    from config import OPENAI_AI_SUMMARY_MODEL

    async def _run_ai() -> dict[str, str]:
        if not needs_ai:
            return {}
        logger.info(f"Generating AI summaries for {len(needs_ai)} companies…")
        return await enrich_ai_batch(needs_ai)

    async def _run_scraper() -> dict[str, list]:
        if not needs_founders or args.skip_scraper:
            return {}
        logger.info(f"Scraping founders from YC pages for {len(needs_founders)} companies…")
        return await scrape_founders_for_companies(needs_founders)

    ai_summaries, playwright_results = await asyncio.gather(_run_ai(), _run_scraper())

    # Persist AI summaries
    for company_id, summary in ai_summaries.items():
        update_ai_summary(client, company_id, summary, OPENAI_AI_SUMMARY_MODEL)
        checkpoint.mark(company_id, "ai_summary")
        counts["ai_enriched"] += 1

    if playwright_results:
        counts["scraped"] += len(needs_founders)

    for company in needs_founders:
        cid = str(company["id"])
        founders = playwright_results.get(cid, [])

        try:
            client.table("companies").update({
                "scrape_attempted": True,
                "scrape_succeeded": bool(founders),
            }).eq("id", cid).execute()
        except Exception as exc:
            logger.warning(f"[{cid}] Could not update scrape metadata: {exc}")

        ok = upsert_founders(client, cid, founders, SOURCE_PLAYWRIGHT_SCRAPE)
        if founders and ok:
            counts["founders_found"] += 1
        checkpoint.mark(cid, "founder_search")

    # ── Step 3: Generate embeddings (after AI summaries so ai_summary is available) ──
    needs_embeddings = [
        c for c in to_process
        if not args.skip_embeddings
        and str(c["id"]) not in failed_ids
        and not checkpoint.is_done(str(c["id"]), "embedding")
    ]

    if needs_embeddings:
        logger.info(f"Generating embeddings for {len(needs_embeddings)} companies…")
        # Augment company dicts with fresh ai_summary values
        ai_summary_map = {cid: summary for cid, summary in ai_summaries.items()}
        for company in needs_embeddings:
            cid = str(company["id"])
            if cid in ai_summary_map:
                company["ai_summary"] = ai_summary_map[cid]

        embeddings = await enrich_embeddings_batch(needs_embeddings)
        for company_id, vector in embeddings.items():
            if update_embedding(client, company_id, vector):
                checkpoint.mark(company_id, "embedding")
                counts["embeddings_stored"] += 1
        logger.info(f"Stored {counts['embeddings_stored']} embeddings")

    # ── Step 4: Mark complete ─────────────────────────────────────────────────
    for company in to_process:
        cid = str(company["id"])
        if cid in failed_ids:
            continue
        mark_company_complete(client, cid)
        checkpoint.mark(cid, "complete")
        counts["processed"] += 1

    # 7. Log pipeline run end
    finished_at = datetime.now(tz=timezone.utc)
    db_counts = {k: v for k, v in counts.items() if k != "embeddings_stored"}
    log_pipeline_run(
        client,
        run_id=run_id,
        finished_at=finished_at.isoformat(),
        status="complete",
        **db_counts,
    )

    logger.info("=== Pipeline complete ===")
    logger.info(
        f"Processed: {counts['processed']} | "
        f"AI enriched: {counts['ai_enriched']} | "
        f"Embeddings: {counts['embeddings_stored']} | "
        f"Founders found: {counts['founders_found']} | "
        f"Scraped: {counts['scraped']} | "
        f"Failed: {counts['failed']} | "
        f"Skipped: {counts['skipped']}"
    )


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    args = parse_args()
    try:
        asyncio.run(run_pipeline(args))
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
        sys.exit(1)
    except Exception as exc:
        logger.exception(f"Fatal error: {exc}")
        sys.exit(1)
