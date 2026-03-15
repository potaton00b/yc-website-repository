# pipeline/scraper.py — Playwright scraper for YC company pages
#
# Strategy: page.evaluate() — run JS in the real browser DOM after the page
# renders. LinkedIn links are in the HTML directly (not fetched via XHR or
# embedded in __NEXT_DATA__), so we walk the DOM from each linkedin.com/in/
# anchor to extract the founder name, title, and Twitter.

import asyncio
import random
from typing import Any

from config import (
    SCRAPER_DELAY_MAX,
    SCRAPER_DELAY_MIN,
    SCRAPER_PAGE_TIMEOUT,
    SCRAPER_SELECTOR_TIMEOUT,
    SOURCE_PLAYWRIGHT_SCRAPE,
    YC_COMPANY_URL,
)
from utils.logger import get_logger
from utils.rate_limiter import rate_limiter

logger = get_logger("scraper")

# JavaScript that runs inside the browser after the page renders.
# For each linkedin.com/in/ link it walks up the DOM to find the founder's
# name and title from nearby text, and looks for a sibling Twitter link.
_EXTRACT_FOUNDERS_JS = """
() => {
    const founders = [];
    const seenUrls = new Set();

    const allLinks = document.querySelectorAll('a[href]');

    allLinks.forEach(link => {
        const href = link.href || '';

        // Only personal LinkedIn profiles (not /company/ or /school/)
        if (!href.includes('linkedin.com/in/')) return;
        const linkedinUrl = href.split('?')[0].replace(/\\/$/, '');
        if (seenUrls.has(linkedinUrl)) return;
        seenUrls.add(linkedinUrl);

        // Walk up the DOM to find a card-like container with a name
        let name = '';
        let title = '';
        let twitterUrl = '';
        let node = link.parentElement;

        for (let depth = 0; depth < 8; depth++) {
            if (!node) break;

            // Collect non-empty text lines from this container
            const lines = (node.innerText || '')
                .split('\\n')
                .map(l => l.trim())
                .filter(l => l.length > 0 && l.length < 80);

            if (lines.length >= 1) {
                name = lines[0];
                title = lines.length > 1 ? lines[1] : '';

                // Look for Twitter/X link in same container
                const twitterLink = node.querySelector(
                    'a[href*="twitter.com"], a[href*="x.com"]'
                );
                if (twitterLink) {
                    twitterUrl = (twitterLink.href || '').split('?')[0].replace(/\\/$/, '');
                }
                break;
            }
            node = node.parentElement;
        }

        // Skip obviously bad names (company descriptions, YC boilerplate)
        if (!name) return;
        if (name.length > 60) return;
        if (name.includes(':')) return;
        const skipWords = ['founded', 'batch', 'twitter', 'facebook', 'instagram', 'linkedin', 'website', 'tl;dr', 'tl:', 'read more', 'learn more', 'view', 'see '];
        if (skipWords.some(w => name.toLowerCase().startsWith(w))) return;
        // Skip all-caps abbreviations (TL;DR, FAQ, etc.)
        if (name === name.toUpperCase() && name.length < 15) return;

        founders.push({ name, title: title || null, linkedin_url: linkedinUrl, twitter_url: twitterUrl || null });
    });

    return founders;
}
"""


async def _scrape_one(page: Any, company: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    company_id = str(company["id"])
    slug = company.get("slug") or ""
    if not slug:
        logger.warning(f"[{company_id}] No slug — skipping")
        return company_id, []

    url = company.get("yc_url") or YC_COMPANY_URL.format(slug=slug)
    logger.info(f"[{company_id}] Scraping {url}")

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=SCRAPER_PAGE_TIMEOUT)
    except Exception as exc:
        logger.warning(f"[{company_id}] page.goto failed: {exc}")
        return company_id, []

    # Wait for at least one personal LinkedIn link to appear
    try:
        await page.wait_for_selector(
            "a[href*='linkedin.com/in/']",
            timeout=SCRAPER_SELECTOR_TIMEOUT,
        )
    except Exception:
        logger.info(f"[{company_id}] No linkedin.com/in/ links found on page")
        return company_id, []

    try:
        founders: list[dict[str, Any]] = await page.evaluate(_EXTRACT_FOUNDERS_JS)
    except Exception as exc:
        logger.warning(f"[{company_id}] JS evaluation failed: {exc}")
        return company_id, []

    logger.info(f"[{company_id}] Found {len(founders)} founder(s): {[f['name'] for f in founders]}")
    return company_id, founders


async def scrape_founders_for_companies(
    companies: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """
    Scrape YC profile pages for multiple companies using a single Playwright browser.
    Returns {company_id: [founder_dicts]}.
    """
    from playwright.async_api import async_playwright

    results: dict[str, list[dict[str, Any]]] = {}

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )

        async def _block(route: Any) -> None:
            if route.request.resource_type in ("image", "font", "media"):
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", _block)
        page = await context.new_page()

        for company in companies:
            await rate_limiter.async_wait(
                "playwright",
                random.uniform(SCRAPER_DELAY_MIN, SCRAPER_DELAY_MAX),
            )
            company_id, founders = await _scrape_one(page, company)
            results[company_id] = founders

        await browser.close()

    return results


def scrape_founders_sync(companies: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return asyncio.run(scrape_founders_for_companies(companies))
