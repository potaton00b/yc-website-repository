-- migration.sql — Additive migration for existing DBs (safe to run on a live DB)
-- Run this in Supabase SQL Editor if you already have the companies table.
-- For a fresh DB, use schema.sql instead.

-- Step 1: Enable pgvector (idempotent)
CREATE EXTENSION IF NOT EXISTS vector;

-- Step 2: Add new yc-oss columns
ALTER TABLE companies ADD COLUMN IF NOT EXISTS former_names          TEXT[];
ALTER TABLE companies ADD COLUMN IF NOT EXISTS all_locations         TEXT;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS tags_highlighted      TEXT[];
ALTER TABLE companies ADD COLUMN IF NOT EXISTS app_video_public      BOOLEAN DEFAULT FALSE;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS demo_day_video_public BOOLEAN DEFAULT FALSE;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS app_answers           JSONB;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS question_answers      JSONB;

-- Step 3: Add embedding column
ALTER TABLE companies ADD COLUMN IF NOT EXISTS embedding vector(1536);

-- Step 4: Vector similarity index (IVFFlat — fast approximate search)
CREATE INDEX IF NOT EXISTS companies_embedding_idx
    ON companies USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

-- Step 5: Search RPC for the Next.js frontend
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
