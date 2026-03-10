from abc import ABC, abstractmethod
from typing import List, Optional

from ..models import Article, DomainKnowledge


class BaseMethod(ABC):
    METHOD_NAME: str = "base"

    def __init__(self, days: int = 7):
        self.days = days
        self._discovered_knowledge: Optional[DomainKnowledge] = None

    @abstractmethod
    def scrape(self, url: str, company: str, knowledge: DomainKnowledge) -> List[Article]:
        """Return articles from the last `self.days` days, or an empty list."""

    @abstractmethod
    def can_use_knowledge(self, knowledge: DomainKnowledge) -> bool:
        """True if the stored knowledge is sufficient to skip re-discovery."""

    def get_discovered_knowledge(self) -> Optional[DomainKnowledge]:
        """Knowledge updated or discovered during this scrape run."""
        return self._discovered_knowledge
