# clean_founders.py — Remove invalid founder entries from Supabase
#
# Usage:
#   python clean_founders.py            # dry run — prints what would be deleted
#   python clean_founders.py --execute  # writes log file + deletes from DB
#
# Workflow:
#   1. Run dry run, review the list
#   2. Paste any false-positive IDs into EXCLUDE_IDS below
#   3. Re-run dry run to confirm they're gone from the list
#   4. Run --execute when satisfied

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# Allow imports from the yc-pipeline package root
sys.path.insert(0, str(Path(__file__).parent))

from pipeline.store import get_supabase_client
from utils.logger import get_logger

logger = get_logger("clean_founders")

# ---------------------------------------------------------------------------
# Paste false-positive founder IDs here to exclude them from deletion.
# Re-run the dry run after editing to confirm they no longer appear.
# ---------------------------------------------------------------------------
EXCLUDE_IDS: set[int] = {
    118,   # Jean Costa de Beauregard         — Condor Energy
    130,   # Berk Güngör (...)                — Corvera
    267,   # Pavan Kalyan (a.k.a PK) Tankala  — Ritivel
    373,   # — Joel N.H. Stern, PhD           — Adentris
    396,   # Han Nim (Joseph) Jang            — Aleph Lab
    427,   # David Alexander de Gruijl        — Anto Biosciences
    1005,  # yash raj                         — LunaBill
    1234,  # Kyle Hyun Woo Jung               — Perspectives Health
    1462,  # Niosha Afsharikia, PhD           — TectoAI
    1671,  # Pablo Jimenez de Parga Ramos     — throxy
    1814,  # thomas hallaran                  — Capitol AI
    1963,  # Julius julius@dodo.health        — Dodo
    2194,  # jesus alberto Castillo ferrer    — Kontigo
    2323,  # Md Abdul Halim Rafi              — Octolane AI
    2470,  # Jason                            — ROE
    2573,  # Badr El Idrissi Mokdad           — Sandra AI
    2576,  # Badr                             — Sandra AI
    2577,  # Ismail                           — Sandra AI
    2578,  # Skandere                         — Sandra AI
    2889,  # Marie van der Klink              — et al.
    2931,  # Jose Miguel Hernandez Lobato     — Ångström AI
    444,
}

# ---------------------------------------------------------------------------
# Emoji / character helpers
# ---------------------------------------------------------------------------

def _is_emoji_char(char: str) -> bool:
    """Return True if `char` is considered an emoji character."""
    cat = unicodedata.category(char)
    return cat in ("So", "Sk") or ord(char) >= 0x1F000


def _contains_emoji(text: str) -> bool:
    return any(_is_emoji_char(c) for c in text)


# ---------------------------------------------------------------------------
# Word-splitting (rules 0 & 1)
# ---------------------------------------------------------------------------

def _count_words(text: str) -> int:
    """
    Split on whitespace; hyphenated tokens count as 1 word.
    Standalone emoji tokens also count as 1 word each.
    """
    return len(text.split())


# ---------------------------------------------------------------------------
# Validation rules — return rule name string if invalid, else None
# ---------------------------------------------------------------------------

_COFOUNDER_RE = re.compile(r"co-?founder", re.IGNORECASE)
_PROBLEM_RE   = re.compile(r"\bProblem\b")


def _check(name: str) -> str | None:
    """Return the first matching rule label, or None if the name looks valid."""
    words = name.split()
    n = len(words)

    # Rule 0: fewer than 2 words
    if n < 2:
        return "rule_0_too_few_words"

    # Rule 1: 4 or more words
    if n >= 4:
        return "rule_1_too_many_words"

    # Rule 2: last word doesn't start with uppercase
    if words[-1] and not words[-1][0].isupper():
        return "rule_2_last_word_not_capitalized"

    # Rule 3: contains co-founder / cofounder
    if _COFOUNDER_RE.search(name):
        return "rule_3_contains_cofounder"

    # Rule 4: contains !, comma, backslash, or any emoji character
    if any(c in name for c in ("!", ",", "\\")):
        return "rule_4_invalid_chars"
    if _contains_emoji(name):
        return "rule_4_invalid_chars"

    # Rule 5: contains the word "Problem" (whole-word, case-sensitive)
    if _PROBLEM_RE.search(name):
        return "rule_5_contains_problem"

    return None


# ---------------------------------------------------------------------------
# Fetch all founders (paginated)
# ---------------------------------------------------------------------------

def _fetch_all_founders(client) -> list[dict]:
    rows: list[dict] = []
    page_size = 1000
    offset = 0
    while True:
        resp = (
            client.table("founders")
            .select("id, company_id, name, title, linkedin_url, twitter_url, source")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        batch = resp.data or []
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return rows


# ---------------------------------------------------------------------------
# Join company names for nicer log output
# ---------------------------------------------------------------------------

def _fetch_company_names(client, company_ids: set[str]) -> dict[str, str]:
    if not company_ids:
        return {}
    names: dict[str, str] = {}
    ids = list(company_ids)
    page_size = 1000
    for i in range(0, len(ids), page_size):
        chunk = ids[i : i + page_size]
        resp = (
            client.table("companies")
            .select("id, name")
            .in_("id", chunk)
            .execute()
        )
        for row in (resp.data or []):
            names[row["id"]] = row["name"]
    return names


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clean invalid founder names from Supabase."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete rows. Default is dry run.",
    )
    args = parser.parse_args()

    load_dotenv()
    client = get_supabase_client()

    logger.info("Fetching all founders…")
    founders = _fetch_all_founders(client)
    logger.info(f"Fetched {len(founders)} founder rows")

    # Identify invalid entries
    bad: list[dict] = []
    for f in founders:
        if f["id"] in EXCLUDE_IDS:
            continue
        name = (f.get("name") or "").strip()
        rule = _check(name)
        if rule:
            bad.append({**f, "rule": rule})

    if not bad:
        logger.info("No invalid founder entries found. Nothing to do.")
        return

    # Enrich with company names
    company_ids = {str(b["company_id"]) for b in bad}
    company_names = _fetch_company_names(client, company_ids)
    for entry in bad:
        entry["company_name"] = company_names.get(str(entry["company_id"]), "")

    # Print summary
    print(f"\n{'=' * 70}")
    print(f"  {'DRY RUN' if not args.execute else 'EXECUTING'}  —  {len(bad)} invalid founder(s) found")
    print(f"{'=' * 70}")
    for entry in bad:
        print(
            f"  [{entry['rule']}]  id={entry['id']}  "
            f"company={entry['company_name']!r}  name={entry['name']!r}"
        )
    print(f"{'=' * 70}\n")

    if not args.execute:
        suffix = f" ({len(EXCLUDE_IDS)} excluded)" if EXCLUDE_IDS else ""
        print(f"Dry run complete{suffix}. Run with --execute to delete these entries.")
        return

    # Write log file BEFORE deleting
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_path = Path(f"deleted_founders_{timestamp}.json")

    log_entries = [
        {
            "id":           e["id"],
            "company_id":   e["company_id"],
            "company_name": e["company_name"],
            "name":         e["name"],
            "title":        e.get("title"),
            "linkedin_url": e.get("linkedin_url"),
            "twitter_url":  e.get("twitter_url"),
            "source":       e.get("source"),
            "rule":         e["rule"],
        }
        for e in bad
    ]
    log_path.write_text(json.dumps(log_entries, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info(f"Deletion log written to {log_path}")

    # Delete in batches of 100
    ids_to_delete = [e["id"] for e in bad]
    deleted = 0
    batch_size = 100
    for i in range(0, len(ids_to_delete), batch_size):
        chunk = ids_to_delete[i : i + batch_size]
        try:
            client.table("founders").delete().in_("id", chunk).execute()
            deleted += len(chunk)
        except Exception as exc:
            logger.error(f"Delete failed for batch {i}–{i + len(chunk)}: {exc}")

    logger.info(f"Deleted {deleted}/{len(ids_to_delete)} invalid founder rows.")
    print(f"Done. Deleted {deleted} rows. Log saved to {log_path}")


if __name__ == "__main__":
    main()
