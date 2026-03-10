"""
JavaScript rendering method (Playwright).

Strategy:
  1. Launch headless Chromium and intercept all JSON responses.
  2. If an API call that looks like it returns articles is found, record
     the endpoint in knowledge (upgrading future runs to feed_api method).
  3. Try clicking "Load More" / triggering infinite-scroll up to 10 times.
  4. Fall back to extracting from the final rendered DOM via HtmlParseMethod.

Requires:  pip install playwright && playwright install chromium
"""

import re
import logging
from typing import Any, Dict, List, Optional, Set
from datetime import datetime
from urllib.parse import urlparse

from .base import BaseMethod
from ..models import Article, DomainKnowledge
from ..normalizers import is_within_days

logger = logging.getLogger(__name__)

# Selectors / text patterns for "Load More" buttons
_LOAD_MORE_SELECTORS = [
    "button[class*='load-more']",
    "button[class*='loadmore']",
    "a[class*='load-more']",
    "[data-action='load-more']",
    "[data-testid='load-more']",
]
_LOAD_MORE_TEXT_RE = re.compile(
    r"^(load more|view more|show more|more articles|more news)$", re.IGNORECASE
)
# Regex that flags a URL path as a likely article/content API
_API_PATH_RE = re.compile(
    r"/api/|/wp-json/|/ghost/api|/v\d+/|/posts|/articles|/news|/releases",
    re.IGNORECASE,
)


class JsRenderMethod(BaseMethod):
    METHOD_NAME = "js"

    def __init__(self, days: int = 7, timeout: int = 30):
        super().__init__(days)
        self.timeout = timeout

    def can_use_knowledge(self, knowledge: DomainKnowledge) -> bool:
        return knowledge.primary_method == "js"

    # ----------------------------------------------------------------- main

    def scrape(self, url: str, company: str, knowledge: DomainKnowledge) -> List[Article]:
        try:
            from playwright.sync_api import sync_playwright, Response as PwResponse
        except ImportError:
            logger.warning(
                "Playwright not installed. "
                "Run: pip install playwright && playwright install chromium"
            )
            return []

        captured: List[Dict[str, Any]] = []

        def _on_response(response: PwResponse):
            ct = response.headers.get("content-type", "")
            if "json" not in ct or response.status != 200:
                return
            path = urlparse(response.url).path
            if not _API_PATH_RE.search(path):
                return
            try:
                captured.append({"url": response.url, "data": response.json()})
            except Exception:
                pass

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.on("response", _on_response)

                page.goto(url, wait_until="networkidle", timeout=self.timeout * 1000)
                page.wait_for_timeout(2000)

                # --- Strategy 1: captured API calls -------------------------
                from .feed_api import FeedApiMethod
                feed_method = FeedApiMethod(self.days)
                now = datetime.now()

                for call in captured:
                    articles, meta = feed_method._extract_articles_from_json(
                        call["data"], company, url, now
                    )
                    if articles:
                        logger.info(
                            f"JS method found API at {call['url']} "
                            f"({len(articles)} articles)"
                        )
                        # Upgrade knowledge so next run uses feed_api directly
                        knowledge.api_endpoint = call["url"]
                        knowledge.api_items_path = meta.get("items_path")
                        knowledge.api_date_field = meta.get("date_field")
                        knowledge.api_title_field = meta.get("title_field")
                        knowledge.api_link_field = meta.get("link_field")
                        knowledge.api_pagination_type = "page"
                        knowledge.api_pagination_param = "page"
                        knowledge.primary_method = "feed_api"
                        self._discovered_knowledge = knowledge
                        return articles

                # --- Strategy 2: load-more / infinite-scroll ----------------
                self._expand_content(page)

                # --- Strategy 3: extract from rendered DOM ------------------
                html = page.content()
                articles = self._extract_from_html(html, url, company, knowledge, now)
                if articles:
                    self._discovered_knowledge = knowledge
                return articles

            finally:
                browser.close()

    # ---------------------------------------------------------------- helpers

    def _expand_content(self, page) -> None:
        """Click Load More buttons and/or scroll to reveal all content."""
        for _ in range(10):
            clicked = False

            # Try known selectors
            for sel in _LOAD_MORE_SELECTORS:
                try:
                    btn = page.query_selector(sel)
                    if btn and btn.is_visible():
                        btn.click()
                        page.wait_for_timeout(1500)
                        clicked = True
                        break
                except Exception:
                    continue

            # Try text-based button search
            if not clicked:
                try:
                    buttons = page.query_selector_all("button, a")
                    for btn in buttons:
                        txt = (btn.inner_text() or "").strip()
                        if _LOAD_MORE_TEXT_RE.match(txt) and btn.is_visible():
                            btn.click()
                            page.wait_for_timeout(1500)
                            clicked = True
                            break
                except Exception:
                    pass

            # Infinite scroll
            if not clicked:
                prev_h = page.evaluate("document.body.scrollHeight")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1500)
                new_h = page.evaluate("document.body.scrollHeight")
                if new_h == prev_h:
                    break  # page is not growing

    def _extract_from_html(
        self,
        html: str,
        base_url: str,
        company: str,
        knowledge: DomainKnowledge,
        now: datetime,
    ) -> List[Article]:
        from bs4 import BeautifulSoup
        from .html_parse import HtmlParseMethod

        soup = BeautifulSoup(html, "html.parser")
        html_method = HtmlParseMethod(self.days)
        articles = html_method.extract_from_soup(soup, base_url, company, knowledge, now)

        # Persist discovered HTML selectors into our knowledge
        if html_method.get_discovered_knowledge():
            disc = html_method.get_discovered_knowledge()
            knowledge.html_article_selector = disc.html_article_selector
            knowledge.html_title_selector = disc.html_title_selector
            knowledge.html_date_selector = disc.html_date_selector
            knowledge.html_link_selector = disc.html_link_selector

        return articles
