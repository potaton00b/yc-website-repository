# config.py — All pipeline constants

# =============================================================================
# DEV MODE — set to False before running the full production pipeline
# When True: DB is wiped clean at the start of every run (safe for testing)
# When False: existing data is preserved and the pipeline resumes/appends
DEV_MODE = False
# =============================================================================

# === Data Source ===
YC_OSS_URL = "https://yc-oss.github.io/api/companies/all.json"
YC_COMPANY_URL = "https://www.ycombinator.com/companies/{slug}"

# === Filtering ===
MIN_BATCH_YEAR = 2024

# === OpenAI ===
OPENAI_AI_SUMMARY_MODEL = "gpt-5-nano-2025-08-07"

# === Embeddings ===
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
EMBEDDING_BATCH_SIZE = 100
OPENAI_WEB_SEARCH_MODEL = "gpt-5-nano-2025-08-07"
AI_SUMMARY_MAX_WORDS = 150
AI_SUMMARY_BATCH_SIZE = 20

# === Rate Limiting (seconds) ===
OPENAI_RATE_LIMIT_SLEEP = 60       # sleep on RateLimitError
FOUNDER_SEARCH_CONCURRENCY = 5    # parallel web search requests
OPENAI_MAX_RETRIES = 5
FETCH_RETRY_COUNT = 3
FETCH_RETRY_BACKOFF = 5            # seconds between fetch retries

SCRAPER_DELAY_MIN = 3              # min seconds between Playwright calls
SCRAPER_DELAY_MAX = 5              # max seconds between Playwright calls
SCRAPER_PAGE_TIMEOUT = 30_000      # ms
SCRAPER_SELECTOR_TIMEOUT = 10_000  # ms

# === Checkpoint ===
CHECKPOINT_FILE = ".pipeline_checkpoint.json"

# === Supabase ===
FAILED_UPSERTS_FILE = "failed_upserts.jsonl"

# === Enrichment status values ===
STATUS_PENDING = "pending"
STATUS_AI_DONE = "ai_done"
STATUS_FOUNDERS_DONE = "founders_done"
STATUS_COMPLETE = "complete"
STATUS_FAILED = "failed"

# === Founder source values ===
SOURCE_OPENAI_SEARCH = "openai_search"
SOURCE_PLAYWRIGHT_SCRAPE = "playwright_scrape"
SOURCE_NONE = "none"
