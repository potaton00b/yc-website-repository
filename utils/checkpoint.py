# utils/checkpoint.py — Local .pipeline_checkpoint.json for crash resume

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from config import CHECKPOINT_FILE
from utils.logger import get_logger

logger = get_logger("checkpoint")

# Checkpoint structure:
# {
#   "<company_id>": {
#     "ai_summary": true,
#     "founder_search": true,
#     "scraped": true,
#     "complete": true
#   },
#   ...
# }


class Checkpoint:
    def __init__(self, path: str = CHECKPOINT_FILE):
        self.path = Path(path)
        self._data: dict[str, dict[str, bool]] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
                logger.info(f"Loaded checkpoint: {len(self._data)} companies tracked")
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(f"Could not read checkpoint file, starting fresh: {e}")
                self._data = {}
        else:
            self._data = {}

    def _save(self) -> None:
        """Atomic write: temp file → rename to avoid corruption on crash."""
        dir_ = self.path.parent
        try:
            fd, tmp_path = tempfile.mkstemp(dir=dir_, prefix=".checkpoint_tmp_")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            os.replace(tmp_path, self.path)
        except OSError as e:
            logger.error(f"Failed to save checkpoint: {e}")

    def hydrate_from_db(self, db_statuses: dict[str, str]) -> None:
        """
        Seed checkpoint from Supabase enrichment_status values.
        Called once on startup with --resume.

        db_statuses: {company_id: enrichment_status_string}
        """
        for company_id, status in db_statuses.items():
            entry = self._data.setdefault(str(company_id), {})
            if status in ("ai_done", "founders_done", "complete"):
                entry["ai_summary"] = True
            if status in ("founders_done", "complete"):
                entry["founder_search"] = True
            if status == "complete":
                entry["complete"] = True
        logger.info(f"Hydrated checkpoint with {len(db_statuses)} DB statuses")
        self._save()

    def mark(self, company_id: str, stage: str) -> None:
        """Mark a stage as complete for a company."""
        entry = self._data.setdefault(str(company_id), {})
        entry[stage] = True
        self._save()

    def is_done(self, company_id: str, stage: str) -> bool:
        return self._data.get(str(company_id), {}).get(stage, False)

    def is_complete(self, company_id: str) -> bool:
        return self.is_done(company_id, "complete")

    def get_completed_ids(self) -> set[str]:
        return {cid for cid, stages in self._data.items() if stages.get("complete")}

    def reset(self, company_id: Optional[str] = None) -> None:
        """Reset checkpoint for one company, or all if company_id is None."""
        if company_id is None:
            self._data = {}
        else:
            self._data.pop(str(company_id), None)
        self._save()
