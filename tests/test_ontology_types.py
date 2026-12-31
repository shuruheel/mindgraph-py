"""Static-shape smoke tests for public ontology type models."""

from typing import get_args, get_type_hints

from mindgraph import (
    BatchCreateObjectsResponse,
    BatchDomainObjectInput,
    CreatedObjectResponse,
    OntologicalBaseKind,
    OntologySnapshotRequest,
    OntologySnapshotResponse,
    SemanticMatch,
    SemanticParticipantSlot,
    SemanticValidationAuthoringMode,
    SnapshotObjectEntry,
    SnapshotRelationEntry,
)


def test_semantic_enums_match_the_wire_contract():
    assert set(get_args(OntologicalBaseKind)) == {
        "kind",
        "subkind",
        "dependent_particular",
        "collective",
        "relator",
        "event",
        "quality",
        "unspecified",
    }
    assert set(get_args(SemanticValidationAuthoringMode)) == {
        "off",
        "advisory",
    }


def test_match_models_preserve_required_and_defaultable_keys():
    assert SemanticMatch.__required_keys__ == {
        "version",
        "template",
        "status",
        "evidence",
        "negative_control",
        "confidence",
        "rationale",
    }
    assert "bindings" in SemanticMatch.__optional_keys__
    assert SemanticParticipantSlot.__required_keys__ == {"name", "template_slot"}


def test_snapshot_and_batch_models_preserve_required_and_optional_keys():
    assert OntologySnapshotRequest.__required_keys__ == {"schema_id"}
    assert OntologySnapshotRequest.__optional_keys__ == {
        "project_uid",
        "object_types",
        "since_revision",
        "expected_tombstone_generation",
        "fail_closed_on_tombstone",
        "recorded_us_lte",
        "include_relations",
        "clearance_tier",
        "limit",
    }

    assert SnapshotObjectEntry.__required_keys__ == {
        "uid",
        "revision",
        "object_type",
        "label",
        "summary",
        "version",
        "confidence",
        "recorded_us",
        "created_at",
        "updated_at",
        "fields",
        "props",
    }
    assert SnapshotObjectEntry.__optional_keys__ == set()
    obj_hints = get_type_hints(SnapshotObjectEntry)
    assert obj_hints["created_at"] is float
    assert obj_hints["updated_at"] is float

    assert SnapshotRelationEntry.__required_keys__ == {
        "uid",
        "from_uid",
        "to_uid",
        "relation_type",
        "confidence",
        "weight",
        "created_at",
        "updated_at",
        "fields",
        "props",
    }
    assert SnapshotRelationEntry.__optional_keys__ == set()
    rel_hints = get_type_hints(SnapshotRelationEntry)
    assert rel_hints["created_at"] is float
    assert rel_hints["updated_at"] is float

    assert OntologySnapshotResponse.__required_keys__ == {
        "schema_id",
        "head_revision",
        "tombstone_generation",
        "since_revision",
        "returned_count",
        "has_more",
        "objects",
        "relations",
    }
    assert OntologySnapshotResponse.__optional_keys__ == {
        "live_count",
        "delta",
        "next_revision",
    }

    assert BatchDomainObjectInput.__required_keys__ == {"object_type", "canonical_name"}
    assert BatchDomainObjectInput.__optional_keys__ == {
        "uid",
        "summary",
        "fields",
        "aliases",
        "identity",
        "confidence",
        "reason",
    }

    assert CreatedObjectResponse.__required_keys__ == {
        "uid",
        "revision",
        "created",
        "object_type",
    }
    assert BatchCreateObjectsResponse.__required_keys__ == {
        "schema_id",
        "head_revision",
        "tombstone_generation",
        "created",
    }

    # Ensure get_type_hints resolves cleanly without PEP 604 runtime issues.
    for cls in (
        OntologySnapshotRequest,
        OntologySnapshotResponse,
        SnapshotObjectEntry,
        SnapshotRelationEntry,
        BatchDomainObjectInput,
        CreatedObjectResponse,
        BatchCreateObjectsResponse,
    ):
        assert get_type_hints(cls)
