"""Demo visitors: AI requests used and a returning-browser identifier.

Revision ID: b8c0d2e5f7a9
Revises: a7b9c1d4e6f8
"""
from alembic import op

revision = "b8c0d2e5f7a9"
down_revision = "a7b9c1d4e6f8"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE students ADD COLUMN IF NOT EXISTS demo_ai_used INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE students ADD COLUMN IF NOT EXISTS demo_visitor TEXT NOT NULL DEFAULT ''")


def downgrade():
    op.execute("ALTER TABLE students DROP COLUMN IF EXISTS demo_visitor")
    op.execute("ALTER TABLE students DROP COLUMN IF EXISTS demo_ai_used")
