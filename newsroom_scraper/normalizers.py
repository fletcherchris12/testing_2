import re
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urljoin, urlparse, urlencode, parse_qs, urlunparse

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "mc_cid", "mc_eid", "fbclid", "gclid", "msclkid",
}

_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_DATE_FORMATS = [
    "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y",
    "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y",
    "%B %d %Y", "%b %d %Y",
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%fZ",
    "%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S GMT",
    "%d-%m-%Y", "%Y.%m.%d",
]


def normalize_url(base_url: str, url: str) -> str:
    """Resolve relative URL and strip tracking parameters."""
    if not url:
        return ""
    url = url.strip()
    absolute = urljoin(base_url, url)
    parsed = urlparse(absolute)
    if not parsed.scheme or not parsed.netloc:
        return ""
    params = parse_qs(parsed.query, keep_blank_values=True)
    clean = {k: v for k, v in params.items() if k not in TRACKING_PARAMS}
    return urlunparse(parsed._replace(query=urlencode(clean, doseq=True)))


def normalize_date(date_str: str, reference: Optional[datetime] = None) -> Optional[str]:
    """Parse any date string to YYYY-MM-DD. Returns None if unparseable."""
    if not date_str:
        return None
    if reference is None:
        reference = datetime.now()

    text = date_str.strip()

    # ---- relative dates ----
    lower = text.lower()
    if "just now" in lower or "moments ago" in lower:
        return reference.strftime("%Y-%m-%d")
    if "yesterday" in lower:
        return (reference - timedelta(days=1)).strftime("%Y-%m-%d")
    if "today" in lower:
        return reference.strftime("%Y-%m-%d")

    m = re.search(r"(\d+)\s+(minute|hour|day|week)s?\s+ago", lower)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n),
                 "day": timedelta(days=n), "week": timedelta(weeks=n)}[unit]
        return (reference - delta).strftime("%Y-%m-%d")

    # ---- try dateparser (optional dep, most flexible) ----
    try:
        import dateparser
        parsed = dateparser.parse(
            text,
            settings={"RELATIVE_BASE": reference, "RETURN_AS_TIMEZONE_AWARE": False},
        )
        if parsed:
            return parsed.strftime("%Y-%m-%d")
    except ImportError:
        pass

    # ---- strptime against known formats ----
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass

    # ---- regex extraction fallbacks ----
    # ISO-ish: 2026-03-10 anywhere in the string
    m = re.search(r"(\d{4})[/\-\.](\d{2})[/\-\.](\d{2})", text)
    if m:
        y, mo, d = m.groups()
        try:
            return datetime(int(y), int(mo), int(d)).strftime("%Y-%m-%d")
        except ValueError:
            pass

    # "March 10, 2026" or "10 March 2026"
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", text)
    if m:
        month_name, day, year = m.groups()
        month = _MONTH_MAP.get(month_name.lower())
        if month:
            try:
                return datetime(int(year), month, int(day)).strftime("%Y-%m-%d")
            except ValueError:
                pass

    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
    if m:
        day, month_name, year = m.groups()
        month = _MONTH_MAP.get(month_name.lower())
        if month:
            try:
                return datetime(int(year), month, int(day)).strftime("%Y-%m-%d")
            except ValueError:
                pass

    return None


def is_within_days(date_str: str, days: int = 7, reference: Optional[datetime] = None) -> bool:
    if reference is None:
        reference = datetime.now()
    normalized = normalize_date(date_str, reference)
    if not normalized:
        return False
    try:
        article_dt = datetime.strptime(normalized, "%Y-%m-%d")
        cutoff = (reference - timedelta(days=days)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return article_dt >= cutoff
    except ValueError:
        return False
