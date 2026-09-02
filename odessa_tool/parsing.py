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


def _build_hit(
    text: str,
    title: str,
    doc_url: str,
    search_name: str,
    category_display: str,
    source_url: str,
    now: str,
) -> SearchHit:
    years_found = ", ".join(sorted(set(_YEAR_RE.findall(text))))
    places_found = ", ".join(sorted(set(_PLACE_RE.findall(text))))
    names_found_list = (
        re.findall(rf"\b\w*{re.escape(search_name[:4])}\w*\b", text, re.IGNORECASE)
        if len(search_name) >= 4
        else []
    )
    names_found = ", ".join(sorted(set(names_found_list)))

    return SearchHit(
        search_name=search_name,
        category=category_display,
        title=title,
        snippet=text[:1500],
        document_url=doc_url,
        places_found=places_found,
        dates_found=years_found,
        names_found=names_found,
        source_query=source_url,
        retrieved_at=now,
    )


def _parse_h3_pre_results(soup: BeautifulSoup) -> list[tuple[str, str, str]]:
    """The real ODESSA CGI search result format: each hit is an
    ``<h3>File: ... <a href=...>title</a></h3>`` header immediately
    followed by a ``<pre>`` block holding the matched record's raw text
    (often a fixed-width genealogy table). Returns (title, doc_url, text)
    tuples; text keeps original newlines since the table structure is
    meaningful."""
    found: list[tuple[str, str, str]] = []
    for h3 in soup.find_all("h3"):
        pre = h3.find_next_sibling("pre")
        if pre is None:
            continue
        anchor = h3.find("a", href=True)
        doc_url = _absolutize(anchor["href"]) if anchor else ""
        title = anchor.get_text(strip=True) if anchor else h3.get_text(strip=True)
        text = h3.get_text(" ", strip=True) + "\n" + pre.get_text()
        found.append((title, doc_url, text))
    return found


_NO_RESULTS_PHRASES = (
    "no information found",
    "no records found",
    "no matches found",
    "no entries found",
    "no query terms are in the lexicon",
)


def _is_no_results_page(soup: BeautifulSoup) -> bool:
    """The ODESSA CGI reports an empty result with a banner like 'No
    information found in this category', not an empty page. Its dangling
    unclosed <P> before the banner sometimes gets merged by the HTML
    parser into a stray paragraph containing that banner text, which a
    generic selector fallback would otherwise mistake for a real hit."""
    page_text = soup.get_text(" ", strip=True).lower()
    return any(phrase in page_text for phrase in _NO_RESULTS_PHRASES)


def parse_results(
    html: str,
    search_name: str,
    category_display: str,
    source_url: str,
) -> list[SearchHit]:
    """Parse an ODESSA results page into a list of SearchHit objects."""
    soup = BeautifulSoup(html, "lxml")
    now = datetime.now().isoformat(timespec="seconds")

    if _is_no_results_page(soup):
        return []

    h3_pre_hits = _parse_h3_pre_results(soup)
    if h3_pre_hits:
        return [
            _build_hit(text, title, doc_url, search_name, category_display, source_url, now)
            for title, doc_url, text in h3_pre_hits
        ]

    result_blocks = (
        soup.select("dt")
        or soup.select("li.result")
        or soup.select(".result")
        or soup.select("p.hit")
        or [p for p in soup.find_all("p") if p.find("a")]
        or soup.select("p")
    )

    hits: list[SearchHit] = []
    for block in result_blocks:
        text = block.get_text(separator=" ", strip=True)
        if not text or len(text) < 20:
            continue
        anchor = block.find("a", href=True)
        doc_url = _absolutize(anchor["href"]) if anchor else ""
        title = anchor.get_text(strip=True) if anchor else text[:80]
        hits.append(_build_hit(text, title, doc_url, search_name, category_display, source_url, now))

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
