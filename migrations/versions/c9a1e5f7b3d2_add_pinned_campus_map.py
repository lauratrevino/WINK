"""Let an administrator set a school's interactive campus map.

Revision ID: c9a1e5f7b3d2
Revises: b2f4a6c8d0e1
"""
from alembic import op

revision = "c9a1e5f7b3d2"
down_revision = "b2f4a6c8d0e1"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE school_profiles ADD COLUMN IF NOT EXISTS map_pinned BOOLEAN NOT NULL DEFAULT FALSE")


def downgrade():
    op.execute("ALTER TABLE school_profiles DROP COLUMN IF EXISTS map_pinned")
