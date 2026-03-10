"""
NewsScraper – main entry point.

Orchestration logic:
  - Check the knowledge base for a known-working method on this domain.
  - Try that method first; fall through to remaining methods on failure/empty.
  - After a successful scrape, persist updated knowledge.
  - After each failure, record the failure count.
"""

import logging
from typing import Any, Dict, List, Optional
from datetime import datetime

from .models import Article, DomainKnowledge, ScrapingResult
from .knowledge_base import KnowledgeBase
from .methods.feed_api import FeedApiMethod
from .methods.html_parse import HtmlParseMethod
from .methods.js_render import JsRenderMethod

logger = logging.getLogger(__name__)

_METHOD_CLASSES = {
    "feed_api": FeedApiMethod,
    "html": HtmlParseMethod,
    "js": JsRenderMethod,
}
_DEFAULT_ORDER = ["feed_api", "html", "js"]


class NewsScraper:
    """
    Adaptive newsroom scraper with persistent per-domain intelligence.

    Usage::

        scraper = NewsScraper()
        result  = scraper.scrape("https://example.com/newsroom", "Example Co")
        print(result.to_dict())
    """

    def __init__(
        self,
        knowledge_base_path: Optional[str] = None,
        days: int = 7,
        timeout: int = 15,
    ):
        self.days = days
        self.timeout = timeout
        self.kb = KnowledgeBase(knowledge_base_path)

    # ---------------------------------------------------------------- public

    def scrape(
        self,
        url: str,
        company: str,
        days: Optional[int] = None,
    ) -> ScrapingResult:
        """Scrape a single newsroom URL. Returns a ScrapingResult."""
        effective_days = days if days is not None else self.days
        now = datetime.now()
        knowledge = self.kb.get(url)

        method_order = _build_order(knowledge.primary_method)
        articles: List[Article] = []
        used_method: Optional[str] = None

        for method_name in method_order:
            cls = _METHOD_CLASSES[method_name]
            method = cls(days=effective_days, timeout=self.timeout)  # type: ignore[call-arg]

            logger.info(f"[{company}] Trying method '{method_name}' on {url}")
            try:
                batch = method.scrape(url, company, knowledge)
            except Exception as exc:
                logger.warning(f"[{company}] Method '{method_name}' raised: {exc}")
                self.kb.record_failure(url)
                continue

            if batch:
                articles = batch
                used_method = method_name

                # Merge any newly discovered knowledge into the existing record
                disc = method.get_discovered_knowledge()
                if disc:
                    knowledge = _merge_knowledge(knowledge, disc)

                knowledge.primary_method = method_name
                self.kb.save(url, knowledge)
                logger.info(
                    f"[{company}] Method '{method_name}' succeeded: "
                    f"{len(articles)} articles"
                )
                break
            else:
                logger.info(f"[{company}] Method '{method_name}' returned 0 articles.")

        articles.sort(key=lambda a: a.date or "", reverse=True)
        dates = [a.date for a in articles if a.date]

        return ScrapingResult(
            metadata={
                "source_url": url,
                "company_name": company,
                "scrape_date": now.strftime("%Y-%m-%d"),
                "articles_found": len(articles),
                "date_range": {
                    "from": min(dates) if dates else None,
                    "to": max(dates) if dates else None,
                },
                "extraction_method": used_method,
                "days_requested": effective_days,
            },
            articles=articles,
        )

    def scrape_many(
        self,
        targets: List[Dict[str, str]],
        days: Optional[int] = None,
    ) -> Dict[str, ScrapingResult]:
        """
        Scrape multiple targets.

        targets format::

            [{"url": "https://...", "company": "Company Name"}, ...]
        """
        return {
            t["url"]: self.scrape(t["url"], t["company"], days)
            for t in targets
        }

    # --------------------------------------------------------------- introspection

    def known_domains(self) -> Dict[str, Any]:
        """Summary of all domains the scraper has learned about."""
        return {
            domain: {
                "primary_method": k.primary_method,
                "feed_url": k.feed_url,
                "api_endpoint": k.api_endpoint,
                "success_count": k.success_count,
                "failure_count": k.failure_count,
                "last_successful_scrape": k.last_successful_scrape,
            }
            for domain, k in self.kb.all_domains().items()
        }

    def forget(self, url: str):
        """Reset knowledge for a domain (forces full re-discovery next run)."""
        self.kb.forget(url)
        logger.info(f"Forgot knowledge for {url}")


# ---------------------------------------------------------------- helpers

def _build_order(primary: Optional[str]) -> List[str]:
    if primary and primary in _METHOD_CLASSES:
        rest = [m for m in _DEFAULT_ORDER if m != primary]
        return [primary] + rest
    return list(_DEFAULT_ORDER)


def _merge_knowledge(base: DomainKnowledge, discovered: DomainKnowledge) -> DomainKnowledge:
    """Copy non-None fields from discovered into base."""
    import dataclasses
    for f in dataclasses.fields(DomainKnowledge):
        disc_val = getattr(discovered, f.name)
        if disc_val is not None and disc_val != f.default:
            setattr(base, f.name, disc_val)
    return base
