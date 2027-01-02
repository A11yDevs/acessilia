"""Resolve parent links among elements restored by document rescue."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from acessilia_core.manifest.models import ManifestElement


def primary_source_identity_index(
    replaced_primary: Mapping[int, Sequence[dict[str, Any]]],
    retained_elements: Sequence[ManifestElement] = (),
    *,
    primary_provider: str = "",
) -> dict[str, set[tuple[int, str]]]:
    """Index primary source refs from replaced donors and retained pages.

    The extraction artifact identifies every replaced page and stores its
    original primary rows. Page routing replaces only those pages, so a page
    outside that set remains from the primary extraction. Elements there may
    omit ``metadata.provider``; an explicit non-primary provider or fusion
    marker prevents them from supplying primary identity evidence.
    """
    identities: dict[str, set[tuple[int, str]]] = {}
    for page, rows in replaced_primary.items():
        for row in rows:
            source_ref = row.get("source_ref")
            donor_id = row.get("id")
            if isinstance(source_ref, str) and isinstance(donor_id, str):
                identities.setdefault(source_ref, set()).add((page, donor_id))
    if primary_provider:
        for element in retained_elements:
            element_page = element.page_number
            provider = element.metadata.get("provider")
            if (
                element_page is None
                or element_page in replaced_primary
                or (provider is not None and provider != primary_provider)
                or element.metadata.get("fusion_provider")
                or element.source_ref is None
            ):
                continue
            identities.setdefault(element.source_ref, set()).add(
                (element_page, element.id)
            )
    return identities


def rebuild_rescued_hierarchy(
    donors: Mapping[int, list[ManifestElement]],
    selected: Mapping[int, Sequence[tuple[ManifestElement, ManifestElement]]],
    donor_identity_counts: Mapping[int, Mapping[str, int]] | None = None,
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None = None,
) -> None:
    """Restore parent links among donors selected in each rescue page batch.

    Edges are considered in donor reading order. A candidate edge is accepted
    only when its parent is selected on the same page and following already
    accepted edges from that parent cannot reach the child.
    """
    for page, selected_pairs in selected.items():
        donor_counts = (
            donor_identity_counts.get(page, {})
            if donor_identity_counts is not None
            else Counter(donor.id for donor in donors.get(page, []))
        )
        selected_by_id = {
            donor.id: rescued
            for donor, rescued in selected_pairs
            if donor_counts[donor.id] == 1
        }
        accepted_parent: dict[str, str] = {}
        for donor, child in sorted(
            selected_pairs,
            key=lambda item: (item[0].reading_order, item[0].id),
        ):
            donor_id = donor.id
            parent_id = donor.parent_id
            parent = _selected_rescued_parent(
                donor,
                child,
                page,
                donor_counts,
                selected_by_id,
                primary_source_identities,
            )
            if parent is None or parent_id is None:
                continue
            if _rescued_parent_creates_cycle(donor_id, parent_id, accepted_parent):
                continue
            _set_rescued_parent_link(child, parent, donor.parent_ref)
            accepted_parent[donor_id] = parent_id


def _selected_rescued_parent(
    donor: ManifestElement,
    child: ManifestElement,
    page: int,
    donor_counts: Mapping[str, int],
    selected_by_id: Mapping[str, ManifestElement],
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None,
) -> ManifestElement | None:
    """Resolve a selected, unique, same-page parent when its reference agrees."""
    if donor_counts[donor.id] != 1:
        return None
    parent_id = donor.parent_id
    if parent_id is None or donor_counts.get(parent_id, 0) != 1:
        return None
    parent = selected_by_id.get(parent_id)
    if parent is None or parent.id == child.id:
        return None
    if _parent_ref_conflicts(
        donor.parent_ref,
        (page, parent_id),
        primary_source_identities,
    ):
        return None
    return parent


def _parent_ref_conflicts(
    parent_ref: str | None,
    candidate_identity: tuple[int, str],
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None,
) -> bool:
    """Whether an explicit parent reference identifies another primary row."""
    if parent_ref is None or primary_source_identities is None:
        return False
    return any(
        identity != candidate_identity
        for identity in primary_source_identities.get(parent_ref, set())
    )


def _set_rescued_parent_link(
    child: ManifestElement,
    parent: ManifestElement,
    parent_ref: str | None,
) -> None:
    """Apply a parent edge and retain any legacy reference as metadata."""
    child.parent_id = parent.id
    child.parent_ref = parent_ref
    if (
        child.parent_ref is not None
        and parent.source_ref is not None
        and child.parent_ref != parent.source_ref
    ):
        child.metadata.setdefault("original_parent_ref", child.parent_ref)
        child.parent_ref = parent.source_ref


def _rescued_parent_creates_cycle(
    child_id: str, parent_id: str, accepted_parent: Mapping[str, str]
) -> bool:
    """Whether adding this parent edge reaches the child through accepted edges."""
    cursor: str | None = parent_id
    visited: set[str] = set()
    while cursor is not None and cursor not in visited:
        if cursor == child_id:
            return True
        visited.add(cursor)
        cursor = accepted_parent.get(cursor)
    return False
