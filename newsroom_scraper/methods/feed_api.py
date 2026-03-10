"""
Feed / API method.

Priority order within this method:
  1. Known feed URL (RSS/Atom)
  2. Known JSON API endpoint (with pagination)
  3. Known embedded-JSON key (NextJS __NEXT_DATA__, Nuxt, JSON-LD, etc.)
  4. Discover feed link from <link rel="alternate"> in page HTML
  5. Probe common feed URL patterns
  6. Probe common JSON API URL patterns (including WordPress, Ghost)
  7. Scan page HTML for embedded JSON blobs
"""

import re
import json
import time
import logging
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from urllib.parse import urlparse, urlencode

import requests
from bs4 import BeautifulSoup

from .base import BaseMethod
from ..models import Article, DomainKnowledge
from ..normalizers import normalize_url, normalize_date, is_within_days

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ constants

_FEED_SUFFIXES = [
    "/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml",
    "/news/feed", "/news/rss", "/press/feed", "/press-releases/feed",
    "/newsroom/feed", "/blog/feed", "/news.rss", "/articles/feed",
    "/en/news/feed", "/media/feed",
]

_API_PATTERNS = [
    # Generic
    "/api/news", "/api/articles", "/api/posts", "/api/press-releases",
    "/api/v1/news", "/api/v2/news", "/api/v1/articles", "/api/v1/posts",
    # WordPress REST API
    "/wp-json/wp/v2/posts",
    # Ghost CMS
    "/ghost/api/v3/content/posts/",
    "/ghost/api/v4/content/posts/",
]

_TITLE_FIELDS = ["title", "headline", "name", "subject", "post_title"]
_DATE_FIELDS = [
    "date", "published", "publishedAt", "published_at", "created_at",
    "createdAt", "pubDate", "datePublished", "timestamp", "modified",
    "modified_at", "date_gmt",
]
_LINK_FIELDS = ["url", "link", "href", "slug", "permalink", "canonicalUrl", "guid"]


# ================================================================== method

class FeedApiMethod(BaseMethod):
    METHOD_NAME = "feed_api"

    def __init__(self, days: int = 7, timeout: int = 15):
        super().__init__(days)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml,"
                "application/json;q=0.9,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.5",
        })

    def can_use_knowledge(self, knowledge: DomainKnowledge) -> bool:
        return bool(
            knowledge.feed_url
            or knowledge.api_endpoint
            or knowledge.embedded_json_key
        )

    # ----------------------------------------------------------------- main

    def scrape(self, url: str, company: str, knowledge: DomainKnowledge) -> List[Article]:
        now = datetime.now()

        # 1 – known feed
        if knowledge.feed_url:
            articles = self._parse_feed(knowledge.feed_url, company, url, now)
            if articles:
                self._discovered_knowledge = knowledge
                return articles

        # 2 – known API
        if knowledge.api_endpoint:
            articles = self._call_api_paginated(knowledge, company, url, now)
            if articles:
                self._discovered_knowledge = knowledge
                return articles

        # 3 – known embedded JSON
        if knowledge.embedded_json_key:
            articles = self._extract_embedded(url, company, now)
            if articles:
                self._discovered_knowledge = knowledge
                return articles

        # ---- discovery phase ----
        base = f"{urlparse(url).scheme}://{urlparse(url).netloc}"

        # 4 – discover feed from page <link> tags
        feed_url = self._discover_feed_link(url)
        if feed_url:
            articles = self._parse_feed(feed_url, company, url, now)
            if articles:
                knowledge.feed_url = feed_url
                self._discovered_knowledge = knowledge
                return articles

        # 5 – probe common feed paths
        for suffix in _FEED_SUFFIXES:
            candidate = base + suffix
            articles = self._parse_feed(candidate, company, url, now, silent=True)
            if articles:
                knowledge.feed_url = candidate
                self._discovered_knowledge = knowledge
                return articles

        # 6 – probe common JSON API paths
        for pattern in _API_PATTERNS:
            candidate = base + pattern
            result = self._probe_json_api(candidate, company, url, now)
            if result:
                articles, items_path, date_f, title_f, link_f = result
                knowledge.api_endpoint = candidate
                knowledge.api_items_path = items_path
                knowledge.api_date_field = date_f
                knowledge.api_title_field = title_f
                knowledge.api_link_field = link_f
                knowledge.api_pagination_type = "page"
                knowledge.api_pagination_param = "page"
                self._discovered_knowledge = knowledge
                return articles

        # 7 – scan page HTML for embedded JSON
        articles, embed_key = self._scan_embedded_json(url, company, now)
        if articles:
            knowledge.embedded_json_key = embed_key
            self._discovered_knowledge = knowledge
            return articles

        return []

    # --------------------------------------------------------------- feeds

    def _discover_feed_link(self, url: str) -> Optional[str]:
        try:
            resp = self.session.get(url, timeout=self.timeout)
            soup = BeautifulSoup(resp.text, "html.parser")
            for link in soup.find_all("link", rel="alternate"):
                ltype = link.get("type", "")
                if any(t in ltype for t in ("rss", "atom", "xml")):
                    href = link.get("href", "")
                    if href:
                        return normalize_url(url, href)
        except Exception as exc:
            logger.debug(f"Feed link discovery failed for {url}: {exc}")
        return None

    def _parse_feed(
        self,
        feed_url: str,
        company: str,
        base_url: str,
        now: datetime,
        silent: bool = False,
    ) -> List[Article]:
        try:
            import feedparser
            d = feedparser.parse(feed_url)
            if not d.entries:
                return []
            articles = []
            for entry in d.entries:
                date_raw = None
                for field in ("published", "updated", "created"):
                    if hasattr(entry, field):
                        date_raw = getattr(entry, field)
                        break
                if not date_raw:
                    continue
                date_str = normalize_date(date_raw, now)
                if not date_str or not is_within_days(date_str, self.days, now):
                    continue
                title = getattr(entry, "title", "").strip()
                link = normalize_url(base_url, getattr(entry, "link", "") or "")
                if title and link:
                    articles.append(Article(date=date_str, company=company, title=title, link=link))
            return articles
        except ImportError:
            return self._parse_feed_bs4(feed_url, company, base_url, now)
        except Exception as exc:
            if not silent:
                logger.debug(f"feedparser failed for {feed_url}: {exc}")
            return []

    def _parse_feed_bs4(
        self, feed_url: str, company: str, base_url: str, now: datetime
    ) -> List[Article]:
        """Fallback RSS/Atom parser using BeautifulSoup when feedparser is absent."""
        try:
            resp = self.session.get(feed_url, timeout=self.timeout)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.content, "xml")
            articles = []

            # RSS <item>
            for item in soup.find_all("item"):
                title = item.find("title")
                link = item.find("link")
                pub = item.find("pubDate") or item.find("dc:date")
                if not (title and link and pub):
                    continue
                date_str = normalize_date(pub.get_text(), now)
                if not date_str or not is_within_days(date_str, self.days, now):
                    continue
                articles.append(Article(
                    date=date_str, company=company,
                    title=title.get_text().strip(),
                    link=normalize_url(base_url, link.get_text().strip()),
                ))

            # Atom <entry>
            if not articles:
                for entry in soup.find_all("entry"):
                    title = entry.find("title")
                    link_el = entry.find("link")
                    pub = entry.find("published") or entry.find("updated")
                    if not (title and pub):
                        continue
                    link = ""
                    if link_el:
                        link = link_el.get("href", "") or link_el.get_text()
                    date_str = normalize_date(pub.get_text(), now)
                    if not date_str or not is_within_days(date_str, self.days, now):
                        continue
                    articles.append(Article(
                        date=date_str, company=company,
                        title=title.get_text().strip(),
                        link=normalize_url(base_url, link),
                    ))

            return articles
        except Exception as exc:
            logger.debug(f"BS4 feed parse failed for {feed_url}: {exc}")
            return []

    # -------------------------------------------------------------- JSON API

    def _probe_json_api(
        self, api_url: str, company: str, base_url: str, now: datetime
    ) -> Optional[Tuple[List[Article], Optional[str], Optional[str], Optional[str], Optional[str]]]:
        """Try fetching an API endpoint and return (articles, items_path, date_f, title_f, link_f) or None."""
        try:
            resp = self.session.get(api_url, timeout=self.timeout)
            if resp.status_code != 200:
                return None
            if "json" not in resp.headers.get("content-type", ""):
                return None
            data = resp.json()
            articles, meta = self._extract_articles_from_json(data, company, base_url, now)
            if articles:
                return (articles, meta.get("items_path"), meta.get("date_field"),
                        meta.get("title_field"), meta.get("link_field"))
        except Exception as exc:
            logger.debug(f"JSON API probe failed for {api_url}: {exc}")
        return None

    def _call_api_paginated(
        self, knowledge: DomainKnowledge, company: str, base_url: str, now: datetime
    ) -> List[Article]:
        """Call a known API, walking pages until we have all 7-day articles."""
        cutoff = now - timedelta(days=self.days)
        articles: List[Article] = []
        page = 1
        offset = 0
        page_size = knowledge.api_page_size or 20

        for _ in range(30):  # safety cap
            params: Dict[str, Any] = {}
            ptype = knowledge.api_pagination_type
            pparam = knowledge.api_pagination_param or "page"
            if ptype == "page":
                params[pparam] = page
            elif ptype == "offset":
                params[pparam] = offset

            try:
                resp = self.session.get(
                    knowledge.api_endpoint, params=params, timeout=self.timeout
                )
                if resp.status_code != 200:
                    break
                data = resp.json()
            except Exception as exc:
                logger.debug(f"API pagination error: {exc}")
                break

            batch, _ = self._extract_articles_from_json(
                data, company, base_url, now,
                items_path=knowledge.api_items_path,
                date_field=knowledge.api_date_field,
                title_field=knowledge.api_title_field,
                link_field=knowledge.api_link_field,
            )
            if not batch:
                break

            articles.extend(a for a in batch if is_within_days(a.date, self.days, now))

            # Stop paginating when the oldest article in the batch is past the cutoff
            oldest = min(
                (datetime.strptime(a.date, "%Y-%m-%d") for a in batch if a.date),
                default=now,
            )
            if oldest < cutoff:
                break

            page += 1
            offset += page_size
            time.sleep(knowledge.rate_limit_delay)

        return articles

    # -------------------------------------------------------- JSON extraction

    def _extract_articles_from_json(
        self,
        data: Any,
        company: str,
        base_url: str,
        now: datetime,
        items_path: Optional[str] = None,
        date_field: Optional[str] = None,
        title_field: Optional[str] = None,
        link_field: Optional[str] = None,
    ) -> Tuple[List[Article], Dict]:
        """Auto-detect or use known field mappings to pull Article objects from JSON."""
        items = self._resolve_items(data, items_path)
        if not items:
            return [], {}

        sample = next((i for i in items if isinstance(i, dict)), None)
        if not sample:
            return [], {}

        tf = title_field or _detect_field(sample, _TITLE_FIELDS)
        df = date_field or _detect_field(sample, _DATE_FIELDS)
        lf = link_field or _detect_field(sample, _LINK_FIELDS)

        if not tf or not df:
            return [], {}

        detected_path = items_path
        if not detected_path and isinstance(data, dict):
            # record which key held the list
            for k, v in data.items():
                if isinstance(v, list) and v and v[0] is sample:
                    detected_path = k
                    break

        articles = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_title = item.get(tf, "")
            # WordPress nests title as {"rendered": "..."}
            if isinstance(raw_title, dict):
                raw_title = raw_title.get("rendered") or raw_title.get("text", "")
            raw_date = item.get(df, "")
            raw_link = item.get(lf, "") if lf else ""
            # WordPress sometimes uses guid.rendered for the link
            if isinstance(raw_link, dict):
                raw_link = raw_link.get("rendered", "") or raw_link.get("href", "")

            if not raw_title or not raw_date:
                continue

            date_str = normalize_date(str(raw_date), now)
            if not date_str or not is_within_days(date_str, self.days, now):
                continue

            link = normalize_url(base_url, str(raw_link)) if raw_link else base_url

            articles.append(Article(
                date=date_str, company=company,
                title=str(raw_title).strip(), link=link,
            ))

        meta = {
            "items_path": detected_path,
            "date_field": df,
            "title_field": tf,
            "link_field": lf,
        }
        return articles, meta

    @staticmethod
    def _resolve_items(data: Any, items_path: Optional[str] = None) -> List:
        """Navigate data via dot-path and return the first list found."""
        if items_path:
            node = data
            for key in items_path.split("."):
                if isinstance(node, dict):
                    node = node.get(key, [])
                else:
                    node = []
                    break
            if isinstance(node, list):
                return node

        if isinstance(data, list):
            return data

        if isinstance(data, dict):
            for key in ("articles", "items", "posts", "results", "data",
                        "news", "stories", "releases", "entries", "records"):
                if key in data and isinstance(data[key], list):
                    return data[key]
            # fallback: first list value
            for v in data.values():
                if isinstance(v, list) and v:
                    return v

        return []

    # -------------------------------------------------------- embedded JSON

    def _scan_embedded_json(
        self, url: str, company: str, now: datetime
    ) -> Tuple[List[Article], Optional[str]]:
        """Look for article data embedded in the page's script tags."""
        try:
            resp = self.session.get(url, timeout=self.timeout)
            html = resp.text
        except Exception:
            return [], None

        # NextJS
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(1))
                articles = self._deep_search_json(data, company, url, now)
                if articles:
                    return articles, "__NEXT_DATA__"
            except (json.JSONDecodeError, Exception):
                pass

        # JSON-LD (schema.org NewsArticle / Article)
        articles = self._extract_json_ld(html, company, url, now)
        if articles:
            return articles, "json_ld"

        # Generic window.* state objects
        for pattern in (
            r'window\.__NUXT__\s*=\s*(\{.*?\})\s*;?\s*</script>',
            r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>',
            r'window\.initialData\s*=\s*(\{.*?\})\s*;?\s*</script>',
        ):
            m = re.search(pattern, html, re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group(1))
                    articles = self._deep_search_json(data, company, url, now)
                    if articles:
                        return articles, "window_state"
                except (json.JSONDecodeError, Exception):
                    pass

        return [], None

    def _extract_embedded(self, url: str, company: str, now: datetime) -> List[Article]:
        articles, _ = self._scan_embedded_json(url, company, now)
        return articles

    def _extract_json_ld(self, html: str, company: str, base_url: str, now: datetime) -> List[Article]:
        articles = []
        for m in re.finditer(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html, re.DOTALL
        ):
            try:
                data = json.loads(m.group(1))
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    itype = item.get("@type", "")
                    if itype in ("NewsArticle", "Article", "BlogPosting"):
                        title = item.get("headline") or item.get("name", "")
                        date_raw = item.get("datePublished") or item.get("dateModified", "")
                        link = item.get("url") or ""
                        if isinstance(item.get("mainEntityOfPage"), dict):
                            link = item["mainEntityOfPage"].get("@id", link)
                        if not title or not date_raw:
                            continue
                        date_str = normalize_date(str(date_raw), now)
                        if not date_str or not is_within_days(date_str, self.days, now):
                            continue
                        articles.append(Article(
                            date=date_str, company=company,
                            title=str(title).strip(),
                            link=normalize_url(base_url, str(link)) if link else base_url,
                        ))
            except (json.JSONDecodeError, Exception):
                continue
        return articles

    def _deep_search_json(
        self, data: Any, company: str, base_url: str, now: datetime, _depth: int = 0
    ) -> List[Article]:
        """Recursively search a JSON blob for article arrays."""
        if _depth > 6:
            return []
        if isinstance(data, list) and data and isinstance(data[0], dict):
            articles, _ = self._extract_articles_from_json(data, company, base_url, now)
            if articles:
                return articles
        if isinstance(data, dict):
            articles, _ = self._extract_articles_from_json(data, company, base_url, now)
            if articles:
                return articles
            for v in data.values():
                result = self._deep_search_json(v, company, base_url, now, _depth + 1)
                if result:
                    return result
        return []


# ---------------------------------------------------------------------- utils

def _detect_field(sample: dict, candidates: List[str]) -> Optional[str]:
    for c in candidates:
        if c in sample:
            return c
    lower_map = {k.lower(): k for k in sample}
    for c in candidates:
        if c.lower() in lower_map:
            return lower_map[c.lower()]
    return None
