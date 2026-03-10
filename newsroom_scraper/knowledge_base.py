import json
import dataclasses
import logging
from pathlib import Path
from typing import Optional, Dict
from urllib.parse import urlparse
from datetime import datetime

from .models import DomainKnowledge

logger = logging.getLogger(__name__)


class KnowledgeBase:
    """Persistent per-domain knowledge store backed by a JSON file."""

    DEFAULT_PATH = Path.home() / ".newsroom_scraper" / "knowledge.json"

    def __init__(self, storage_path: Optional[str] = None):
        self.path = Path(storage_path) if storage_path else self.DEFAULT_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data: Dict[str, DomainKnowledge] = {}
        self._load()

    # ------------------------------------------------------------------ I/O

    def _load(self):
        if not self.path.exists():
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw: Dict = json.load(fh)
            valid_fields = {f.name for f in dataclasses.fields(DomainKnowledge)}
            for domain, data in raw.items():
                filtered = {k: v for k, v in data.items() if k in valid_fields}
                self._data[domain] = DomainKnowledge(**filtered)
        except Exception as exc:
            logger.warning(f"Could not load knowledge base ({exc}); starting fresh.")
            self._data = {}

    def _save(self):
        try:
            raw = {d: dataclasses.asdict(k) for d, k in self._data.items()}
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(raw, fh, indent=2)
        except Exception as exc:
            logger.warning(f"Could not save knowledge base: {exc}")

    # --------------------------------------------------------------- helpers

    @staticmethod
    def _domain(url: str) -> str:
        return urlparse(url).netloc

    # ------------------------------------------------------------ public API

    def get(self, url: str) -> DomainKnowledge:
        """Return existing knowledge for the domain, or a blank record."""
        domain = self._domain(url)
        return self._data.get(domain, DomainKnowledge(domain=domain))

    def save(self, url: str, knowledge: DomainKnowledge):
        """Persist updated knowledge after a successful scrape."""
        domain = self._domain(url)
        knowledge.domain = domain
        knowledge.last_successful_scrape = datetime.now().isoformat()
        knowledge.success_count = knowledge.success_count + 1
        self._data[domain] = knowledge
        self._save()
        logger.debug(f"Knowledge saved for {domain} (method={knowledge.primary_method})")

    def record_failure(self, url: str):
        domain = self._domain(url)
        if domain in self._data:
            self._data[domain].failure_count += 1
            self._save()

    def all_domains(self) -> Dict[str, DomainKnowledge]:
        return dict(self._data)

    def forget(self, url: str):
        """Remove knowledge for a domain (force re-discovery on next run)."""
        domain = self._domain(url)
        self._data.pop(domain, None)
        self._save()
