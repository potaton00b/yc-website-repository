# pipeline/store.py — Supabase upserts + helper queries

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from supabase import Client, create_client

from config import (
    FAILED_UPSERTS_FILE,
    SOURCE_NONE,
    STATUS_COMPLETE,
    STATUS_FOUNDERS_DONE,
    STATUS_PENDING,
)
from utils.logger import get_logger

logger = get_logger("store")


def get_supabase_client() -> Client:
    import os
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_KEY"]
    return create_client(url, key)


def get_processed_ids(client: Client) -> dict[str, str]:
    """
    Return {company_id: enrichment_status} for all companies already in DB.
    Used to seed the checkpoint on --resume.
    """
    result: dict[str, str] = {}
    page_size = 1000
    offset = 0

    while True:
        resp = (
            client.table("companies")
            .select("id, enrichment_status")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        rows = resp.data or []
        for row in rows:
            result[row["id"]] = row.get("enrichment_status", STATUS_PENDING)
        if len(rows) < page_size:
            break
        offset += page_size

    logger.info(f"Found {len(result)} companies already in DB")
    return result


def company_to_row(company: dict[str, Any]) -> dict[str, Any]:
    """Map a raw yc-oss company dict to a companies table row."""

    def _list(val: Any) -> list:
        if isinstance(val, list):
            return val
        if isinstance(val, str) and val:
            return [val]
        return []

    launched_at: Optional[str] = None
    raw_launched = company.get("launched_at")
    if isinstance(raw_launched, (int, float)):
        try:
            launched_at = datetime.fromtimestamp(raw_launched, tz=timezone.utc).isoformat()
        except (OSError, OverflowError):
            pass
    elif isinstance(raw_launched, str) and raw_launched:
        launched_at = raw_launched

    slug = company.get("slug") or company.get("url", "").rstrip("/").split("/")[-1]
    yc_url = company.get("url") or (f"https://www.ycombinator.com/companies/{slug}" if slug else None)

    return {
        "id": str(company["id"]),
        "name": company.get("name", ""),
        "slug": slug,
        "one_liner": company.get("one_liner") or company.get("tagline"),
        "long_description": company.get("long_description") or company.get("description"),
        "website": company.get("website"),
        "batch": company.get("batch") or company.get("all_batch"),
        "batch_year": company.get("batch_year"),
        "status": company.get("status"),
        "industry": company.get("industry"),
        "subindustry": company.get("subindustry"),
        "industries": _list(company.get("industries")),
        "tags": _list(company.get("tags")),
        "regions": _list(company.get("regions")),
        "team_size": company.get("team_size"),
        "stage": company.get("stage"),
        "nonprofit": bool(company.get("nonprofit", False)),
        "top_company": bool(company.get("top_company", False)),
        "is_hiring": bool(company.get("is_hiring", False)),
        "launched_at": launched_at,
        "yc_url": yc_url,
        "small_logo_thumb_url": company.get("small_logo_thumb_url"),
        "former_names":          _list(company.get("former_names")),
        "all_locations":         company.get("all_locations"),
        "tags_highlighted":      _list(company.get("tags_highlighted")),
        "app_video_public":      bool(company.get("app_video_public", False)),
        "demo_day_video_public": bool(company.get("demo_day_video_public", False)),
        "app_answers":           company.get("app_answers"),
        "question_answers":      company.get("question_answers"),
        "enrichment_status": company.get("enrichment_status", STATUS_PENDING),
        "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
    }


def upsert_company(client: Client, company: dict[str, Any]) -> bool:
    """
    Upsert a single company row. Returns True on success, False on failure.
    Failed rows are appended to FAILED_UPSERTS_FILE for manual recovery.
    """
    row = company_to_row(company)
    try:
        client.table("companies").upsert(row, on_conflict="id").execute()
        return True
    except Exception as exc:
        logger.error(f"Upsert failed for company {row.get('id')}: {exc}")
        _append_failed_upsert({"type": "company", "row": row, "error": str(exc)})
        return False


def upsert_founders(
    client: Client,
    company_id: str,
    founders: list[dict[str, Any]],
    source: str,
) -> bool:
    """
    Upsert a list of founder dicts for a company.
    founder dicts: {name, title, linkedin_url, twitter_url}
    Returns True if all upserts succeeded.
    """
    if not founders:
        # Mark company as having no founders found
        try:
            client.table("companies").update({
                "founder_source": SOURCE_NONE,
                "enrichment_status": STATUS_FOUNDERS_DONE,
                "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
            }).eq("id", company_id).execute()
        except Exception as exc:
            logger.error(f"Failed to mark no-founders for {company_id}: {exc}")
        return True

    success = True
    for f in founders:
        row = {
            "company_id": company_id,
            "name": f.get("name", "").strip(),
            "title": f.get("title"),
            "linkedin_url": f.get("linkedin_url"),
            "twitter_url": f.get("twitter_url"),
            "source": source,
        }
        if not row["name"]:
            continue
        try:
            client.table("founders").upsert(row, on_conflict="company_id,name").execute()
        except Exception as exc:
            logger.error(f"Founder upsert failed for {company_id}/{row['name']}: {exc}")
            _append_failed_upsert({"type": "founder", "row": row, "error": str(exc)})
            success = False

    if success:
        try:
            client.table("companies").update({
                "founder_source": source,
                "enrichment_status": STATUS_FOUNDERS_DONE,
                "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
            }).eq("id", company_id).execute()
        except Exception as exc:
            logger.error(f"Failed to update founder_source for {company_id}: {exc}")

    return success


def mark_company_complete(client: Client, company_id: str) -> None:
    try:
        client.table("companies").update({
            "enrichment_status": STATUS_COMPLETE,
            "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
        }).eq("id", company_id).execute()
    except Exception as exc:
        logger.error(f"Failed to mark complete for {company_id}: {exc}")


def mark_company_failed(client: Client, company_id: str) -> None:
    try:
        client.table("companies").update({
            "enrichment_status": "failed",
            "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
        }).eq("id", company_id).execute()
    except Exception as exc:
        logger.error(f"Failed to mark failed for {company_id}: {exc}")


def update_ai_summary(
    client: Client,
    company_id: str,
    summary: str,
    model: str,
) -> bool:
    try:
        client.table("companies").update({
            "ai_summary": summary,
            "ai_summary_model": model,
            "ai_summary_generated_at": datetime.now(tz=timezone.utc).isoformat(),
            "enrichment_status": "ai_done",
            "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
        }).eq("id", company_id).execute()
        return True
    except Exception as exc:
        logger.error(f"Failed to update ai_summary for {company_id}: {exc}")
        return False


def update_embedding(
    client: Client,
    company_id: str,
    vector: list[float],
) -> bool:
    try:
        client.table("companies").update({
            "embedding": vector,
            "last_processed_at": datetime.now(tz=timezone.utc).isoformat(),
        }).eq("id", company_id).execute()
        return True
    except Exception as exc:
        logger.error(f"Failed to update embedding for {company_id}: {exc}")
        return False


def log_pipeline_run(
    client: Client,
    run_id: Optional[int],
    **kwargs: Any,
) -> Optional[int]:
    """
    Insert or update a pipeline_runs row.
    Pass run_id=None to create a new row; pass an existing run_id to update it.
    Returns the run_id.
    """
    try:
        if run_id is None:
            resp = client.table("pipeline_runs").insert(kwargs).execute()
            return resp.data[0]["id"] if resp.data else None
        else:
            client.table("pipeline_runs").update(kwargs).eq("id", run_id).execute()
            return run_id
    except Exception as exc:
        logger.error(f"Failed to log pipeline run: {exc}")
        return run_id


def _append_failed_upsert(record: dict[str, Any]) -> None:
    try:
        with open(FAILED_UPSERTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError as exc:
        logger.error(f"Could not write to {FAILED_UPSERTS_FILE}: {exc}")
