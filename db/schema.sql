-- schema.sql — Run once in Supabase SQL editor
-- YC Explorer: companies + founders + pipeline_runs

-- Enable pgvector extension (once per Supabase project)
CREATE EXTENSION IF NOT EXISTS vector;

-- ============================================================
-- COMPANIES
-- ============================================================
CREATE TABLE IF NOT EXISTS companies (
    -- Core identity (from yc-oss)
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    slug                    TEXT,
    one_liner               TEXT,
    long_description        TEXT,
    website                 TEXT,
    batch                   TEXT,
    batch_year              INTEGER,
    status                  TEXT,
    industry                TEXT,
    subindustry             TEXT,
    industries              TEXT[],
    tags                    TEXT[],
    regions                 TEXT[],
    team_size               INTEGER,
    stage                   TEXT,
    nonprofit               BOOLEAN DEFAULT FALSE,
    top_company             BOOLEAN DEFAULT FALSE,
    is_hiring               BOOLEAN DEFAULT FALSE,
    launched_at             TIMESTAMPTZ,
    yc_url                  TEXT,
    small_logo_thumb_url    TEXT,

    -- Additional yc-oss fields
    former_names            TEXT[],
    all_locations           TEXT,
    tags_highlighted        TEXT[],
    app_video_public        BOOLEAN DEFAULT FALSE,
    demo_day_video_public   BOOLEAN DEFAULT FALSE,
    app_answers             JSONB,
    question_answers        JSONB,

    -- AI enrichment
    ai_summary              TEXT,
    ai_summary_model        TEXT,
    ai_summary_generated_at TIMESTAMPTZ,

    -- Semantic search embedding
    embedding               vector(1536),

    -- Pipeline metadata
    enrichment_status       TEXT NOT NULL DEFAULT 'pending'
                                CHECK (enrichment_status IN ('pending','ai_done','founders_done','complete','failed')),
    founder_source          TEXT CHECK (founder_source IN ('openai_search','playwright_scrape','none')),
    scrape_attempted        BOOLEAN DEFAULT FALSE,
    scrape_succeeded        BOOLEAN DEFAULT FALSE,
    last_processed_at       TIMESTAMPTZ,

    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

-- Index for filtering / sorting
CREATE INDEX IF NOT EXISTS companies_batch_year_idx ON companies (batch_year DESC);
CREATE INDEX IF NOT EXISTS companies_status_idx     ON companies (enrichment_status);
CREATE INDEX IF NOT EXISTS companies_industry_idx   ON companies (industry);

-- Vector similarity index (IVFFlat — fast approximate search)
CREATE INDEX IF NOT EXISTS companies_embedding_idx
    ON companies USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

-- Search RPC for the Next.js frontend
CREATE OR REPLACE FUNCTION search_companies(
    query_embedding vector(1536),
    match_count     int DEFAULT 20,
    min_similarity  float DEFAULT 0.3
)
RETURNS TABLE(id text, name text, one_liner text, batch text, industry text, similarity float)
LANGUAGE sql AS $$
    SELECT id, name, one_liner, batch, industry,
           1 - (embedding <=> query_embedding) AS similarity
    FROM companies
    WHERE embedding IS NOT NULL
      AND 1 - (embedding <=> query_embedding) >= min_similarity
    ORDER BY embedding <=> query_embedding
    LIMIT match_count;
$$;

-- Auto-update updated_at
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS set_companies_updated_at ON companies;
CREATE TRIGGER set_companies_updated_at
    BEFORE UPDATE ON companies
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();


-- ============================================================
-- FOUNDERS
-- ============================================================
CREATE TABLE IF NOT EXISTS founders (
    id          BIGSERIAL PRIMARY KEY,
    company_id  TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    title       TEXT,
    linkedin_url TEXT,
    twitter_url  TEXT,
    source      TEXT CHECK (source IN ('openai_search','playwright_scrape')),
    created_at  TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE (company_id, name)
);

CREATE INDEX IF NOT EXISTS founders_company_id_idx ON founders (company_id);


-- ============================================================
-- PIPELINE_RUNS  (audit log)
-- ============================================================
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id              BIGSERIAL PRIMARY KEY,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ,
    status          TEXT CHECK (status IN ('running','complete','aborted')),

    -- counters
    total_companies INTEGER DEFAULT 0,
    processed       INTEGER DEFAULT 0,
    ai_enriched     INTEGER DEFAULT 0,
    founders_found  INTEGER DEFAULT 0,
    scraped         INTEGER DEFAULT 0,
    failed          INTEGER DEFAULT 0,
    skipped         INTEGER DEFAULT 0,

    -- cli args for traceability
    cli_args        JSONB,
    notes           TEXT
);
