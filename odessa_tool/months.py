"""Shared English+German month vocabulary for date parsing.

The Bessarabian-German corpus mostly uses English 3-letter month
abbreviations, but some records use German month spellings that don't
share an English prefix (``Mai``, ``März``/``Maerz``, ``Okt``, ``Dez``).
Keeping one vocabulary here stops the extraction, register, parser and
sanity layers from drifting apart -- the bug this fixes.
"""

# English month abbreviations. Where a caller appends an ``[a-z]*`` tail
# this also absorbs full English names ("January") and the German names
# that share an English prefix ("Januar").
ENGLISH_MONTH_ABBREVIATIONS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"

# German month forms NOT already covered by an English prefix. Full forms
# are spelled out rather than given an ``[a-z]*`` tail, so a place name
# that merely begins with one ("Mainz", "Marburg", "Janow") is not consumed.
GERMAN_MONTH_NAMES = (
    "Mai|März|Mär|Maerz|Maer|Okt|Oktober|Dez|Dezember"
)

# One month name (English or German) for date regexes that already place a
# dot/whitespace or a word boundary after it. The whole alternation is wrapped
# in a single non-capturing group so callers can interpolate it inside a
# larger regex without the ``|`` binding only to the German branch.
MONTH_NAME_RE = (
    f"(?:(?:{ENGLISH_MONTH_ABBREVIATIONS})[a-z]*|(?:{GERMAN_MONTH_NAMES}))"
)

# A standalone month token for month-only dates ("Nov 1883"), with explicit
# full names on both sides and ``\\b`` anchors. English and German full names
# are spelled out so the boundary is unambiguous.
MONTH_ONLY_RE = (
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?"
    r"|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?"
    r"|Dec(?:ember)?|Januar|Februar|März|Mär|Maerz|April|Mai|Juni|Juli|August"
    r"|September|Oktober|Okt|November|Dezember|Dez)\b"
)

# Month-number lookup (lowercased token -> 1..12). ``parse_date`` falls back
# to the token's 3-letter prefix, so a German full name resolves through its
# prefix ("januar" -> "jan", "oktober" -> "okt").
MONTH_NUMBERS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    # German additions (prefix -> number)
    "mär": 3, "mae": 3, "mai": 5, "okt": 10, "dez": 12,
}

# The month token inside a date field: ASCII letters plus the German umlauts
# ("März"). The umlaut must be matchable before the MONTH_NUMBERS lookup runs.
MONTH_TOKEN_RE = r"[A-Za-zÄÖÜäöü]+"
