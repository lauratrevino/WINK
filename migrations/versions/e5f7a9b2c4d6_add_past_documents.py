"""Files a student moved to Past courses.

Revision ID: e5f7a9b2c4d6
Revises: d4e6f8a1b3c5
"""
from alembic import op

revision = "e5f7a9b2c4d6"
down_revision = "d4e6f8a1b3c5"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS past_documents (
        id SERIAL PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        filename TEXT NOT NULL, orig_name TEXT NOT NULL, course TEXT NOT NULL,
        uploaded_at TIMESTAMP, archived_at TIMESTAMP NOT NULL DEFAULT NOW())""")


def downgrade():
    op.execute("DROP TABLE IF EXISTS past_documents")
