"""
HTML parsing method.

Heuristic article detection (in priority order):
  1. Known CSS selectors from knowledge base
  2. <article> tags
  3. Schema.org itemtype markup
  4. Elements with article-like class names
  5. <li> items containing both a <time> and a link
  6. Proximity clustering around <time> elements

Pagination detection:
  - <a rel="next">
  - ?page=N / ?p=N / ?offset=N query parameters
  - "Next" / ">" / "»" anchor text
"""

import re
import time
import logging
from typing import Dict, List, Optional, Set, Tuple
from datetime import datetime
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import requests
from bs4 import BeautifulSoup, Tag

from .base import BaseMethod
from ..models import Article, DomainKnowledge
from ..normalizers import normalize_url, normalize_date, is_within_days

logger = logging.getLogger(__name__)

_ARTICLE_RE = re.compile(
    r"\b(news|press|article|post|release|story|item|card|entry|update|announcement)\b",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"\b(date|time|published|posted|updated|timestamp)\b", re.IGNORECASE)
_NEXT_TEXT_RE = re.compile(r"^(next|next page|»|>)$", re.IGNORECASE)


class HtmlParseMethod(BaseMethod):
    METHOD_NAME = "html"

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
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        })

    def can_use_knowledge(self, knowledge: DomainKnowledge) -> bool:
        return bool(knowledge.html_article_selector)

    # ----------------------------------------------------------------- main

    def scrape(self, url: str, company: str, knowledge: DomainKnowledge) -> List[Article]:
        now = datetime.now()
        seen: Set[str] = set()

        if knowledge.html_article_selector:
            articles = self._scrape_with_knowledge(url, company, knowledge, seen, now)
        else:
            articles, new_knowledge = self._discover_and_scrape(url, company, now, seen)
            if new_knowledge:
                self._discovered_knowledge = new_knowledge

        return articles

    # ------------------------------------------------------ known-selector path

    def _scrape_with_knowledge(
        self,
        url: str,
        company: str,
        knowledge: DomainKnowledge,
        seen: Set[str],
        now: datetime,
    ) -> List[Article]:
        selectors = {
            "container": knowledge.html_article_selector,
            "title": knowledge.html_title_selector,
            "date": knowledge.html_date_selector,
            "link": knowledge.html_link_selector,
        }
        articles: List[Article] = []
        current_url = url

        for _ in range(25):
            soup = self._fetch(current_url)
            if not soup:
                break

            containers = soup.select(selectors["container"]) if selectors["container"] else []
            batch = self._extract_batch(containers, current_url, company, now, selectors, seen)
            in_range = [a for a in batch if is_within_days(a.date, self.days, now)]
            articles.extend(in_range)

            if batch and not in_range:
                break  # All articles are older than the window

            next_url = self._next_page_url(soup, current_url, knowledge)
            if not next_url or next_url == current_url:
                break
            time.sleep(knowledge.rate_limit_delay)
            current_url = next_url

        return articles

    # -------------------------------------------------- auto-discovery path

    def _discover_and_scrape(
        self,
        url: str,
        company: str,
        now: datetime,
        seen: Set[str],
    ) -> Tuple[List[Article], Optional[DomainKnowledge]]:
        soup = self._fetch(url)
        if not soup:
            return [], None

        containers, selectors = self._detect_containers(soup, url)
        if not containers:
            return [], None

        first_batch = self._extract_batch(containers, url, company, now, selectors, seen)
        in_range = [a for a in first_batch if is_within_days(a.date, self.days, now)]
        if not in_range:
            return [], None

        # Build knowledge from discovered selectors
        knowledge = DomainKnowledge(
            html_article_selector=selectors.get("container"),
            html_title_selector=selectors.get("title"),
            html_date_selector=selectors.get("date"),
            html_link_selector=selectors.get("link"),
        )
        pag_type, pag_param, next_sel = self._detect_pagination(soup, url)
        knowledge.html_pagination_type = pag_type
        knowledge.html_pagination_param = pag_param
        knowledge.html_next_link_selector = next_sel

        # Follow pages
        all_articles = list(in_range)
        current_url = url
        for _ in range(25):
            next_url = self._next_page_url(soup, current_url, knowledge)
            if not next_url or next_url == current_url:
                break
            time.sleep(knowledge.rate_limit_delay)
            soup = self._fetch(next_url)
            if not soup:
                break
            containers, _ = self._detect_containers(soup, next_url, selectors.get("container"))
            batch = self._extract_batch(containers, next_url, company, now, selectors, seen)
            in_range_batch = [a for a in batch if is_within_days(a.date, self.days, now)]
            all_articles.extend(in_range_batch)
            if batch and not in_range_batch:
                break
            current_url = next_url

        return all_articles, knowledge

    # --------------------------------------------------- public helper (used by JsRenderMethod)

    def extract_from_soup(
        self,
        soup: BeautifulSoup,
        base_url: str,
        company: str,
        knowledge: DomainKnowledge,
        now: Optional[datetime] = None,
    ) -> List[Article]:
        """Extract articles from a pre-loaded BeautifulSoup object."""
        if now is None:
            now = datetime.now()
        seen: Set[str] = set()
        selectors: Dict[str, Optional[str]] = {}

        if knowledge.html_article_selector:
            selectors = {
                "container": knowledge.html_article_selector,
                "title": knowledge.html_title_selector,
                "date": knowledge.html_date_selector,
                "link": knowledge.html_link_selector,
            }
            containers = soup.select(knowledge.html_article_selector)
        else:
            containers, selectors = self._detect_containers(soup, base_url)

        batch = self._extract_batch(containers, base_url, company, now, selectors, seen)
        return [a for a in batch if is_within_days(a.date, self.days, now)]

    # --------------------------------------------------------- container detection

    def _detect_containers(
        self,
        soup: BeautifulSoup,
        base_url: str,
        known_selector: Optional[str] = None,
    ) -> Tuple[List[Tag], Dict]:
        selectors: Dict[str, Optional[str]] = {}

        if known_selector:
            els = soup.select(known_selector)
            if els:
                return els, {"container": known_selector}

        # 1 – <article> tags
        articles = soup.find_all("article")
        if len(articles) >= 2:
            return articles, {"container": "article"}

        # 2 – schema.org markup
        schema = soup.find_all(attrs={"itemtype": re.compile(r"schema\.org/(News)?Article", re.I)})
        if len(schema) >= 2:
            return schema, {"container": '[itemtype*="schema.org"]'}

        # 3 – repeated class name heuristic
        counts: Dict[str, int] = {}
        for el in soup.find_all(class_=_ARTICLE_RE):
            for cls in el.get("class", []):
                if _ARTICLE_RE.search(cls):
                    counts[cls] = counts.get(cls, 0) + 1
        if counts:
            best = max(counts, key=counts.get)  # type: ignore[arg-type]
            els = soup.find_all(class_=best)
            if len(els) >= 2:
                return els, {"container": f".{best}"}

        # 4 – <li> items in a list that contain <time> and a link
        for list_tag in soup.find_all(["ul", "ol"]):
            items = list_tag.find_all("li", recursive=False)
            if len(items) < 2:
                continue
            hits = sum(
                1 for it in items[:8]
                if (it.find("time") or it.find(class_=_DATE_RE)) and it.find("a", href=True)
            )
            if hits >= min(2, len(items)):
                return items, {"container": None}

        # 5 – cluster around <time> elements
        time_els = soup.find_all("time")
        if len(time_els) >= 2:
            parents = []
            for t in time_els[:12]:
                p = t.parent
                while p and p.name not in ("div", "li", "article", "section", "tr"):
                    p = p.parent
                if p and p.name and p not in parents:
                    parents.append(p)
            if len(parents) >= 2:
                return parents, {"container": None}

        return [], {}

    # --------------------------------------------------------- extraction helpers

    def _extract_batch(
        self,
        containers: List[Tag],
        base_url: str,
        company: str,
        now: datetime,
        selectors: Dict,
        seen: Set[str],
    ) -> List[Article]:
        articles = []
        for container in containers:
            article = self._extract_one(container, base_url, company, now, selectors)
            if article and article.link not in seen:
                seen.add(article.link)
                articles.append(article)
        return articles

    def _extract_one(
        self,
        el: Tag,
        base_url: str,
        company: str,
        now: datetime,
        selectors: Dict,
    ) -> Optional[Article]:
        title = self._get_title(el, selectors.get("title"))
        link = self._get_link(el, base_url, selectors.get("link"))
        date_raw = self._get_date(el, selectors.get("date"))

        if not title or not link or not date_raw:
            return None

        date_str = normalize_date(date_raw, now)
        if not date_str:
            return None

        return Article(date=date_str, company=company, title=title.strip(), link=link)

    def _get_title(self, el: Tag, selector: Optional[str]) -> Optional[str]:
        if selector:
            t = el.select_one(selector)
            return t.get_text(strip=True) if t else None
        for tag in ("h1", "h2", "h3", "h4"):
            t = el.find(tag)
            if t:
                return t.get_text(strip=True)
        for a in el.find_all("a"):
            text = a.get_text(strip=True)
            if len(text) > 20:
                return text
        return None

    def _get_link(self, el: Tag, base_url: str, selector: Optional[str]) -> Optional[str]:
        if selector:
            t = el.select_one(selector)
            if t:
                href = t.get("href") if t.name == "a" else None
                if not href:
                    a = t.find("a", href=True)
                    href = a["href"] if a else None
                return normalize_url(base_url, href) if href else None
        for a in el.find_all("a", href=True):
            href = a["href"]
            if href and not href.startswith(("#", "javascript")):
                return normalize_url(base_url, href)
        return None

    def _get_date(self, el: Tag, selector: Optional[str]) -> Optional[str]:
        if selector:
            t = el.select_one(selector)
            if t:
                return t.get("datetime") or t.get_text(strip=True)
        t = el.find("time")
        if t:
            return t.get("datetime") or t.get_text(strip=True)
        t = el.find(class_=_DATE_RE)
        if t:
            return t.get_text(strip=True)
        # regex scan of inner text
        text = el.get_text(" ", strip=True)
        for pat in (
            r"\b(\d{4}-\d{2}-\d{2})\b",
            r"\b([A-Z][a-z]+ \d{1,2},? \d{4})\b",
            r"\b(\d{1,2} [A-Z][a-z]+ \d{4})\b",
            r"\b(\d+ (?:hour|day|week)s? ago)\b",
        ):
            m = re.search(pat, text)
            if m:
                return m.group(1)
        return None

    # ------------------------------------------------------------ pagination

    def _detect_pagination(
        self, soup: BeautifulSoup, url: str
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        # rel=next link
        a = soup.find("a", rel="next")
        if a:
            href = a.get("href", "")
            param = _url_page_param(href)
            if param:
                return "page_param", param, None
            return "next_link", None, 'a[rel="next"]'

        # "Next" / ">" / "»" anchor
        for a in soup.find_all("a", href=True):
            txt = a.get_text(strip=True)
            if _NEXT_TEXT_RE.match(txt):
                href = a["href"]
                param = _url_page_param(href)
                if param:
                    return "page_param", param, None
                return "next_link", None, None

        # Detect ?page= / ?p= / ?offset= in existing page links
        for a in soup.find_all("a", href=True):
            param = _url_page_param(a["href"])
            if param:
                return "page_param", param, None

        return None, None, None

    def _next_page_url(
        self, soup: BeautifulSoup, current_url: str, knowledge: DomainKnowledge
    ) -> Optional[str]:
        ptype = knowledge.html_pagination_type
        if ptype == "page_param" and knowledge.html_pagination_param:
            return _increment_param(current_url, knowledge.html_pagination_param)
        if ptype == "next_link":
            sel = knowledge.html_next_link_selector or 'a[rel="next"]'
            a = soup.select_one(sel)
            if a and a.get("href"):
                return normalize_url(current_url, a["href"])
        return None

    # ----------------------------------------------------------------------- util

    def _fetch(self, url: str) -> Optional[BeautifulSoup]:
        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code == 200:
                return BeautifulSoup(resp.text, "html.parser")
        except Exception as exc:
            logger.debug(f"Fetch failed for {url}: {exc}")
        return None


# ---------------------------------------------------------------- module helpers

def _url_page_param(href: str) -> Optional[str]:
    for param in ("page", "p", "paged", "offset"):
        if re.search(rf"[?&]{param}=\d+", href):
            return param
    return None


def _increment_param(url: str, param: str) -> str:
    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    current = int(params.get(param, ["1"])[0])
    params[param] = [str(current + 1)]
    return urlunparse(parsed._replace(query=urlencode(params, doseq=True)))
