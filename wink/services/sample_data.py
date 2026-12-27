"""Made-up students for a separate buyer demo copy of WINK.

Runs at startup only when WINK_SAMPLE_DATA=1, and only on a database with no
real students, so it can never mix made-up records into a live site.
"""
import json
import random
import secrets
from datetime import timedelta

from werkzeug.security import generate_password_hash

from .. import config
from ..errors import log_error
from ..extensions import db_cursor
from ..timeutil import utcnow_naive
from .school_profile import DEMO_SCHOOL

DOMAIN = "@sample.example.com"  # reserved domain, so no email can reach anyone

STUDENTS = [
    ("Maya", "Ortiz", "Biology"), ("Jordan", "Reed", "Computer Science"),
    ("Ana", "Lucero", "Nursing"), ("Devin", "Brooks", "Business"),
    ("Priya", "Nair", "Psychology"), ("Marcus", "Hill", "Mechanical Engineering"),
    ("Sofia", "Delgado", "Education"), ("Ethan", "Park", "Undeclared"),
    ("Jasmine", "Cole", "Criminal Justice"), ("Luis", "Herrera", "Accounting"),
    ("Chloe", "Bennett", "Communication"), ("Omar", "Farah", "Electrical Engineering"),
]

COURSES = {
    "UNIV 1301": [("When is my group video project due?",
                   "Your group video project is due in about two weeks. Start by agreeing on roles this week."),
                  ("How can I manage my time better this week?",
                   "Start with your two closest deadlines. Which one feels hardest to begin?")],
    "ENGL 1301": [("Can you help me narrow my essay topic?",
                   "Happy to. What part of the topic do you care most about, and who is your reader?"),
                  ("How do I cite a website in MLA?",
                   "Give the author, page title, site name, date and URL. Try one and I will check it.")],
    "HIST 1301": [("Quiz me on the causes of the American Revolution.",
                   "First question: why did colonists object to the Stamp Act?")],
    "MATH 1314": [("I keep getting factoring problems wrong. Why?",
                   "Show me one you tried and we will find the step where it changed.")],
}

PAGES = ["dashboard", "chat", "documents", "calendar", "practice", "grades", "progress"]


def seed_sample_data():
    """Returns the number of made-up students added (0 if nothing was done)."""
    try:
        with db_cursor(commit=True) as cur:
            # Several web workers start at once; only one may do this.
            cur.execute("SELECT pg_advisory_xact_lock(727201)")
            cur.execute("""SELECT COUNT(*) AS n FROM students
                           WHERE is_admin IS NOT TRUE AND is_demo IS NOT TRUE""")
            if cur.fetchone()["n"]:
                return 0
            rng = random.Random(7)
            unusable = generate_password_hash(secrets.token_hex(32))
            for first, last, major in STUDENTS:
                _add_student(cur, rng, unusable, first, last, major)
            return len(STUDENTS)
    except Exception as e:
        log_error("services.sample_data.seed", e)
        return 0


def _add_student(cur, rng, password_hash, first, last, major):
    now = utcnow_naive()
    joined = now - timedelta(days=rng.randint(20, 40))
    cur.execute("""INSERT INTO students(email, password_hash, first_name, last_name, classification,
                       major, university, created_at, email_verified, terms_accepted_at, first_generation)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s) RETURNING id""",
                (f"{first}.{last}{DOMAIN}".lower(), password_hash, first, last, "Freshman", major,
                 DEMO_SCHOOL.title(), joined, joined, rng.random() < 0.5))
    sid = cur.fetchone()["id"]

    def event(kind, at, payload=None):
        cur.execute("INSERT INTO events(student_id, event_type, payload, created_at) VALUES(%s,%s,%s,%s)",
                    (sid, kind, json.dumps(payload or {}), at))

    event("account_created", joined)
    courses = rng.sample(sorted(COURSES), rng.randint(2, 4))
    for course in courses:
        name = f"{course.replace(' ', '_')}_syllabus.pdf"
        cur.execute("""INSERT INTO documents(student_id, filename, orig_name, course, size_bytes,
                           content, uploaded_at, university, doc_type)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'syllabus') RETURNING id""",
                    (sid, f"sample_{sid}_{name}", name, course, rng.randint(80_000, 400_000),
                     f"Sample syllabus for {course}. All content is made up.", joined, DEMO_SCHOOL.title()))
        doc_id = cur.fetchone()["id"]
        event("file_uploaded", joined, {"course": course})
        for title, offset in (("Reading quiz", -12), ("Short assignment", -4),
                              ("Essay or problem set", 6), ("Exam", 18)):
            due = (now + timedelta(days=offset + rng.randint(-2, 2))).date()
            done = offset < 0 and rng.random() < 0.8
            cur.execute("""INSERT INTO deadlines(student_id, document_id, course, title, due_date,
                               status, completed, completed_at)
                           VALUES(%s,%s,%s,%s,%s,'confirmed',%s,%s)""",
                        (sid, doc_id, course, title, due, done,
                         now - timedelta(days=-offset + 1) if done else None))

    visits = sorted(now - timedelta(days=rng.randint(0, 18), hours=rng.randint(1, 12))
                    for _ in range(rng.randint(3, 9)))
    for number, start in enumerate(visits):
        event("login", start)
        at = start
        for page in ["dashboard", "chat"] + rng.sample(PAGES[2:], rng.randint(0, 2)):
            seconds = rng.randint(40, 420)
            event("page_view", at, {"page": page})
            cur.execute("""INSERT INTO active_time(student_id, visit, page, started_at, last_at, seconds)
                           VALUES(%s,%s,%s,%s,%s,%s)""",
                        (sid, f"sample-{number}-{page}", page, at, at + timedelta(seconds=seconds), seconds))
            if page == "chat":
                _add_question(cur, rng, sid, rng.choice(courses), at + timedelta(seconds=20), event)
            at += timedelta(seconds=seconds + 5)


def _add_question(cur, rng, sid, course, at, event):
    question, answer = rng.choice(COURSES[course])
    messages = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
    cur.execute("""INSERT INTO conversations(student_id, title, messages, created_at, updated_at)
                   VALUES(%s,%s,%s,%s,%s) RETURNING id""",
                (sid, question[:60], json.dumps(messages), at, at))
    conversation = cur.fetchone()["id"]
    cur.execute("""INSERT INTO answer_logs(student_id, conversation_id, message_index, question,
                       answer_text, model, retrieval_backend, chunk_count, latency_ms, created_at)
                   VALUES(%s,%s,1,%s,%s,%s,'keyword',%s,%s,%s)""",
                (sid, conversation, question, answer, config.CHAT_MODEL,
                 rng.randint(1, 4), rng.randint(1800, 6000), at))
    cur.execute("""INSERT INTO token_usage(student_id, call_type, model, input_tokens, output_tokens, created_at)
                   VALUES(%s,'chat',%s,%s,%s,%s)""",
                (sid, config.CHAT_MODEL, rng.randint(2500, 9000), rng.randint(150, 700), at))
    event("question_asked", at, {"q": question})
