"""Record the schema that until now existed only in init_db().

Every statement is safe to run on a database that already has it.

Revision ID: b2f4a6c8d0e1
Revises: c5e8b2d4a6f1
"""
from alembic import op

revision = 'b2f4a6c8d0e1'
down_revision = 'c5e8b2d4a6f1'
branch_labels = None
depends_on = None


def upgrade():
    for column in ("original_title TEXT", "original_due_date DATE"):
        op.execute(f"ALTER TABLE deadlines ADD COLUMN IF NOT EXISTS {column}")
    op.execute("ALTER TABLE token_usage ADD COLUMN IF NOT EXISTS web_searches INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE token_usage ALTER COLUMN student_id DROP NOT NULL")
    op.execute("""CREATE TABLE IF NOT EXISTS active_time (
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        visit TEXT NOT NULL, page TEXT NOT NULL,
        started_at TIMESTAMP NOT NULL, last_at TIMESTAMP NOT NULL,
        seconds INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (student_id, visit))""")
    op.execute("""CREATE TABLE IF NOT EXISTS school_profiles (
        university TEXT PRIMARY KEY,
        primary_color TEXT NOT NULL DEFAULT '', accent_color TEXT NOT NULL DEFAULT '',
        city TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '',
        domain TEXT NOT NULL DEFAULT '',
        attempted_at TIMESTAMP NOT NULL DEFAULT NOW())""")
    for column in ("crisis_name", "crisis_phone", "crisis_source", "map_url", "crisis_removed"):
        op.execute(f"ALTER TABLE school_profiles ADD COLUMN IF NOT EXISTS {column} TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE school_profiles ADD COLUMN IF NOT EXISTS help_checked_at TIMESTAMP")
    op.execute("""CREATE TABLE IF NOT EXISTS lti_states (
        state TEXT PRIMARY KEY, nonce TEXT NOT NULL, issuer TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT NOW())""")
    op.execute("""CREATE TABLE IF NOT EXISTS lti_links (
        issuer TEXT NOT NULL, deployment_id TEXT NOT NULL, subject TEXT NOT NULL,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
        PRIMARY KEY (issuer, deployment_id, subject))""")
    op.execute("CREATE TABLE IF NOT EXISTS lti_key (id INTEGER PRIMARY KEY, private_pem TEXT NOT NULL)")


def downgrade():
    # These hold live data and init_db() would recreate them, so nothing is dropped.
    pass
