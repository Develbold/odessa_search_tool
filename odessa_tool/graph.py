"""The in-memory family graph: people, relationships, and family-group
derivation for GEDCOM export.

Backed by ``networkx.MultiDiGraph`` so multiple independent pieces of
evidence for the same relationship pair can coexist as separate edges
(each with its own confidence/source), rather than collapsing them. This
is also the object exported wholesale as GraphML/DOT/PNG -- the "graph of
all data" deliverable, distinct from the (confidence-gated) GEDCOM file.
"""

from __future__ import annotations

import networkx as nx

from .models import Evidence, FamilyGroup, Person, RelationCandidate, Relationship
from .normalization import VariantTable, normalize_display_casing, person_identity_key

# Roles where the *captured* name is the parent and the subject is the child.
_SUBJECT_IS_CHILD_ROLES = {"subject-is-child", "father-is-object", "mother-is-object"}
_SUBJECT_IS_PARENT_ROLES = {"subject-is-parent-list"}
_SYMMETRIC_ROLES = {"subject-is-spouse", "subject-is-sibling"}

_ROLE_TO_RELATION_LABEL = {
    "subject-is-spouse": "spouse",
    "subject-is-sibling": "sibling",
}


def build_relationship(subject: Person, relative: Person, candidate: RelationCandidate) -> Relationship:
    """Decide edge direction from the candidate's role and build the
    Relationship. Parent-child edges always point parent -> child."""
    evidence = Evidence(
        document_url=candidate.document_url,
        search_name=subject.display_name(),
        category="",
        snippet_text=candidate.evidence_snippet,
        pattern_name=candidate.pattern_name,
    )

    if candidate.role in _SUBJECT_IS_CHILD_ROLES:
        person_a, person_b = relative.id, subject.id  # parent, child
    elif candidate.role in _SUBJECT_IS_PARENT_ROLES:
        person_a, person_b = subject.id, relative.id  # parent, child
    else:
        person_a, person_b = subject.id, relative.id  # symmetric

    return Relationship(
        type=candidate.relation_type,
        person_a=person_a,
        person_b=person_b,
        confidence=candidate.confidence,
        evidence=evidence,
    )


class PersonGraph:
    def __init__(self) -> None:
        self.g = nx.MultiDiGraph()
        self._people: dict[str, Person] = {}
        self._identity_index: dict[tuple[str, str], str] = {}
        self._marriages: dict[frozenset[str], tuple[str | None, str | None]] = {}
        # A parent-child-only view, kept separate from self.g (which also
        # holds spouse/sibling edges that don't imply ancestry), so cycle
        # detection can run a plain reachability check on just descent.
        self._parent_child_graph = nx.DiGraph()
        self._next_id = 1

    def _new_id(self) -> str:
        pid = f"P{self._next_id}"
        self._next_id += 1
        return pid

    def get_or_create_person(
        self, given: str, surname: str, variant_table: VariantTable, depth: int
    ) -> Person:
        # ODESSA source text sometimes writes a name in ALL CAPS for
        # emphasis (e.g. a surname in narrative prose); undo that here,
        # at the single choke point every given/surname pair passes
        # through, so every downstream export sees ordinary title case.
        # Identity matching is unaffected -- person_identity_key already
        # normalizes case on its own.
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        index_key = (key.given, key.surname)

        existing_id = self._identity_index.get(index_key)
        if existing_id:
            person = self._people[existing_id]
            person.given_names.add(given)
            person.surnames.add(surname)
            person.depth_discovered = min(person.depth_discovered, depth)
            return person

        person = Person(
            id=self._new_id(),
            primary_given=given,
            primary_surname=surname,
            given_names={given},
            surnames={surname},
            depth_discovered=depth,
        )
        self._people[person.id] = person
        self._identity_index[index_key] = person.id
        self.g.add_node(person.id)
        return person

    def merge_person_attrs(
        self,
        person_id: str,
        sources: list[str] | None = None,
        notes: list[str] | None = None,
        surnames: list[str] | None = None,
        **scalar_attrs,
    ) -> None:
        person = self._people[person_id]
        if sources:
            for s in sources:
                if s and s not in person.sources:
                    person.sources.append(s)
        if notes:
            for n in notes:
                if n and n not in person.notes:
                    person.notes.append(n)
        if surnames:
            for s in surnames:
                if s:
                    person.surnames.add(normalize_display_casing(s))
        for field_name, value in scalar_attrs.items():
            if value and not getattr(person, field_name, None):
                setattr(person, field_name, value)

    def record_marriage(
        self, person_a_id: str, person_b_id: str, year: str | None, place: str | None
    ) -> None:
        if not year and not place:
            return
        key = frozenset({person_a_id, person_b_id})
        existing_year, existing_place = self._marriages.get(key, (None, None))
        self._marriages[key] = (existing_year or year, existing_place or place)

    def would_create_cycle(self, parent_id: str, child_id: str) -> bool:
        """Would a parent_id -> child_id parent-child edge make someone
        their own ancestor? True if child_id is already recorded as an
        ancestor of parent_id (a path child_id -> ... -> parent_id
        already exists in the parent-child-only graph), which is only
        possible from a real document contradiction or -- far more
        commonly -- two distinct same-named people (e.g. across
        generations) having been merged into one Person by name-only
        identity matching."""
        if parent_id == child_id:
            return True
        if not self._parent_child_graph.has_node(child_id) or not self._parent_child_graph.has_node(parent_id):
            return False
        return nx.has_path(self._parent_child_graph, child_id, parent_id)

    def add_relationship(self, rel: Relationship) -> None:
        for _, data in self.g.get_edge_data(rel.person_a, rel.person_b, default={}).items():
            existing: Relationship = data["rel"]
            if (
                existing.type == rel.type
                and existing.evidence.document_url == rel.evidence.document_url
                and existing.evidence.pattern_name == rel.evidence.pattern_name
            ):
                return  # already recorded from this exact evidence
        undirected = rel.type in ("spouse", "sibling")
        self.g.add_edge(rel.person_a, rel.person_b, rel=rel, undirected=undirected)
        if rel.type == "parent-child":
            self._parent_child_graph.add_edge(rel.person_a, rel.person_b)

    def people(self):
        return self._people.values()

    def get_person(self, person_id: str) -> Person:
        return self._people[person_id]

    def relationships(self):
        for _, _, data in self.g.edges(data=True):
            yield data["rel"]

    def families(self, min_confidence: float = 0.0) -> list[FamilyGroup]:
        """Derive FAM-shaped groups from spouse and parent-child edges at
        or above ``min_confidence``. Single-parent and childless-couple
        groups are valid; sibling-only relationships (no shared parent)
        cannot become a structural FAM and are left to NOTE cross-refs."""
        spouse_pairs: dict[frozenset[str], float] = {}
        parent_child: list[tuple[str, str, float]] = []

        for rel in self.relationships():
            if rel.confidence < min_confidence:
                continue
            if rel.type == "spouse":
                key = frozenset({rel.person_a, rel.person_b})
                spouse_pairs[key] = max(spouse_pairs.get(key, 0.0), rel.confidence)
            elif rel.type == "parent-child":
                parent_child.append((rel.person_a, rel.person_b, rel.confidence))

        groups: dict[frozenset[str], FamilyGroup] = {}
        next_fam_id = 1

        def group_for(key: frozenset[str], confidence: float, note: str | None = None) -> FamilyGroup:
            nonlocal next_fam_id
            if key not in groups:
                groups[key] = FamilyGroup(id=f"F{next_fam_id}", confidence=confidence)
                next_fam_id += 1
                if note:
                    groups[key].notes.append(note)
            else:
                groups[key].confidence = max(groups[key].confidence, confidence)
            return groups[key]

        for pair_key, confidence in spouse_pairs.items():
            group_for(pair_key, confidence)

        # index children by their set of known parents
        parent_sets: dict[str, set[str]] = {}
        for parent_id, child_id, confidence in parent_child:
            parent_sets.setdefault(child_id, set()).add(parent_id)

        child_confidence: dict[tuple[str, str], float] = {
            (p, c): conf for p, c, conf in parent_child
        }

        for child_id, parents in parent_sets.items():
            key = frozenset(parents)
            confs = [child_confidence[(p, child_id)] for p in parents]
            note = None
            if len(parents) == 2 and key not in spouse_pairs:
                note = "inferred family grouping: no direct spousal evidence between parents"
            group = group_for(key, min(confs), note=note)
            if child_id not in group.child_ids:
                group.child_ids.append(child_id)

        # assign husb/wife/single-parent slots
        for key, group in groups.items():
            parent_ids = [pid for pid in key]
            if len(parent_ids) == 2:
                a, b = sorted(parent_ids)
                sex_a = self._people[a].sex
                sex_b = self._people[b].sex
                if sex_a == "F" and sex_b != "F":
                    group.wife_id, group.husb_id = a, b
                else:
                    group.husb_id, group.wife_id = a, b
            elif len(parent_ids) == 1:
                (only,) = parent_ids
                if self._people[only].sex == "F":
                    group.wife_id = only
                else:
                    group.husb_id = only
            if key in self._marriages:
                group.marriage_year, group.marriage_place = self._marriages[key]

        return list(groups.values())
