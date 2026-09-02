from odessa_tool.parsing import parse_results, passes_village_filter, split_into_blocks
from odessa_tool.models import SearchHit
from .conftest import load_fixture


def test_parse_results_dt_style():
    html = load_fixture("search_results_dt.html")
    hits = parse_results(html, "Stumpp", "Family Histories", "https://odessa3.org/cgi-bin/query.cgi?q=Stumpp")
    assert len(hits) == 2
    assert hits[0].document_url == "https://odessa3.org/collections/families/stumpp_family.txt"
    assert "Karl Stumpp" in hits[0].snippet
    assert "1896" in hits[0].dates_found


def test_parse_results_h3_pre_style_real_odessa_format():
    # This is the actual live odessa3.org CGI output format: <h3>File:
    # ... <a>title</a></h3> immediately followed by a <pre> record block.
    html = load_fixture("search_results_h3_pre.html")
    hits = parse_results(html, "Karl Stumpp", "Bessarabian Collection", "https://odessa3.org/re-cgi-bin/hsearch")
    assert len(hits) == 2
    assert hits[0].document_url == "http://odessa3.org/collections/bess/koblenz/link/halle.txt"
    assert hits[0].title == "Halle Bessarabia - a Koblenz Extraction (E. Wise)"
    assert "husband:" in hits[0].snippet
    assert "m. Karl Stumpp" in hits[0].snippet
    assert hits[1].document_url == "http://odessa3.org/collections/bess/koblenz/link/koblenz8.txt"


def test_parse_results_p_fallback_style():
    html = load_fixture("search_results_p_fallback.html")
    hits = parse_results(html, "Mustermann", "Church Records", "https://odessa3.org/cgi-bin/query.cgi?q=Mustermann")
    # the boilerplate first <p> is too short/without a link-bearing pattern
    # to matter; both real result paragraphs should be found
    urls = {h.document_url for h in hits}
    assert "https://odessa3.org/collections/church/Sterbweideenstal_baptisms.txt" in urls
    assert "https://odessa3.org/collections/church/arzis_marriages.txt" in urls


def test_parse_results_no_hits_page_returns_empty_not_a_fake_hit():
    # The ODESSA CGI's "No information found" banner sits after a
    # dangling unclosed <P>, which some HTML parsers merge into a stray
    # paragraph -- a naive selector fallback would mistake that banner
    # text for a real search hit.
    html = load_fixture("search_results_no_hits.html")
    hits = parse_results(html, "Jakob Stumpp", "Family Histories", "https://odessa3.org/re-cgi-bin/hsearch")
    assert hits == []


def test_parse_results_no_lexicon_page_returns_empty_not_a_fake_hit():
    # A query term the site's search index has never seen at all (e.g. a
    # place-name spelling it doesn't recognize) gets a different banner:
    # "Sorry, no query terms are in the lexicon" -- must not be mistaken
    # for a real hit either.
    html = load_fixture("search_results_no_lexicon.html")
    hits = parse_results(html, "Rischkany", "Bessarabian Collection", "https://odessa3.org/re-cgi-bin/hsearch")
    assert hits == []


def test_passes_village_filter_empty_filter_keeps_everything():
    hit = SearchHit(snippet="something", places_found="")
    assert passes_village_filter(hit, []) is True


def test_passes_village_filter_matches_snippet_or_places():
    hit = SearchHit(snippet="born in Sterbweideenstal in 1885", places_found="")
    assert passes_village_filter(hit, ["Sterbweideenstal"]) is True
    assert passes_village_filter(hit, ["Odessa"]) is False


def test_split_into_blocks_blank_line_separated():
    text = "Block one.\n\nBlock two.\n\nBlock three."
    blocks = split_into_blocks(text)
    assert blocks == ["Block one.", "Block two.", "Block three."]


def test_split_into_blocks_falls_back_to_lines():
    text = "line one\nline two\nline three"
    blocks = split_into_blocks(text)
    assert blocks == ["line one", "line two", "line three"]
