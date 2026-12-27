import logging
import os
import re

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Configurable via env var because this MUST point at a mounted Render
# Persistent Disk in production — Render's own application filesystem is
# ephemeral and gets wiped on every redeploy/restart. Falling back to a
# path under BASE_DIR (inside the app's own code directory) is fine for
# local development, but would silently lose every uploaded document on
# the next deploy if left as the default in production. See
# services/health.py's upload_storage check, which warns if this is
# still pointing at the BASE_DIR fallback while ENV=production.
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER") or os.path.join(BASE_DIR, "uploads")
# Photos/images and videos are understood through Claude vision (see
# services/vision.py), not just OCR. "ppt"/"key" are accepted so a student
# can attach them, but only pptx text/images can be read directly.
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif"}
VIDEO_EXTS = {"mp4", "mov", "m4v", "webm", "avi", "mkv", "mpg", "mpeg", "wmv", "3gp"}
ALLOWED_EXT = {"pdf", "docx", "txt", "pptx", "xlsx", "csv", "md", "rtf"} | IMAGE_EXTS | VIDEO_EXTS

# No upload size limit by default. Set WINK_MAX_UPLOAD_MB to a number to
# re-impose one (Flask rejects anything larger with a 413).
_max_mb = os.environ.get("WINK_MAX_UPLOAD_MB", "").strip()
MAX_UPLOAD_BYTES = int(float(_max_mb) * 1024 * 1024) if _max_mb else None

# Vision (images, slide images, video frames)
VISION_MODEL = os.environ.get("WINK_VISION_MODEL", "claude-haiku-4-5-20251001")
VISION_MAX_EDGE_PX = 1568
VISION_MAX_IMAGE_BYTES = 4 * 1024 * 1024
PPTX_MAX_IMAGES_DESCRIBED = int(os.environ.get("WINK_PPTX_MAX_IMAGES", "40"))
VIDEO_MAX_FRAMES = int(os.environ.get("WINK_VIDEO_MAX_FRAMES", "16"))
MEDIA_TIME_BUDGET_SECONDS = int(os.environ.get("WINK_MEDIA_BUDGET_SECONDS", "300"))

# Zip-bomb ceiling for docx/pptx/xlsx. Raised so large slide decks with
# embedded photos/video still extract; the per-entry ratio check remains.
MAX_ZIP_UNCOMPRESSED_BYTES = int(os.environ.get("WINK_MAX_ZIP_BYTES", str(8 * 1024 * 1024 * 1024)))
MAX_ZIP_COMPRESSION_RATIO = 100  
MAX_ZIP_ENTRY_COUNT = 5000  
MAX_PDF_PAGES = 500  
IMAGE_EXTS_NO_OCR = IMAGE_EXTS  # kept for older callers; set only when vision is unavailable

DB_URL = os.environ.get("DATABASE_URL", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
# Comma-separated list, e.g. "a@example.com, b@example.com" — supports more than
# one admin account. ADMIN_EMAIL (singular) is still read as a fallback so
# existing single-admin deployments keep working without changing anything.
_raw_admin_emails = os.environ.get("ADMIN_EMAILS", "").strip()
if not _raw_admin_emails:
    _raw_admin_emails = os.environ.get("ADMIN_EMAIL", "").strip()
_seen_admin_emails = set()
ADMIN_EMAILS = tuple(
    e for e in (part.strip().lower() for part in _raw_admin_emails.split(","))
    if e and not (e in _seen_admin_emails or _seen_admin_emails.add(e))
)
if not ADMIN_EMAILS:
    raise RuntimeError(
        "No admin email is configured. Set ADMIN_EMAILS (comma-separated — "
        "one or more addresses) in Render's Environment tab to the email "
        "address(es) that should have admin access, then redeploy."
    )
logger.info("ADMIN_EMAILS loaded as %r", ADMIN_EMAILS)
# The first configured admin — used only where a single display/contact
# address is needed (e.g. the mailto link on Privacy/Terms). Never used for
# authorization; every access check below goes through ADMIN_EMAILS.
ADMIN_EMAIL = ADMIN_EMAILS[0]
MAX_DOCS_PER_STUDENT = int(os.environ.get("MAX_DOCS_PER_STUDENT", "20"))
# Beta capacity: once this many student accounts exist, registration closes
# and the sign-up page offers a waitlist instead. Raise it on Render
# (MAX_REGISTRATIONS) to let more people in; 0 means no cap.
MAX_REGISTRATIONS = int(os.environ.get("MAX_REGISTRATIONS", "1000"))
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
DEBUG_SHOW_RESET_LINKS = os.environ.get("DEBUG_SHOW_RESET_LINKS", "false").lower() == "true"

SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASS = os.environ.get("SMTP_PASS", "").strip()
FROM_EMAIL = os.environ.get("FROM_EMAIL", SMTP_USER or "noreply@mywink.ai").strip()
# Where students send feedback and problem reports; shown in the Terms,
# Privacy Policy and sign-up summary. Override on Render with SUPPORT_EMAIL.
SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "lhall@elp.rr.com").strip()
EMAIL_CONFIGURED = bool(SMTP_HOST and SMTP_USER and SMTP_PASS)
logger.info(
    "EMAIL_CONFIGURED=%s SMTP_HOST=%r SMTP_USER=%r SMTP_PORT=%r",
    EMAIL_CONFIGURED, SMTP_HOST, SMTP_USER, SMTP_PORT,
)
CRON_SECRET = os.environ.get("CRON_SECRET", "")

# Optional extra hardening for the SES bounce/complaint webhook — if set,
# incoming notifications are also checked against this specific SNS topic
# ARN, on top of the signature verification that always applies. Leave
# unset and the webhook still works, verified by signature alone.
SES_NOTIFICATION_TOPIC_ARN = os.environ.get("SES_NOTIFICATION_TOPIC_ARN", "").strip()

# Student-facing AI (chat, practice questions, study plans). Sonnet 5 is
# much more reliable than Haiku at following long, detailed assignment
# instructions. Override on Render with WINK_MODEL.
CHAT_MODEL = os.environ.get("WINK_MODEL", "claude-sonnet-5")
# Behind-the-scenes extraction (deadlines, grade weights, campus
# resources): structured and high-volume, so it stays on cheaper Haiku.
EXTRACTION_MODEL = os.environ.get("WINK_EXTRACTION_MODEL", "claude-haiku-4-5-20251001")
# The model's maximum output (~48,000 words), so no deliverable is ever
# cut off. Short answers still stop early on their own; this is only a
# ceiling. Override with WINK_CHAT_MAX_TOKENS if needed.
CHAT_MAX_TOKENS = int(os.environ.get("WINK_CHAT_MAX_TOKENS", "64000"))
MAX_DOC_CONTEXT_CHARS = 200000
MAX_GLOBAL_DOC_CONTEXT_CHARS = 20000
# A ceiling on the COMBINED size of student documents + global reference
# material + a temporarily attached file for one message. Each of the
# three is independently capped, but that alone doesn't bound their sum —
# this is deliberately below the sum of the three individual caps, so it
# actually constrains something: if the combined total would exceed it,
# global reference material and the temp attachment get trimmed first
# (least specific to the actual question), keeping the student's own
# uploaded documents intact, since that's the most directly relevant
# material.
MAX_TOTAL_CONTEXT_CHARS = 280000
DEADLINE_EXTRACTION_MAX_CHARS = 60000
MAX_TEMP_DOC_CHARS = 80000
# Used for "what's due today/this week" date-window comparisons (deadline
# reminders, upcoming-deadline queries). The database itself stores naive
# UTC timestamps throughout, but comparing against CURRENT_DATE without a
# timezone conversion uses the DB server's timezone (UTC on Render) — for
# hours each day, UTC's "today" is already tomorrow in Mountain Time, which
# can shift the reminder window by a day. Change this if WINK is ever used
# by students outside Mountain Time.
APP_TIMEZONE = os.environ.get("APP_TIMEZONE", "America/Denver")
MAX_CHAT_HISTORY_MESSAGES = 40
MAX_STORED_MESSAGES_PER_CONVERSATION = 400
WEB_SEARCH_MAX_USES = 5
# Hard cap on the student's NEW message only.
MAX_USER_MESSAGE_CHARS = 50000
# Older history is trimmed to fit these (never rejected): each earlier
# message is cut to MAX_HISTORY_MESSAGE_CHARS, and the oldest messages are
# dropped once the combined size passes MAX_CHAT_HISTORY_TOTAL_CHARS. Sized
# so a follow-up like "fix the Gantt chart" still sees the full report.
MAX_HISTORY_MESSAGE_CHARS = 100000
MAX_CHAT_HISTORY_TOTAL_CHARS = 120000


DB_POOL_MIN = int(os.environ.get("DB_POOL_MIN", "1"))
DB_POOL_MAX = int(os.environ.get("DB_POOL_MAX", "20"))

# Bounded pool for off-request background work (per-student deadline
# extraction after a document upload, global-document deadline fan-out).
# Deliberately NOT raw threading.Thread() per job: at low volume
# that's harmless, but at thousands of concurrent uploads it lets a burst
# create unbounded threads inside a single gunicorn worker process, each
# holding a DB connection from the (fixed-size) pool above — that's the
# failure mode this caps. Jobs beyond capacity queue rather than spawning
# more threads; each still runs eventually, just not all at once.
BG_EXECUTOR_MAX_WORKERS = int(os.environ.get("BG_EXECUTOR_MAX_WORKERS", "8"))

# How long a cached campus-resource lookup (Financial Aid, Counseling,
# Advising, etc. — see services/campus_resources.py) stays valid before
# it's treated as stale and re-fetched on the next refresh run. Contact
# info for these offices changes rarely, so this favors fewer live
# lookups over hour-to-hour freshness.
CAMPUS_RESOURCE_CACHE_MAX_AGE_DAYS = int(os.environ.get("CAMPUS_RESOURCE_CACHE_MAX_AGE_DAYS", "30"))

STATIC_CACHE_MAX_AGE_SECONDS = int(os.environ.get("STATIC_CACHE_MAX_AGE_SECONDS", str(60 * 60 * 24)))

RETRIEVAL_CHUNK_CHARS = 1000
RETRIEVAL_CHUNK_OVERLAP_CHARS = 150
RETRIEVAL_TOP_N_STUDENT_DOCS = 25
RETRIEVAL_TOP_N_GLOBAL_DOCS = 12
# Hard ceiling on how many chunk ROWS get_student_chunks()/get_global_chunks()
# will ever pull into Python for one retrieval-triggered message, regardless
# of how many chunks actually exist for that student/university. With the
# student document cap (20 docs) and per-document extraction cap
# (~60,000 chars), an unbounded pull could mean thousands of chunks and
# their embeddings loaded per question. When the question-aware keyword
# pre-filter narrows the candidate set below this, the cap never actually
# triggers; it's the backstop for when it doesn't (a very generic
# question, or no question at all).
RETRIEVAL_MAX_CANDIDATE_CHUNKS = 300

VOYAGE_API_KEY = os.environ.get("VOYAGE_API_KEY", "")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "voyage-4-lite")

CLASSIFICATIONS = ["Freshman", "Sophomore", "Junior", "Senior", "Graduate", "Faculty", "Other"]
MAJORS = [
    "Accounting", "Biology", "Business Administration", "Chemistry",
    "Civil Engineering", "Communication", "Computer Science",
    "Criminal Justice", "Economics", "Education", "Electrical Engineering",
    "English", "Environmental Science", "Finance", "History",
    "Industrial Engineering", "Information Systems", "Kinesiology",
    "Management", "Marketing", "Mathematics", "Mechanical Engineering",
    "Nursing", "Political Science", "Psychology", "Public Health",
    "Social Work", "Sociology", "Spanish", "Other"
]

PREFERRED_LANGUAGES = [
    "Arabic", "Chinese (Mandarin)", "English", "Filipino (Tagalog)", "French",
    "German", "Gujarati", "Haitian Creole", "Hindi", "Italian", "Japanese",
    "Korean", "Persian (Farsi)", "Polish", "Portuguese", "Punjabi", "Russian",
    "Somali", "Spanish", "Swahili", "Thai", "Turkish", "Ukrainian", "Urdu",
    "Vietnamese",
]

DOC_TYPES = ["syllabus", "course_calendar", "assignment_instructions", "notes", "slides", "handout", "assessment", "other"]

from .universities_list import UNIVERSITIES  # noqa: E402 — see that file for why this is separate

TERMS_VERSION = "2026-12-27"

PRACTICE_MATERIAL_MAX_CHARS = 30000
PRACTICE_ASSESSMENT_MAX_CHARS = 8000

FILE_SIGNATURES = {
    "pdf":  [b"%PDF-"],
    "docx": [b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"],
    "pptx": [b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"],
    "xlsx": [b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"],
    "png":  [b"\x89PNG\r\n\x1a\n"],
    "jpg":  [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "gif":  [b"GIF87a", b"GIF89a"],
    "bmp":  [b"BM"],
}

SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY environment variable is not set. Set it in Render's "
        "Environment tab (a long random string — e.g. `python -c \"import "
        "secrets; print(secrets.token_hex(32))\"`) and redeploy. Running "
        "without a fixed SECRET_KEY means every worker process generates "
        "its own random key, which can silently invalidate sessions/CSRF "
        "tokens depending on which worker handles a given request."
    )

# Blackboard sign-in (LTI 1.3). The Application ID is public, not a secret.
LTI_CLIENT_ID = os.environ.get("LTI_CLIENT_ID", "237298c2-f293-4718-8439-ff86dc76c8a0").strip()
LTI_BASE_URL = os.environ.get("LTI_BASE_URL", "https://mywink.ai").rstrip("/")
LTI_ISSUERS = ("https://blackboard.com", "https://developer.blackboard.com")
LTI_AUTH_URL = "https://developer.blackboard.com/api/v1/gateway/oidcauth"
LTI_JWKS_URL = f"https://developer.blackboard.com/api/v1/management/applications/{LTI_CLIENT_ID}/jwks.json"
# Schools you have turned on: the deployment ID(s) Blackboard shows their
# administrator, separated by commas. Set this on Render. Empty means none.
LTI_DEPLOYMENT_IDS = {d.strip() for d in os.environ.get("LTI_DEPLOYMENT_IDS", "").split(",") if d.strip()}

# Downloading every student conversation at once is off unless turned on.
ALLOW_FULL_EXPORT = os.environ.get("WINK_ALLOW_FULL_EXPORT", "") == "1"
