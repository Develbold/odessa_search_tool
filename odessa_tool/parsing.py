"""Parsing of ODESSA search-result HTML and generic document text.

ODESSA's search results are old-CGI-style HTML with no documented,
stable structure, so ``parse_results`` is deliberately defensive: it
tries several selectors in order and falls back to the broadest one that
finds anything.
"""

from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from .config import ODESSA_BASE_URL
from .models import SearchHit

_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20[0-2]\d)\b")
_PLACE_RE = re.compile(
    r"\b(Sterbweideenstal|Arzis|Bessarab[a-z]*|Krim|Odessa|Akkerman"
    r"|Tarutino|Leipzig|Kischinew|Bolhrad|Bessarabian)\b",
    re.IGNORECASE,
)


def _absolutize(href: str) -> str:
    if href.startswith("http"):
        return href
    return ODESSA_BASE_URL + "/" + href.lstrip("/")


def parse_results(
    html: str,
    search_name: str,
    category_display: str,
    source_url: str,
) -> list[SearchHit]:
    """Parse an ODESSA results page into a list of SearchHit objects."""
    soup = BeautifulSoup(html, "lxml")
    hits: list[SearchHit] = []
    now = datetime.now().isoformat(timespec="seconds")

    result_blocks = (
        soup.select("dt")
        or soup.select("li.result")
        or soup.select(".result")
        or soup.select("p.hit")
        or [p for p in soup.find_all("p") if p.find("a")]
        or soup.select("p")
    )

    for block in result_blocks:
        text = block.get_text(separator=" ", strip=True)
        if not text or len(text) < 20:
            continue

        anchor = block.find("a", href=True)
        doc_url = _absolutize(anchor["href"]) if anchor else ""

        years_found = ", ".join(sorted(set(_YEAR_RE.findall(text))))
        places_found = ", ".join(sorted(set(_PLACE_RE.findall(text))))

        names_found_list = re.findall(
            rf"\b\w*{re.escape(search_name[:4])}\w*\b", text, re.IGNORECASE
        ) if len(search_name) >= 4 else []
        names_found = ", ".join(sorted(set(names_found_list)))

        hits.append(
            SearchHit(
                search_name=search_name,
                category=category_display,
                title=(anchor.get_text(strip=True) if anchor else text[:80]),
                snippet=text[:500],
                document_url=doc_url,
                places_found=places_found,
                dates_found=years_found,
                names_found=names_found,
                source_query=source_url,
                retrieved_at=now,
            )
        )

    return hits


def passes_village_filter(hit: SearchHit, village_filter: list[str]) -> bool:
    """Return True if the hit mentions at least one configured village
    name, or if no filter is configured."""
    if not village_filter:
        return True
    combined = (hit.snippet + " " + hit.places_found).lower()
    return any(v.lower() in combined for v in village_filter)


def split_paragraphs(text: str) -> list[str]:
    """Split on blank lines only. Each paragraph is treated as one
    coherent record -- used by extraction.py to avoid pulling in
    unrelated neighboring paragraphs."""
    raw_blocks = re.split(r"\n\s*\n", text)
    return [b.strip() for b in raw_blocks if b.strip()]


def split_into_blocks(text: str) -> list[str]:
    """Split plain document text into paragraph-like blocks, falling
    back to per-line blocks when there are no blank-line separators."""
    blocks = split_paragraphs(text)
    if len(blocks) <= 1:
        blocks = [line.strip() for line in text.splitlines() if line.strip()]
    return blocks
