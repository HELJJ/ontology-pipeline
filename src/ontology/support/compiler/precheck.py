from graphlib import TopologicalSorter

from ..ir.base import APPROVED, EvidenceIntegrityError
from ..ir.repository import OntologyIRRepository


class DanglingUnapprovedDependencyError(ValueError):
    pass


def precheck(repo: OntologyIRRepository, preview=False):
    all_rows = list(repo.iter_elements())
    rows = (
        [
            x
            for x in all_rows
            if x.review_status in APPROVED | {"pending_review", "draft"}
        ]
        if preview
        else list(repo.iter_elements(only_approved=True))
    )
    selected = {x.id: x.type for x in rows}
    excluded = {x.id: x.review_status for x in all_rows if x.id not in selected}
    sources = {s.id: s for s in repo.iter_evidences()}
    graph = TopologicalSorter()

    def require(key, *types):
        if selected.get(key) not in types:
            raise DanglingUnapprovedDependencyError(key)

    for row in rows:
        if not row.evidence_ids or not set(row.evidence_ids) <= sources.keys():
            raise EvidenceIntegrityError(row.id)
        if not preview and any(
            sources[k].m7_status in ("FAILED", "UNCHECKED") for k in row.evidence_ids
        ):
            raise EvidenceIntegrityError("trial_only: " + row.id)
        p = row.payload
        if row.type == "class":
            for k in p.parent_ids + p.disjoint_with:
                require(k, "class")
            graph.add(row.id, *p.parent_ids)
        elif row.type == "axiom":
            require(p.subject_id, "class")
            if p.object_id:
                require(p.object_id, "class")
            if p.on_property_id:
                require(p.on_property_id, "object_property", "datatype_property")
        else:
            for k in p.domain_ids:
                require(k, "class")
            if row.type == "object_property":
                for k in p.range_ids:
                    require(k, "class")
                if p.inverse_of:
                    require(p.inverse_of, "object_property")
    graph.prepare()
    return sorted(rows, key=lambda x: x.id), excluded
