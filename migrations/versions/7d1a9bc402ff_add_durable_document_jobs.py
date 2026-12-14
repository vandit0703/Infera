"""Add durable document processing jobs and stages.

Revision ID: 7d1a9bc402ff
Revises: 2f59aa1f40f6
Create Date: 2026-12-11 00:00:00
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = "7d1a9bc402ff"
down_revision = "2f59aa1f40f6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("document", sa.Column("progress", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("document", sa.Column("processing_stage", sa.String(length=40), nullable=False, server_default="uploaded"))
    op.add_column("document", sa.Column("processing_started_at", sa.DateTime(), nullable=True))
    op.add_column("document", sa.Column("processing_completed_at", sa.DateTime(), nullable=True))
    op.add_column("document", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("document") as batch:
        batch.alter_column("status", existing_type=sa.String(length=20), type_=sa.String(length=32), existing_nullable=False)
        batch.drop_constraint("ck_document_status", type_="check")
        batch.create_check_constraint(
            "ck_document_status",
            "status IN ('pending', 'uploaded', 'queued', 'processing', 'extracting', 'ocr_processing', 'chunking', 'generating_embeddings', 'indexing', 'completed', 'failed')",
        )

    op.create_table(
        "processing_job",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("locked_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="ck_processing_job_status"),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", name="uq_processing_job_document"),
    )
    op.create_index("ix_processing_job_owner_id", "processing_job", ["owner_id"])
    op.create_index("ix_processing_job_status", "processing_job", ["status"])
    op.create_index("ix_processing_job_document_id", "processing_job", ["document_id"])
    op.create_index("ix_processing_job_locked_at", "processing_job", ["locked_at"])

    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT id, owner_id, status FROM document")).mappings().all()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in rows:
        status = row["status"]
        if status in {"pending", "processing"}:
            connection.execute(
                sa.text("UPDATE document SET status='queued', processing_stage='queued', progress=0 WHERE id=:id"),
                {"id": row["id"]},
            )
            connection.execute(
                sa.text("INSERT INTO processing_job (owner_id, document_id, status, attempts, created_at) VALUES (:owner_id, :document_id, 'queued', 0, :created_at)"),
                {"owner_id": row["owner_id"], "document_id": row["id"], "created_at": now},
            )
        elif status == "completed":
            connection.execute(sa.text("UPDATE document SET processing_stage='completed', progress=100 WHERE id=:id"), {"id": row["id"]})
        elif status == "failed":
            connection.execute(sa.text("UPDATE document SET processing_stage='failed' WHERE id=:id"), {"id": row["id"]})


def downgrade():
    connection = op.get_bind()
    connection.execute(sa.text("UPDATE document SET status='pending' WHERE status IN ('uploaded', 'queued', 'extracting', 'ocr_processing', 'chunking', 'generating_embeddings', 'indexing')"))
    connection.execute(sa.text("UPDATE document SET status='processing' WHERE status='processing'"))
    op.drop_index("ix_processing_job_locked_at", table_name="processing_job")
    op.drop_index("ix_processing_job_document_id", table_name="processing_job")
    op.drop_index("ix_processing_job_status", table_name="processing_job")
    op.drop_index("ix_processing_job_owner_id", table_name="processing_job")
    op.drop_table("processing_job")
    with op.batch_alter_table("document") as batch:
        batch.drop_constraint("ck_document_status", type_="check")
        batch.create_check_constraint("ck_document_status", "status IN ('pending', 'processing', 'completed', 'failed')")
        batch.alter_column("status", existing_type=sa.String(length=32), type_=sa.String(length=20), existing_nullable=False)
        batch.drop_column("retry_count")
        batch.drop_column("processing_completed_at")
        batch.drop_column("processing_started_at")
        batch.drop_column("processing_stage")
        batch.drop_column("progress")
