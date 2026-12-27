# WINK: What I Need to Know

WINK is an AI academic coach for college students. Students upload their own course materials (syllabi, calendars, assignments, notes) and WINK answers questions about them, tracks deadlines, creates practice questions and helps with grade calculations.

Created by Dr. Laura L. Trevino. Website: https://mywink.ai

## Features

- **Ask WINK:** chat about course material, with maps, images and diagrams where helpful. Conversations can be exported or shared by read-only link.
- **Deadlines and calendar:** dates are pulled from uploaded files and can be confirmed, corrected or dismissed. Reminder emails are available.
- **Practice:** flashcards, review questions, quizzes and study plans.
- **Grade calculator:** grading weights from a syllabus and what is needed to reach a target.
- **Progress and Wrapped:** a student's own study habits.
- **School theming:** colors and campus information for the student's school.
- **Demo:** sample courses without an account.
- **Blackboard sign-in (LTI 1.3):** built, not yet tested with a live school.
- **Admin tools:** analytics, answer review, health checks, problem reports, archive and erase.

## Technology

Python 3.11, Flask 3, PostgreSQL, Gunicorn and Docker. Anthropic Claude for AI answers. Voyage AI for document search (optional, falls back to TF-IDF). Amazon SES for email. Jinja2 templates and plain JavaScript with no build step.

## Run locally

Requires Python 3.11+, PostgreSQL and, optionally, `tesseract-ocr` for reading images.

```bash
pip install -r requirements.txt

export DATABASE_URL="postgres://user:pass@localhost/wink_dev"
export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export ADMIN_EMAILS="you@example.com"
export ANTHROPIC_API_KEY="your-key"
export FLASK_ENV=development

python3 app.py
```

The main tables are created at startup. To finish a new database, run:

```bash
alembic stamp a0205eeb64e6
alembic upgrade head
```

For an existing database, read `migrations/README.md` first.

## Settings

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | Yes | PostgreSQL connection |
| `SECRET_KEY` | Yes | Signs sessions and protects two-factor secrets |
| `ADMIN_EMAILS` | Yes | Administrator accounts, comma separated |
| `ANTHROPIC_API_KEY` | For AI | Chat and generation |
| `VOYAGE_API_KEY` | No | Better document search |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `FROM_EMAIL` | For email | Outgoing mail |
| `SES_NOTIFICATION_TOPIC_ARN` | For email | Bounce handling |
| `SUPPORT_EMAIL` | No | Contact address shown to students |
| `CRON_SECRET` | For jobs | Protects scheduled jobs |
| `UPLOAD_FOLDER` | No | Upload location (use a persistent disk) |
| `MAX_REGISTRATIONS` | No | Sign-up limit, default 1000 |
| `LTI_CLIENT_ID`, `LTI_BASE_URL`, `LTI_DEPLOYMENT_IDS` | For Blackboard | School connection |

See `wink/config.py` for model choices and other limits.

## Tests

Use an empty test database, because the tests erase data.

```bash
createdb wink_test
export DATABASE_URL="postgres://postgres:password@localhost/wink_test"
export SECRET_KEY="test"
export ADMIN_EMAIL="admin@example.edu"
pytest
```

## Deployment and operations

The app ships as a Docker container (see `Dockerfile`).

- `/health`: pass or fail check for uptime monitors
- `/health-page`: full diagnostics, administrator sign-in required
- Scheduled jobs are triggered by the scripts in `scripts/` (see `scripts/README.md`)

## Security notes

- Strict Content Security Policy, with hashes computed at startup (`wink/csp_hashes.py`). Scripts that add styles at run time must set the page nonce.
- Rate limits on sign-in, registration and password reset are keyed by IP address and account.
- New database changes go through Alembic, not `init_db()`.
