"""
CLI entry point.

Usage:
    python -m newsroom_scraper <url> <company> [days]
    python -m newsroom_scraper --domains          # list learned domains
    python -m newsroom_scraper --forget <url>     # reset domain knowledge
"""

import sys
import json
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)


def main():
    from newsroom_scraper import NewsScraper

    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    scraper = NewsScraper()

    if args[0] == "--domains":
        print(json.dumps(scraper.known_domains(), indent=2))
        return

    if args[0] == "--forget" and len(args) >= 2:
        scraper.forget(args[1])
        print(f"Knowledge reset for {args[1]}")
        return

    if len(args) < 2:
        print("Usage: python -m newsroom_scraper <url> <company> [days]")
        sys.exit(1)

    url = args[0]
    company = args[1]
    days = int(args[2]) if len(args) > 2 else 7

    result = scraper.scrape(url, company, days)
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
