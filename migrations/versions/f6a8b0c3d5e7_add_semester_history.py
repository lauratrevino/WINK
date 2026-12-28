"""One summary row per finished semester.

Revision ID: f6a8b0c3d5e7
Revises: e5f7a9b2c4d6
"""
from alembic import op

revision = "f6a8b0c3d5e7"
down_revision = "e5f7a9b2c4d6"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS semester_history (
            id SERIAL PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            label TEXT NOT NULL, courses TEXT NOT NULL DEFAULT '',
            completed INTEGER NOT NULL DEFAULT 0, on_time INTEGER NOT NULL DEFAULT 0,
            missed INTEGER NOT NULL DEFAULT 0, missed_by_course TEXT NOT NULL DEFAULT '{}',
            questions INTEGER NOT NULL DEFAULT 0, active_days INTEGER NOT NULL DEFAULT 0,
            practiced INTEGER NOT NULL DEFAULT 0, ended_at TIMESTAMP NOT NULL DEFAULT NOW())""")


def downgrade():
    op.execute("DROP TABLE IF EXISTS semester_history")
