"""
newsroom_scraper
~~~~~~~~~~~~~~~~
Adaptive newsroom / press-release scraper with per-domain memory.

Quick start::

    from newsroom_scraper import NewsScraper

    scraper = NewsScraper()
    result  = scraper.scrape("https://example.com/newsroom", "Example Co")

    import json
    print(json.dumps(result.to_dict(), indent=2))
"""

from .scraper import NewsScraper
from .models import Article, ScrapingResult, DomainKnowledge
from .knowledge_base import KnowledgeBase

__all__ = ["NewsScraper", "Article", "ScrapingResult", "DomainKnowledge", "KnowledgeBase"]
