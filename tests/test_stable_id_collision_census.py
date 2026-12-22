"""Two graph-distinct people can share one stable id, and the export says so.

``PersonGraph.person_stable_id`` hashes a person's name key plus birth
year/place and death year/place -- nothing else. Identities the graph splits
on *parentage* (the pair-aware parent-conflict split) are content-identical
by construction, so they collide. INV-02 forbids fixing that by comparing
names, and changing the id payload would invalidate every cross-crawl
binding it exists to provide, so the export reports the collision instead of
pretending it cannot happen (docs/open_tasks.md section 119).

INV-05: the census is counts only -- never an id, a name or a value.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _split_pair(graph: PersonGraph) -> tuple:
    """Two identities under one name, separated only by identity suffix --
    the shape a parent-conflict split mints."""
    a = graph.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    b = graph.get_or_create_person(
        "Georg", "Quellenfeld", VARIANTS, 0, identity_suffix="pair-2",
    )
    assert a.id != b.id, "the fixture must produce two distinct identities"
    return a, b


class TestCollisionIsReal:
    def test_two_split_identities_share_one_stable_id(self):
        g = PersonGraph()
        a, b = _split_pair(g)
        assert g.person_stable_id(a) == g.person_stable_id(b)

    def test_distinguishing_birth_data_separates_them(self):
        """The id is content-derived, so stated birth data does separate
        them -- it is only the content-identical split that collides."""
        g = PersonGraph()
        a, b = _split_pair(g)
        g.merge_person_attrs(a.id, birth_year="1875", variant_table=VARIANTS)
        assert g.person_stable_id(a) != g.person_stable_id(b)


class TestCensus:
    def test_a_clean_graph_censuses_zero(self):
        g = PersonGraph()
        g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
        g.get_or_create_person("Wilhelm", "Ahornbeck", VARIANTS, 0)
        counts = g.stable_id_collision_counts()
        assert counts["people"] == 2
        assert counts["distinct_stable_ids"] == 2
        assert counts["colliding_stable_ids"] == 0
        assert counts["colliding_people"] == 0
        assert counts["largest_collision"] == 0

    def test_a_collision_is_counted(self):
        g = PersonGraph()
        _split_pair(g)
        g.get_or_create_person("Wilhelm", "Ahornbeck", VARIANTS, 0)
        counts = g.stable_id_collision_counts()
        assert counts["people"] == 3
        assert counts["distinct_stable_ids"] == 2
        assert counts["colliding_stable_ids"] == 1
        assert counts["colliding_people"] == 2
        assert counts["largest_collision"] == 2

    def test_three_identities_on_one_id(self):
        g = PersonGraph()
        for suffix in (None, "pair-2", "pair-3"):
            g.get_or_create_person(
                "Georg", "Quellenfeld", VARIANTS, 0, identity_suffix=suffix,
            )
        counts = g.stable_id_collision_counts()
        assert counts["colliding_stable_ids"] == 1
        assert counts["colliding_people"] == 3
        assert counts["largest_collision"] == 3

    def test_the_census_is_counts_only(self):
        """INV-05: no id, no name, no value may appear in the payload."""
        g = PersonGraph()
        _split_pair(g)
        counts = g.stable_id_collision_counts()
        assert set(counts) == {
            "people", "distinct_stable_ids", "colliding_stable_ids",
            "colliding_people", "largest_collision",
        }
        for value in counts.values():
            assert isinstance(value, int)
        assert "Quellenfeld" not in repr(counts)

    def test_an_empty_graph_censuses_zero(self):
        counts = PersonGraph().stable_id_collision_counts()
        assert counts["people"] == 0
        assert counts["distinct_stable_ids"] == 0
        assert counts["colliding_stable_ids"] == 0
        assert counts["largest_collision"] == 0


class TestArtefact:
    def test_the_artefact_writes_the_five_keys_in_order(self, tmp_path):
        from odessa_tool.crawl import IDENTITY_SUMMARY_SUFFIX, write_identity_summary

        g = PersonGraph()
        _split_pair(g)
        path = tmp_path / f"Synthetic{IDENTITY_SUMMARY_SUFFIX}"
        payload = write_identity_summary(g.stable_id_collision_counts(), path)
        assert path.exists()
        assert list(payload) == [
            "people", "distinct_stable_ids", "colliding_stable_ids",
            "colliding_people", "largest_collision",
        ]
        assert payload["colliding_stable_ids"] == 1

    def test_the_artefact_bytes_are_deterministic(self, tmp_path):
        from odessa_tool.crawl import write_identity_summary

        g = PersonGraph()
        _split_pair(g)
        counts = g.stable_id_collision_counts()
        first = tmp_path / "a.json"
        second = tmp_path / "b.json"
        write_identity_summary(counts, first)
        write_identity_summary(counts, second)
        assert first.read_bytes() == second.read_bytes()

    def test_the_artefact_carries_no_name(self, tmp_path):
        from odessa_tool.crawl import write_identity_summary

        g = PersonGraph()
        _split_pair(g)
        path = tmp_path / "c.json"
        write_identity_summary(g.stable_id_collision_counts(), path)
        assert "Quellenfeld" not in path.read_text(encoding="utf-8")

    def test_the_run_summary_payload_did_not_grow(self, tmp_path):
        """The identity census is a separate artefact precisely because the
        run summary's six-key payload is pinned."""
        from odessa_tool.crawl import write_run_summary

        payload = write_run_summary(
            {"people": 1, "relationships": 0, "requests": 0,
             "cache_served": 0, "budget": 10, "categories": 0},
            tmp_path / "run.json",
        )
        assert list(payload) == [
            "people", "relationships", "requests", "cache_served",
            "budget", "categories",
        ]
