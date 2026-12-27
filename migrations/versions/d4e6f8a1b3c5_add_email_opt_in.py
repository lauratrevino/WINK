"""Reminder and weekly summary emails are opt-in.

Revision ID: d4e6f8a1b3c5
Revises: c9a1e5f7b3d2
"""
from alembic import op

revision = "d4e6f8a1b3c5"
down_revision = "c9a1e5f7b3d2"
branch_labels = None
depends_on = None


def upgrade():
    for column in ("email_reminders", "email_digest"):
        op.execute(f"ALTER TABLE students ADD COLUMN IF NOT EXISTS {column} BOOLEAN NOT NULL DEFAULT FALSE")


def downgrade():
    for column in ("email_reminders", "email_digest"):
        op.execute(f"ALTER TABLE students DROP COLUMN IF EXISTS {column}")
