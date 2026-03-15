#!/usr/bin/env python3
"""
Diagnostic: find where YC embeds founder data in their Next.js App Router page.
Checks RSC payload chunks, script tags, and rendered HTML.

Usage:
    python debug_network.py
    python debug_network.py adapted
"""

import asyncio
import json
import re
import sys
from typing import Any


async def sniff(slug: str) -> None:
    from playwright.async_api import async_playwright

    url = f"https://www.ycombinator.com/companies/{slug}"
    print(f"\nLoading: {url}\n{'='*60}")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()

        await page.goto(url, wait_until="networkidle", timeout=30_000)
        await asyncio.sleep(3)

        html = await page.content()

        # ── 1. Look for LinkedIn anywhere in the HTML ──────────────────────────
        linkedin_count = html.lower().count("linkedin")
        print(f"\n[1] 'linkedin' appears {linkedin_count} times in rendered HTML")

        # ── 2. Extract all <script> tag contents that mention linkedin ─────────
        script_tags = re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL)
        linkedin_scripts = [s for s in script_tags if "linkedin" in s.lower()]
        print(f"[2] Script tags containing 'linkedin': {len(linkedin_scripts)}")
        for i, s in enumerate(linkedin_scripts[:3], 1):
            print(f"\n  Script {i} (first 1000 chars):\n  {s[:1000]}")

        # ── 3. RSC payload chunks (self.__next_f.push) ────────────────────────
        rsc_chunks = re.findall(r'self\.__next_f\.push\(\[(.*?)\]\)', html, re.DOTALL)
        linkedin_chunks = [c for c in rsc_chunks if "linkedin" in c.lower()]
        print(f"\n[3] RSC chunks containing 'linkedin': {len(linkedin_chunks)} of {len(rsc_chunks)} total")
        for i, chunk in enumerate(linkedin_chunks[:2], 1):
            print(f"\n  RSC chunk {i} (first 1500 chars):\n  {chunk[:1500]}")

        # ── 4. Try to extract founder data via page.evaluate ──────────────────
        print("\n[4] Attempting JS extraction of founder-like elements...")
        founders_js = await page.evaluate("""
            () => {
                const results = [];
                // Find all links to linkedin
                const links = document.querySelectorAll('a[href*="linkedin"], a[href*="redirect"]');
                links.forEach(link => {
                    const href = link.href || '';
                    if (!href.includes('linkedin') && !href.includes('redirect')) return;
                    // Walk up to find a container with text
                    let node = link.parentElement;
                    for (let i = 0; i < 8; i++) {
                        if (!node) break;
                        const text = node.innerText || '';
                        const lines = text.split('\\n').map(l => l.trim()).filter(l => l.length > 0 && l.length < 80);
                        if (lines.length >= 1) {
                            results.push({ linkedin: href, texts: lines.slice(0, 4) });
                            break;
                        }
                        node = node.parentElement;
                    }
                });
                return results;
            }
        """)
        print(f"  Found {len(founders_js)} LinkedIn-linked elements:")
        for f in founders_js:
            print(f"    linkedin: {f['linkedin'][:80]}")
            print(f"    texts:    {f['texts']}")

        # ── 5. Look for JSON blobs with linkedin in script tags ───────────────
        print("\n[5] Looking for JSON-parseable blobs with linkedin...")
        json_pattern = re.compile(r'(\{[^{}]{0,2000}"linkedin[^{}]{0,2000}\})', re.DOTALL)
        matches = json_pattern.findall(html)
        print(f"  Found {len(matches)} JSON-like blobs with 'linkedin'")
        for i, m in enumerate(matches[:3], 1):
            print(f"\n  Blob {i}:\n  {m[:500]}")

        await browser.close()


if __name__ == "__main__":
    slug = sys.argv[1] if len(sys.argv) > 1 else "adapted"
    asyncio.run(sniff(slug))
