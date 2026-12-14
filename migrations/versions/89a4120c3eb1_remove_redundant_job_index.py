"""Remove redundant non-unique index from one-job-per-document relation.

Revision ID: 89a4120c3eb1
Revises: 7d1a9bc402ff
Create Date: 2026-12-11 00:00:01
"""
from alembic import op


revision = "89a4120c3eb1"
down_revision = "7d1a9bc402ff"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index("ix_processing_job_document_id", table_name="processing_job")


def downgrade():
    op.create_index("ix_processing_job_document_id", "processing_job", ["document_id"], unique=False)
