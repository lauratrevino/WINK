"""Marks finished deadlines already counted in a semester summary.

Revision ID: a7b9c1d4e6f8
Revises: f6a8b0c3d5e7
"""
from alembic import op

revision = "a7b9c1d4e6f8"
down_revision = "f6a8b0c3d5e7"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE deadlines ADD COLUMN IF NOT EXISTS closed BOOLEAN NOT NULL DEFAULT FALSE")


def downgrade():
    op.execute("ALTER TABLE deadlines DROP COLUMN IF EXISTS closed")
