#!/usr/bin/env python3
"""Quick DB inspector — shows companies + founders currently in Supabase."""

from dotenv import load_dotenv
load_dotenv()

from pipeline.store import get_supabase_client

client = get_supabase_client()

# ── Companies ──────────────────────────────────────────────────────────────────
companies = client.table("companies").select(
    "id, name, batch, enrichment_status, ai_summary, founder_source, scrape_attempted, scrape_succeeded"
).order("batch_year", desc=True).execute().data

print(f"\n{'='*80}")
print(f"COMPANIES ({len(companies)} rows)")
print(f"{'='*80}")
for c in companies:
    summary_snippet = (c["ai_summary"] or "")[:120].replace("\n", " ")
    summary_display = (summary_snippet + "…") if len(c["ai_summary"] or "") > 120 else summary_snippet
    print(f"\n  [{c['id']}] {c['name']} ({c['batch']})")
    print(f"    status={c['enrichment_status']}  founder_source={c['founder_source']}")
    print(f"    scrape_attempted={c['scrape_attempted']}  scrape_succeeded={c['scrape_succeeded']}")
    print(f"    ai_summary: {summary_display or '(none)'}")

# ── Founders ───────────────────────────────────────────────────────────────────
founders = client.table("founders").select(
    "company_id, name, title, linkedin_url, twitter_url, source"
).execute().data

print(f"\n\n{'='*80}")
print(f"FOUNDERS ({len(founders)} rows)")
print(f"{'='*80}")

by_company: dict[str, list] = {}
for f in founders:
    by_company.setdefault(f["company_id"], []).append(f)

# Map company_id → name
id_to_name = {c["id"]: c["name"] for c in companies}

for company_id, flist in by_company.items():
    print(f"\n  {id_to_name.get(company_id, company_id)}  [{company_id}]")
    for f in flist:
        print(f"    • {f['name']} ({f['title'] or 'no title'})")
        print(f"      linkedin: {f['linkedin_url'] or '—'}")
        print(f"      twitter:  {f['twitter_url'] or '—'}")
        print(f"      source:   {f['source']}")

print()
