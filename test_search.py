#!/usr/bin/env python3
# test_search.py — Test semantic search against Supabase using the search_companies RPC
#
# Usage:
#   python test_search.py "legal document review"
#   python test_search.py "climate tech carbon capture" --count 10 --min-similarity 0.2

import argparse
import sys

from dotenv import load_dotenv

load_dotenv()

from openai import OpenAI
from config import EMBEDDING_MODEL, EMBEDDING_DIMENSIONS
from pipeline.store import get_supabase_client


def embed_query(text: str) -> list[float]:
    client = OpenAI()
    response = client.embeddings.create(
        model=EMBEDDING_MODEL,
        input=[text],
        dimensions=EMBEDDING_DIMENSIONS,
    )
    return response.data[0].embedding


def search(query: str, match_count: int = 20, min_similarity: float = 0.3) -> None:
    print(f'\nSearching for: "{query}"')
    print(f"Parameters: match_count={match_count}, min_similarity={min_similarity}\n")

    vector = embed_query(query)
    client = get_supabase_client()

    resp = client.rpc("search_companies", {
        "query_embedding": vector,
        "match_count": match_count,
        "min_similarity": min_similarity,
    }).execute()

    results = resp.data or []
    if not results:
        print("No results found.")
        return

    print(f"{'#':<4} {'Similarity':<12} {'Batch':<14} {'Name':<30} One-liner")
    print("-" * 100)
    for i, row in enumerate(results, 1):
        similarity = row.get("similarity", 0)
        batch = row.get("batch", "")
        name = (row.get("name") or "")[:28]
        one_liner = (row.get("one_liner") or "")[:60]
        print(f"{i:<4} {similarity:<12.4f} {batch:<14} {name:<30} {one_liner}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Test semantic search via search_companies RPC")
    parser.add_argument("query", type=str, help="Search query text")
    parser.add_argument("--count", type=int, default=20, help="Max results (default: 20)")
    parser.add_argument("--min-similarity", type=float, default=0.3, help="Min cosine similarity (default: 0.3)")
    args = parser.parse_args()

    search(args.query, match_count=args.count, min_similarity=args.min_similarity)


if __name__ == "__main__":
    main()
