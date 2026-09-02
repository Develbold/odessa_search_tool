#!/usr/bin/env python3
"""
odessa_search.py
────────────────────────────────────────────────────────────────────────────
Automated search tool for the ODESSA Genealogy Library (odessa3.org).

Searches all 16 data categories for a given list of name variants and
exports results to:
  - CSV  → ready for GRAMPS import
  - JSON → full structured data for further processing
  - TXT  → human-readable research log

Usage:
    python odessa_search.py

Edit the SEARCH_NAMES list and VILLAGE_FILTER below to customise your search.

Dependencies:
    pip install requests beautifulsoup4 lxml
────────────────────────────────────────────────────────────────────────────
"""

import csv
import json
import logging
import time
import re
import sys
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION  –  edit this section to customise your search
# ─────────────────────────────────────────────────────────────────────────────

SEARCH_NAMES: list[str] = [
    # Primary surnames
    "Kessler", "Freymark", "Freimarks", "Freimarck",
    "Rehberg", "Lindenmann", "Lindeman", "Lindenman",
]

# Optional: only keep results that mention one of these place strings.
# Set to an empty list [] to keep all results.
VILLAGE_FILTER: list[str] = ["Sterbweideenstal", "Arzis", "Bessarab"]

# Polite delay between HTTP requests in seconds (please keep >= 2)
REQUEST_DELAY_SECONDS: float = 2.5

# Output directory for result files
OUTPUT_DIR: Path = Path("odessa_results")

# ODESSA base URL
ODESSA_BASE_URL: str = "https://www.odessa3.org"
ODESSA_SEARCH_PAGE: str = f"{ODESSA_BASE_URL}/search.html"

# All 16 ODESSA data categories (display name → form value discovered at runtime)
# The keys are used for logging; the values are filled dynamically.
ODESSA_CATEGORIES: list[str] = [
    "Bessarabian Collection",
    "Bibliography",
    "Cemetery Records",
    "Census Lists",
    "Church Records",
    "Family Histories",
    "Gedlist Files",
    "History Books",
    "Land Records",
    "Obituaries",
    "Prussia - Poland",
    "Reference Data",
    "Ship and Immigration Records",
    "St. Petersburg Archives",
    "Village Compilations",
    "War Records",
]

# ─────────────────────────────────────────────────────────────────────────────
# DATA MODEL
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class SearchHit:
    """One result entry from an ODESSA search."""
    search_name:    str = ""
    category:       str = ""
    title:          str = ""
    snippet:        str = ""
    document_url:   str = ""
    places_found:   str = ""
    dates_found:    str = ""
    names_found:    str = ""
    source_query:   str = ""
    retrieved_at:   str = ""


# ─────────────────────────────────────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────────────────────────────────────

def setup_logging(output_dir: Path) -> logging.Logger:
    output_dir.mkdir(parents=True, exist_ok=True)
    log_file = output_dir / f"search_log_{_timestamp()}.txt"

    logger = logging.getLogger("odessa")
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter("%(asctime)s  %(levelname)-8s  %(message)s",
                            datefmt="%H:%M:%S")

    # Console handler – INFO and above
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # File handler – DEBUG and above (full trace)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    return logger


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# ─────────────────────────────────────────────────────────────────────────────
# STEP 1 – Discover the search form structure dynamically
# ─────────────────────────────────────────────────────────────────────────────

def discover_form(session: requests.Session, logger: logging.Logger) -> dict:
    """
    Fetch the ODESSA search page and extract:
      - form action URL
      - form method (GET / POST)
      - name of the query input field
      - name of the category select field
      - mapping of category display names → option values
    """
    logger.info("Fetching ODESSA search page to discover form parameters …")
    resp = session.get(ODESSA_SEARCH_PAGE, timeout=15)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "lxml")

    # Find the first <form> that contains a text input (the search form)
    form = None
    for f in soup.find_all("form"):
        if f.find("input", {"type": "text"}):
            form = f
            break

    if form is None:
        # Fallback: use the first form on the page
        form = soup.find("form")

    if form is None:
        raise RuntimeError("Could not find a search form on the ODESSA search page.")

    action = form.get("action", "")
    method = form.get("method", "get").lower()

    # Build the absolute action URL
    if action.startswith("http"):
        action_url = action
    elif action.startswith("/"):
        action_url = ODESSA_BASE_URL + action
    else:
        action_url = ODESSA_BASE_URL + "/" + action

    # Find the text input field name (the query/search box)
    query_input = form.find("input", {"type": "text"})
    query_field_name = query_input.get("name", "query") if query_input else "query"

    # Find the <select> element (category dropdown)
    select_el = form.find("select")
    category_field_name = select_el.get("name", "db") if select_el else "db"

    # Map display names → option values
    category_map: dict[str, str] = {}
    if select_el:
        for opt in select_el.find_all("option"):
            display = opt.get_text(strip=True)
            value   = opt.get("value", display)
            category_map[display] = value
    else:
        # Fallback: use display name as value
        for cat in ODESSA_CATEGORIES:
            category_map[cat] = cat

    logger.info(f"  Form action : {action_url}")
    logger.info(f"  Method      : {method.upper()}")
    logger.info(f"  Query field : {query_field_name}")
    logger.info(f"  Category field: {category_field_name}")
    logger.info(f"  Categories found: {len(category_map)}")
    logger.debug(f"  Category map: {json.dumps(category_map, indent=2)}")

    return {
        "action_url":           action_url,
        "method":               method,
        "query_field_name":     query_field_name,
        "category_field_name":  category_field_name,
        "category_map":         category_map,
    }


# ─────────────────────────────────────────────────────────────────────────────
# STEP 2 – Execute a single search
# ─────────────────────────────────────────────────────────────────────────────

def run_search(
    session:      requests.Session,
    form_config:  dict,
    name:         str,
    category_display: str,
    category_value:   str,
    logger:       logging.Logger,
) -> list[SearchHit]:
    """
    Submit one search (name × category) and return a list of SearchHit objects.
    """
    params = {
        form_config["query_field_name"]:    name,
        form_config["category_field_name"]: category_value,
    }

    try:
        if form_config["method"] == "post":
            resp = session.post(form_config["action_url"], data=params, timeout=20)
        else:
            resp = session.get(form_config["action_url"], params=params, timeout=20)

        resp.raise_for_status()
        logger.debug(f"    GET {resp.url} → {resp.status_code}")

    except requests.RequestException as exc:
        logger.warning(f"    Request failed: {exc}")
        return []

    return parse_results(resp.text, name, category_display, resp.url)


# ─────────────────────────────────────────────────────────────────────────────
# STEP 3 – Parse the results page
# ─────────────────────────────────────────────────────────────────────────────

# Regex patterns for extracting contextual data from result snippets
_YEAR_RE   = re.compile(r"\b(1[5-9]\d{2}|20[0-2]\d)\b")
_PLACE_RE  = re.compile(
    r"\b(Sterbweideenstal|Arzis|Bessarab[a-z]*|Krim|Odessa|Akkerman"
    r"|Tarutino|Leipzig|Kischinew|Bolhrad|Bessarabian)\b",
    re.IGNORECASE,
)


def parse_results(
    html:              str,
    search_name:       str,
    category_display:  str,
    source_url:        str,
) -> list[SearchHit]:
    """
    Parse the ODESSA results HTML and extract hit data.

    ODESSA renders results as a list of document snippets.
    This parser is defensive: it tries multiple CSS selectors so it
    keeps working even if ODESSA changes its HTML structure.
    """
    soup = BeautifulSoup(html, "lxml")
    hits: list[SearchHit] = []
    now = datetime.now().isoformat(timespec="seconds")

    # ── Try to locate result containers ────────────────────────────────────
    # ODESSA typically wraps results in <dt>/<dd> pairs, <li> items, or <p> tags.
    result_blocks = (
        soup.select("dt")           # definition-list style (common in older CGI)
        or soup.select("li.result")
        or soup.select(".result")
        or soup.select("p.hit")
        or soup.select("p")         # broad fallback
    )

    # If nothing structured, fall back to all paragraphs with links
    if not result_blocks:
        result_blocks = [p for p in soup.find_all("p") if p.find("a")]

    for block in result_blocks:
        text = block.get_text(separator=" ", strip=True)
        if not text:
            continue

        # Skip boilerplate / navigation paragraphs
        if len(text) < 20:
            continue

        # Find any linked document URL within this block
        anchor = block.find("a", href=True)
        doc_url = ""
        if anchor:
            href = anchor["href"]
            doc_url = href if href.startswith("http") else ODESSA_BASE_URL + "/" + href.lstrip("/")

        # Extract contextual data from the text
        years_found  = ", ".join(sorted(set(_YEAR_RE.findall(text))))
        places_found = ", ".join(sorted(set(_PLACE_RE.findall(text))))

        # Extract any names in the snippet that match our search name (case-insensitive)
        names_found_list = re.findall(
            rf"\b\w*{re.escape(search_name[:4])}\w*\b", text, re.IGNORECASE
        )
        names_found = ", ".join(sorted(set(names_found_list)))

        hit = SearchHit(
            search_name   = search_name,
            category      = category_display,
            title         = (anchor.get_text(strip=True) if anchor else text[:80]),
            snippet       = text[:500],
            document_url  = doc_url,
            places_found  = places_found,
            dates_found   = years_found,
            names_found   = names_found,
            source_query  = source_url,
            retrieved_at  = now,
        )
        hits.append(hit)

    return hits


# ─────────────────────────────────────────────────────────────────────────────
# STEP 4 – Village filter
# ─────────────────────────────────────────────────────────────────────────────

def passes_village_filter(hit: SearchHit) -> bool:
    """Return True if the hit mentions at least one of the VILLAGE_FILTER strings,
    or if no village filter is configured."""
    if not VILLAGE_FILTER:
        return True
    combined = (hit.snippet + " " + hit.places_found).lower()
    return any(v.lower() in combined for v in VILLAGE_FILTER)


# ─────────────────────────────────────────────────────────────────────────────
# STEP 5 – Export results
# ─────────────────────────────────────────────────────────────────────────────

def export_csv(hits: list[SearchHit], output_dir: Path, logger: logging.Logger) -> Path:
    """
    Export to CSV in a format compatible with GRAMPS CSV import.
    Columns: Surname, Given, Gender, Birth date, Birth place, Death date,
             Death place, Note, Source URL.
    The Note column carries the full snippet for manual review.
    """
    path = output_dir / f"odessa_results_{_timestamp()}.csv"

    # GRAMPS-compatible CSV headers
    gramps_headers = [
        "Surname", "Given", "Gender",
        "Birth date", "Birth place",
        "Death date", "Death place",
        "Note", "Source URL",
        # Extra research columns (not imported by GRAMPS but useful)
        "Category", "Document URL", "Search Name", "Retrieved At",
    ]

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=gramps_headers)
        writer.writeheader()

        for hit in hits:
            # Try to split surname / given from the hit title
            parts = hit.title.split(",", 1)
            surname = parts[0].strip() if parts else hit.search_name
            given   = parts[1].strip() if len(parts) > 1 else ""

            # Extract first and last year as birth/death approximations
            years = [y for y in hit.dates_found.split(", ") if y]
            birth_date = years[0]  if years else ""
            death_date = years[-1] if len(years) > 1 else ""

            writer.writerow({
                "Surname":      surname,
                "Given":        given,
                "Gender":       "",
