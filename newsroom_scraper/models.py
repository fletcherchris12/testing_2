from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List


@dataclass
class Article:
    date: str       # YYYY-MM-DD
    company: str
    title: str
    link: str


@dataclass
class DomainKnowledge:
    domain: str = ""
    primary_method: Optional[str] = None   # "feed_api" | "html" | "js"

    # Feed / API
    feed_url: Optional[str] = None
    api_endpoint: Optional[str] = None
    api_items_path: Optional[str] = None   # dot-notation: "data.posts"
    api_date_field: Optional[str] = None
    api_title_field: Optional[str] = None
    api_link_field: Optional[str] = None
    api_pagination_type: Optional[str] = None   # "page" | "offset" | "none"
    api_pagination_param: Optional[str] = None
    api_page_size: int = 20

    # Embedded JSON (NextJS, Nuxt, etc.)
    embedded_json_key: Optional[str] = None

    # HTML parsing
    html_article_selector: Optional[str] = None
    html_title_selector: Optional[str] = None
    html_date_selector: Optional[str] = None
    html_link_selector: Optional[str] = None
    html_pagination_type: Optional[str] = None  # "page_param" | "next_link" | "none"
    html_pagination_param: Optional[str] = None
    html_next_link_selector: Optional[str] = None

    # General
    rate_limit_delay: float = 1.0
    notes: str = ""
    last_successful_scrape: Optional[str] = None
    success_count: int = 0
    failure_count: int = 0


@dataclass
class ScrapingResult:
    metadata: Dict[str, Any]
    articles: List[Article]

    def to_dict(self) -> Dict:
        return {
            "metadata": self.metadata,
            "articles": [
                {"date": a.date, "company": a.company, "title": a.title, "link": a.link}
                for a in self.articles
            ],
        }
