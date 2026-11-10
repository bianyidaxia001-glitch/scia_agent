"""领域专属能力表（FR5.1—FR5.4）。

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "process_parameters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("canonical", sa.String(length=64), nullable=False),
        sa.Column("raw_term", sa.String(length=128), nullable=False),
        sa.Column("raw_text", sa.String(length=512), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("value_min", sa.Float(), nullable=True),
        sa.Column("value_max", sa.Float(), nullable=True),
        sa.Column("is_range", sa.Boolean(), nullable=False),
        sa.Column("qualifier", sa.String(length=16), nullable=True),
        sa.Column("text_value", sa.String(length=128), nullable=True),
        sa.Column("materials", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("outlier", sa.Boolean(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("sentence", sa.Text(), nullable=True),
        sa.Column("sentence_start", sa.Integer(), nullable=False),
        sa.Column("ext_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(["chunk_id"], ["document_chunks.id"]),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_process_parameters_document_id", "process_parameters", ["document_id"])
    op.create_index("ix_process_parameters_canonical", "process_parameters", ["canonical"])
    op.create_index(
        "uq_process_parameters_anchor",
        "process_parameters",
        ["document_id", "canonical", "char_start", "char_end"],
        unique=True,
    )

    op.create_table(
        "defect_annotations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=True),
        sa.Column("canonical", sa.String(length=64), nullable=False),
        sa.Column("raw_term", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("negated", sa.Boolean(), nullable=False),
        sa.Column("evidence_kind", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("sentence", sa.Text(), nullable=True),
        sa.Column("sentence_start", sa.Integer(), nullable=False),
        sa.Column("ext_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(["chunk_id"], ["document_chunks.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_defect_annotations_document_id", "defect_annotations", ["document_id"])
    op.create_index("ix_defect_annotations_canonical", "defect_annotations", ["canonical"])
    op.create_index("ix_defect_annotations_kind", "defect_annotations", ["evidence_kind"])
    op.create_index(
        "uq_defect_annotations_anchor",
        "defect_annotations",
        ["document_id", "canonical", "char_start"],
        unique=True,
    )

    op.create_table(
        "graph_entities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.String(length=24), nullable=False),
        sa.Column("canonical_name", sa.String(length=256), nullable=False),
        sa.Column("normalized_name", sa.String(length=256), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("attributes", sa.JSON(), nullable=False),
        sa.Column("mention_count", sa.Integer(), nullable=False),
        sa.Column("document_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_graph_entities_type", "graph_entities", ["entity_type"])
    op.create_index(
        "uq_graph_entities_type_name", "graph_entities", ["entity_type", "normalized_name"], unique=True
    )

    op.create_table(
        "graph_relations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("predicate", sa.String(length=32), nullable=False),
        sa.Column("polarity", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("support_count", sa.Integer(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["subject_id"], ["graph_entities.id"]),
        sa.ForeignKeyConstraint(["object_id"], ["graph_entities.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_graph_relations_subject", "graph_relations", ["subject_id"])
    op.create_index("ix_graph_relations_object", "graph_relations", ["object_id"])
    op.create_index("ix_graph_relations_predicate", "graph_relations", ["predicate"])
    op.create_index(
        "uq_graph_relations_triple", "graph_relations", ["subject_id", "predicate", "object_id"], unique=True
    )

    op.create_table(
        "graph_builds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("triggered_by", sa.Uuid(), nullable=True),
        sa.Column("documents_processed", sa.Integer(), nullable=False),
        sa.Column("entities_created", sa.Integer(), nullable=False),
        sa.Column("entities_updated", sa.Integer(), nullable=False),
        sa.Column("relations_created", sa.Integer(), nullable=False),
        sa.Column("relations_updated", sa.Integer(), nullable=False),
        sa.Column("entity_total", sa.Integer(), nullable=False),
        sa.Column("relation_total", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["triggered_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "experiment_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("material", sa.String(length=128), nullable=True),
        sa.Column("target_property", sa.String(length=64), nullable=False),
        sa.Column("target_value", sa.Float(), nullable=True),
        sa.Column("target_direction", sa.String(length=24), nullable=False),
        sa.Column("combinations", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("support_count", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("caveats", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("feasibility_score", sa.Integer(), nullable=True),
        sa.Column("evaluated_by", sa.Uuid(), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evaluation_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["evaluated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_experiment_plans_owner_id", "experiment_plans", ["owner_id"])
    op.create_index("ix_experiment_plans_property", "experiment_plans", ["target_property"])


def downgrade() -> None:
    op.drop_index("ix_experiment_plans_property", table_name="experiment_plans")
    op.drop_index("ix_experiment_plans_owner_id", table_name="experiment_plans")
    op.drop_table("experiment_plans")

    op.drop_table("graph_builds")

    op.drop_index("uq_graph_relations_triple", table_name="graph_relations")
    op.drop_index("ix_graph_relations_predicate", table_name="graph_relations")
    op.drop_index("ix_graph_relations_object", table_name="graph_relations")
    op.drop_index("ix_graph_relations_subject", table_name="graph_relations")
    op.drop_table("graph_relations")

    op.drop_index("uq_graph_entities_type_name", table_name="graph_entities")
    op.drop_index("ix_graph_entities_type", table_name="graph_entities")
    op.drop_table("graph_entities")

    op.drop_index("uq_defect_annotations_anchor", table_name="defect_annotations")
    op.drop_index("ix_defect_annotations_kind", table_name="defect_annotations")
    op.drop_index("ix_defect_annotations_canonical", table_name="defect_annotations")
    op.drop_index("ix_defect_annotations_document_id", table_name="defect_annotations")
    op.drop_table("defect_annotations")

    op.drop_index("uq_process_parameters_anchor", table_name="process_parameters")
    op.drop_index("ix_process_parameters_canonical", table_name="process_parameters")
    op.drop_index("ix_process_parameters_document_id", table_name="process_parameters")
    op.drop_table("process_parameters")
