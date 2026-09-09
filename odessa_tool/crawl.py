"""BFS orchestrator: search a person, extract relatives, recurse."""

from __future__ import annotations

import logging
from collections import deque

from .config import CrawlConfig
from .extraction import extract_relatives, split_full_name
from .graph import PersonGraph, build_relationship
from .http_client import PoliteSession, RequestBudgetExceeded
from .models import SearchHit
from .normalization import load_variant_table, person_identity_key
from .site import discover_form, fetch_document, search_all_categories


def run_crawl(config: CrawlConfig, logger: logging.Logger) -> PersonGraph:
    session = PoliteSession(config, logger)
    graph = PersonGraph()
    variant_table = load_variant_table()

    form_config = discover_form(session, logger)

    visited_identities: set[tuple[str, str]] = set()
    visited_documents: set[str] = set()
    queue: deque[tuple[str, str, int]] = deque([(config.given_name, config.surname, 0)])

    root_person = graph.get_or_create_person(config.given_name, config.surname, variant_table, 0)
    logger.info("Starting crawl from %s (max depth %d, request budget %d)",
                root_person.display_name(), config.max_depth, config.max_requests)

    budget_exhausted = False

    while queue and not budget_exhausted:
        given, surname, depth = queue.popleft()
        key = person_identity_key(given, surname, variant_table)
        identity = (key.given, key.surname)
        if identity in visited_identities:
            continue
        visited_identities.add(identity)

        person = graph.get_or_create_person(given, surname, variant_table, depth)
        logger.info("[depth %d] Searching for %s", depth, person.display_name())

        try:
            hits: list[SearchHit] = search_all_categories(
                session,
                form_config,
                given,
                surname,
                logger,
                config.village_filter,
                config.max_hits_per_category,
            )
        except RequestBudgetExceeded:
            logger.warning("Request budget exhausted while searching for %s; stopping.", person.display_name())
            break

        docs_fetched_for_person = 0
        for hit in hits:
            graph.merge_person_attrs(person.id, sources=[hit.document_url])

            text = hit.snippet
            if (
                config.fetch_full_documents
                and hit.document_url
                and hit.document_url not in visited_documents
                and docs_fetched_for_person < config.max_docs_per_person
            ):
                try:
                    doc_text = fetch_document(session, hit.document_url, logger)
                except RequestBudgetExceeded:
                    logger.warning("Request budget exhausted while fetching documents; stopping.")
                    budget_exhausted = True
                    break
                visited_documents.add(hit.document_url)
                docs_fetched_for_person += 1
                if doc_text:
                    text = doc_text

            extraction = extract_relatives(text, given, surname, hit.document_url)

            if extraction.self_surname_aliases:
                graph.merge_person_attrs(person.id, surnames=extraction.self_surname_aliases)

            for candidate in extraction.relatives:
                rel_given, rel_surname = split_full_name(candidate.raw_name)
                if not rel_given or not rel_surname:
                    # A bare single-word match (only a given name, or only a
                    # surname) is too ambiguous to safely spawn a distinct
                    # person -- it's usually a table cell where the other
                    # half of the name was inherited/blank in the source,
                    # not a genuinely one-word identity.
                    continue
                rel_key = person_identity_key(rel_given, rel_surname, variant_table)
                if (rel_key.given, rel_key.surname) == identity:
                    continue  # pattern matched the subject's own name; skip self-edges

                relative = graph.get_or_create_person(rel_given, rel_surname, variant_table, depth + 1)
                graph.add_relationship(build_relationship(person, relative, candidate))

                rel_identity = (rel_key.given, rel_key.surname)
                if depth + 1 <= config.max_depth and rel_identity not in visited_identities:
                    queue.append((rel_given, rel_surname, depth + 1))

            for pf in extraction.person_facts:
                fact_given, fact_surname = split_full_name(pf.raw_name)
                if not fact_given or not fact_surname:
                    continue
                fact_person = graph.get_or_create_person(fact_given, fact_surname, variant_table, depth + 1)
                graph.merge_person_attrs(
                    fact_person.id,
                    birth_year=pf.birth_year,
                    birth_place=pf.birth_place,
                    death_year=pf.death_year,
                    death_place=pf.death_place,
                )

            for mf in extraction.marriages:
                a_given, a_surname = split_full_name(mf.spouse_a)
                b_given, b_surname = split_full_name(mf.spouse_b)
                if not (a_given and a_surname and b_given and b_surname):
                    continue
                person_a = graph.get_or_create_person(a_given, a_surname, variant_table, depth + 1)
                person_b = graph.get_or_create_person(b_given, b_surname, variant_table, depth + 1)
                graph.record_marriage(person_a.id, person_b.id, mf.marriage_year, mf.marriage_place)

        if budget_exhausted:
            break
        if session.request_count >= config.max_requests:
            logger.warning("Request budget reached (%d); ending crawl with partial results.", config.max_requests)
            break

    logger.info(
        "Crawl finished: %d people, %d relationships, %d requests used (%d served from cache).",
        len(list(graph.people())),
        len(list(graph.relationships())),
        session.request_count,
        session.cache_hit_count,
    )
    return graph
