"""Made-up students for a separate buyer demo copy of WINK.

Runs at startup only when WINK_SAMPLE_DATA=1, and only on a database with no
real students, so it can never mix made-up records into a live site.

Each student takes five classes that fit their major, with syllabi, due dates,
grade weights, practice questions and a past semester. Set
WINK_SAMPLE_PASSWORD (10+ characters) to be able to sign in as any of them.
"""
import json
import os
import random
import secrets
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

from .. import config
from ..errors import log_error
from ..extensions import db_cursor
from ..timeutil import utcnow_naive
from .demo_content import COURSES as DEMO_COURSES, current_term, due_date, syllabus
from .school_profile import DEMO_SCHOOL

DOMAIN = "@sample.example.com"  # reserved domain, so no email can reach anyone
VERSION = "sample2"

STUDENTS = [
    ("Maya", "Ortiz", "Biology"), ("Jordan", "Reed", "Computer Science"),
    ("Ana", "Lucero", "Nursing"), ("Devin", "Brooks", "Business"),
    ("Priya", "Nair", "Psychology"), ("Marcus", "Hill", "Mechanical Engineering"),
    ("Sofia", "Delgado", "Education"), ("Ethan", "Park", "Undeclared"),
    ("Jasmine", "Cole", "Criminal Justice"), ("Luis", "Herrera", "Accounting"),
    ("Chloe", "Bennett", "Communication"), ("Omar", "Farah", "Electrical Engineering"),
]

def _course(course, title, instructor, meets, about, weights, work, practice):
    """work is (week, title, category number); dates fall on the class's own weekday."""
    number = int("".join(filter(str.isdigit, course)))
    weekday = number % 5
    last = instructor.split()[-1].lower()
    return {"course": course, "crn": str(20000 + number + len(title)), "title": title,
            "instructor": instructor, "email": f"{last}@demostate.example", "meets": meets,
            "about": about, "weights": weights,
            "work": [(week, weekday, name, weights[kind][0]) for week, name, kind in work],
            "practice": practice}


CATALOG = {c["course"]: c for c in DEMO_COURSES}
CATALOG.update({c["course"]: c for c in [
    _course("CHEM 1311", "General Chemistry", "Dr. Alan Reyes", "MWF 9:30-10:20 a.m., Science Hall 204",
            "Atoms, bonding, reactions, stoichiometry and gases.",
            [("Homework", 25), ("Quizzes", 15), ("Exams", 60)],
            [(2, "Unit Conversion Homework", 0), (3, "Atomic Structure Quiz", 1), (5, "Exam 1", 2),
             (7, "Stoichiometry Homework", 0), (9, "Bonding Quiz", 1), (11, "Exam 2", 2), (15, "Final Exam", 2)],
            ("How many particles are in one mole?", "About 6.022 x 10^23", "This is Avogadro's number.")),
    _course("MATH 1314", "College Algebra", "Dr. Nina Patel", "TR 8:00-9:20 a.m., Science Hall 110",
            "Equations, functions, polynomials, exponentials and logarithms.",
            [("Homework", 30), ("Quizzes", 20), ("Exams", 50)],
            [(2, "Homework 1: Equations", 0), (3, "Quiz 1", 1), (6, "Exam 1", 2),
             (8, "Homework 2: Polynomials", 0), (10, "Quiz 2", 1), (12, "Exam 2", 2), (15, "Final Exam", 2)],
            ("Factor x^2 - 9.", "(x - 3)(x + 3)", "It is a difference of squares.")),
    _course("MATH 2413", "Calculus I", "Dr. Samuel Okafor", "MWF 8:30-9:20 a.m., Math Building 201",
            "Limits, derivatives, applications and an introduction to integrals.",
            [("Homework", 20), ("Quizzes", 20), ("Exams", 60)],
            [(2, "Limits Homework", 0), (4, "Quiz 1", 1), (6, "Exam 1", 2), (8, "Derivatives Homework", 0),
             (10, "Quiz 2", 1), (12, "Exam 2", 2), (15, "Final Exam", 2)],
            ("What is the derivative of x^2?", "2x", "Use the power rule.")),
    _course("COSC 1336", "Programming Fundamentals", "Prof. Grace Lin", "TR 3:00-4:20 p.m., Computer Science 105",
            "Variables, decisions, loops, functions and lists in Python.",
            [("Labs", 30), ("Programs", 30), ("Exams", 40)],
            [(2, "Lab 1: Variables", 0), (4, "Program 1: Grade Calculator", 1), (6, "Lab 2: Loops", 0),
             (8, "Midterm Exam", 2), (10, "Program 2: Text Game", 1), (12, "Lab 3: Lists", 0), (15, "Final Exam", 2)],
            ("What does a for loop do?", "Repeats code for each item", "It steps through a sequence.")),
    _course("ENGR 1301", "Introduction to Engineering", "Dr. Victor Salas", "MWF 1:30-2:20 p.m., Engineering 120",
            "Design process, teamwork, measurement and engineering ethics.",
            [("Assignments", 30), ("Design Project", 40), ("Exams", 30)],
            [(2, "Career Path Assignment", 0), (4, "Design Problem Statement", 1), (6, "Midterm Exam", 2),
             (9, "Prototype Review", 1), (11, "Ethics Case Study", 0), (14, "Design Presentation", 1)],
            ("What is the first step of the design process?", "Define the problem",
             "A clear problem guides every later choice.")),
    _course("PSYC 2301", "General Psychology", "Dr. Renee Carter", "TR 12:00-1:20 p.m., Social Sciences 210",
            "Research methods, the brain, learning, memory and behavior.",
            [("Quizzes", 25), ("Reflection Papers", 25), ("Exams", 50)],
            [(2, "Research Methods Quiz", 0), (4, "Reflection Paper 1", 1), (6, "Exam 1", 2),
             (9, "Memory Quiz", 0), (11, "Reflection Paper 2", 1), (13, "Exam 2", 2), (15, "Final Exam", 2)],
            ("What is classical conditioning?", "Learning by pairing two stimuli", "Pavlov's dogs are the example.")),
    _course("SOCI 1301", "Introduction to Sociology", "Dr. Omar Haddad", "MWF 11:30 a.m.-12:20 p.m., Social Sciences 115",
            "Culture, groups, inequality and social institutions.",
            [("Discussion Posts", 20), ("Field Observation", 30), ("Exams", 50)],
            [(2, "Discussion Post 1", 0), (4, "Observation Plan", 1), (7, "Midterm Exam", 2),
             (9, "Discussion Post 2", 0), (12, "Field Observation Report", 1), (15, "Final Exam", 2)],
            ("What is a social norm?", "A shared rule for behavior", "Groups expect members to follow it.")),
    _course("NURS 1301", "Introduction to Nursing", "Prof. Linda Morales", "TR 8:30-9:50 a.m., Health Building 130",
            "Nursing roles, patient safety, communication and medical terms.",
            [("Terminology Quizzes", 30), ("Reflections", 30), ("Exams", 40)],
            [(2, "Medical Terms Quiz 1", 0), (4, "Why Nursing Reflection", 1), (6, "Patient Safety Exam", 2),
             (8, "Medical Terms Quiz 2", 0), (11, "Observation Reflection", 1), (15, "Final Exam", 2)],
            ("What is the simplest way to prevent infection?", "Hand hygiene", "It breaks the chain of spread.")),
    _course("ACCT 2301", "Financial Accounting", "Dr. Helen Cho", "MWF 2:30-3:20 p.m., Business 210",
            "The accounting equation, journal entries and financial statements.",
            [("Homework", 25), ("Quizzes", 15), ("Exams", 60)],
            [(2, "Accounting Equation Homework", 0), (4, "Journal Entry Quiz", 1), (6, "Exam 1", 2),
             (9, "Income Statement Homework", 0), (11, "Exam 2", 2), (13, "Balance Sheet Quiz", 1),
             (15, "Final Exam", 2)],
            ("State the accounting equation.", "Assets = Liabilities + Equity", "Both sides must balance.")),
    _course("ECON 2301", "Macroeconomics", "Dr. Peter Novak", "TR 4:30-5:50 p.m., Business 115",
            "Markets, output, inflation, unemployment and policy.",
            [("Problem Sets", 30), ("Current Events Brief", 20), ("Exams", 50)],
            [(2, "Problem Set 1", 0), (5, "Current Events Brief", 1), (7, "Midterm Exam", 2),
             (9, "Problem Set 2", 0), (12, "Problem Set 3", 0), (15, "Final Exam", 2)],
            ("What is inflation?", "A general rise in prices", "Each dollar buys less.")),
    _course("COMM 1302", "Public Speaking", "Prof. Aisha Grant", "MWF 3:30-4:20 p.m., Humanities 108",
            "Planning, organizing and delivering speeches.",
            [("Speeches", 60), ("Outlines", 25), ("Participation", 15)],
            [(2, "Introduction Speech", 0), (4, "Informative Outline", 1), (6, "Informative Speech", 0),
             (9, "Persuasive Outline", 1), (11, "Persuasive Speech", 0), (13, "Peer Feedback", 2),
             (15, "Final Speech", 0)],
            ("What goes in a speech introduction?", "An attention getter and a preview",
             "Listeners need both.")),
    _course("EDUC 1301", "Introduction to Teaching", "Dr. Carmen Ruiz", "TR 2:00-3:20 p.m., Education Building 210",
            "Teaching as a career, how students learn and classroom practice.",
            [("Reflections", 30), ("Classroom Observation", 30), ("Lesson Plan", 40)],
            [(2, "Teaching Philosophy Draft", 0), (5, "Observation Log 1", 1), (7, "Learning Styles Reflection", 0),
             (10, "Observation Log 2", 1), (12, "Lesson Plan Draft", 2), (15, "Final Lesson Plan", 2)],
            ("What is a learning objective?", "What students should be able to do",
             "It guides the lesson and the assessment.")),
    _course("CRIJ 1301", "Introduction to Criminal Justice", "Prof. Ray Dalton", "MWF 9:30-10:20 a.m., Liberal Arts 310",
            "Police, courts and corrections in the United States.",
            [("Case Briefs", 30), ("Quizzes", 20), ("Exams", 50)],
            [(2, "Quiz 1", 1), (4, "Case Brief 1", 0), (7, "Midterm Exam", 2), (9, "Case Brief 2", 0),
             (12, "Quiz 2", 1), (15, "Final Exam", 2)],
            ("Name the three parts of the justice system.", "Police, courts and corrections",
             "Cases move through them in turn.")),
    _course("POLS 2305", "American Government", "Dr. Kate Sullivan", "TR 11:00 a.m.-12:20 p.m., Liberal Arts 118",
            "The Constitution, Congress, the presidency, courts and civic life.",
            [("Quizzes", 20), ("Policy Paper", 30), ("Exams", 50)],
            [(2, "Constitution Quiz", 0), (5, "Policy Topic Proposal", 1), (7, "Midterm Exam", 2),
             (10, "Congress Quiz", 0), (12, "Policy Paper", 1), (15, "Final Exam", 2)],
            ("How many branches does the federal government have?", "Three",
             "Legislative, executive and judicial.")),
]})

# Every first-year student takes the seminar; the rest follows the major.
SCHEDULES = {
    "Maya": ["UNIV 1301", "BIOL 1305", "CHEM 1311", "MATH 1314", "ENGL 1301"],
    "Jordan": ["UNIV 1301", "COSC 1336", "MATH 2413", "ENGL 1301", "POLS 2305"],
    "Ana": ["UNIV 1301", "NURS 1301", "BIOL 1305", "PSYC 2301", "ENGL 1301"],
    "Devin": ["UNIV 1301", "ACCT 2301", "MATH 1324", "ECON 2301", "COMM 1302"],
    "Priya": ["UNIV 1301", "PSYC 2301", "SOCI 1301", "HIST 1301", "ENGL 1301"],
    "Marcus": ["UNIV 1301", "ENGR 1301", "MATH 2413", "CHEM 1311", "HIST 1301"],
    "Sofia": ["UNIV 1301", "EDUC 1301", "PSYC 2301", "ENGL 1301", "HIST 1301"],
    "Ethan": ["UNIV 1301", "SOCI 1301", "COMM 1302", "MATH 1314", "POLS 2305"],
    "Jasmine": ["UNIV 1301", "CRIJ 1301", "SOCI 1301", "POLS 2305", "ENGL 1301"],
    "Luis": ["UNIV 1301", "ACCT 2301", "ECON 2301", "MATH 1324", "HIST 1301"],
    "Chloe": ["UNIV 1301", "COMM 1302", "ENGL 1301", "POLS 2305", "PSYC 2301"],
    "Omar": ["UNIV 1301", "ENGR 1301", "MATH 2413", "COSC 1336", "ENGL 1301"],
}

PAGES = ["dashboard", "chat", "documents", "calendar", "practice", "grades", "progress"]


def seed_sample_data():
    """Returns the number of made-up students added (0 if nothing was done)."""
    try:
        with db_cursor(commit=True) as cur:
            # Several web workers start at once; only one may do this.
            cur.execute("SELECT pg_advisory_xact_lock(727201)")
            cur.execute("""SELECT COUNT(*) AS n FROM students
                           WHERE is_admin IS NOT TRUE AND is_demo IS NOT TRUE
                             AND email NOT LIKE %s""", ("%" + DOMAIN,))
            if cur.fetchone()["n"]:
                return 0
            password = os.environ.get("WINK_SAMPLE_PASSWORD", "").strip()
            usable = len(password) >= 10
            password_hash = generate_password_hash(password if usable else secrets.token_hex(32))
            cur.execute("SELECT id FROM students WHERE email LIKE %s", ("%" + DOMAIN,))
            existing = [row["id"] for row in cur.fetchall()]
            if existing:
                # Replace students left by an earlier version of this file.
                cur.execute("SELECT 1 FROM documents WHERE student_id = ANY(%s) AND filename LIKE %s LIMIT 1",
                            (existing, VERSION + "%"))
                if cur.fetchone():
                    cur.execute("UPDATE students SET password_hash=%s WHERE id = ANY(%s)",
                                (password_hash, existing))
                    return 0
                for table in ("events", "document_chunks"):  # no foreign key
                    cur.execute(f"DELETE FROM {table} WHERE student_id = ANY(%s)", (existing,))
                cur.execute("DELETE FROM students WHERE id = ANY(%s)", (existing,))
            rng = random.Random(7)
            for first, last, major in STUDENTS:
                _add_student(cur, rng, password_hash, first, last, major)
            return len(STUDENTS)
    except Exception as e:
        log_error("services.sample_data.seed", e)
        return 0


def _add_classes(cur, rng, sid, courses):
    today = date.today()
    term, start = current_term(today)
    tag = term.replace(" ", "")
    folder = os.path.join(config.UPLOAD_FOLDER, str(sid))
    os.makedirs(folder, exist_ok=True)
    first_due = []
    for course in courses:
        info = CATALOG[course]
        content = syllabus(info, term, start)
        name = f"{course.replace(' ', '')}_Syllabus_{tag}.txt"
        stored = f"{VERSION}_{sid}_{name}"
        cur.execute("""INSERT INTO documents(student_id, filename, orig_name, course, crn, size_bytes,
                           content, university, doc_type)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'syllabus') RETURNING id""",
                    (sid, stored, name, course, info["crn"], len(content.encode()), content,
                     DEMO_SCHOOL.title()))
        doc_id = cur.fetchone()["id"]
        with open(os.path.join(folder, stored), "w", encoding="utf-8") as f:
            f.write(content)
        for number, (week, weekday, title, _) in enumerate(info["work"]):
            due = due_date(term, start, week, weekday)
            if number == 0:
                first_due.append((due, f"{course} {title}"))
            done = due < today
            cur.execute("""INSERT INTO deadlines(student_id, document_id, course, title, due_date, status,
                               source_snippet, completed, completed_at)
                           VALUES(%s,%s,%s,%s,%s,'confirmed',%s,%s,%s)""",
                        (sid, doc_id, course, title, due, name, done,
                         datetime.combine(due, datetime.min.time()) if done else None))
        for order, (category, weight) in enumerate(info["weights"]):
            cur.execute("""INSERT INTO grading_weights(student_id, course, category, weight, sort_order)
                           VALUES(%s,%s,%s,%s,%s)""", (sid, course, category, weight, order))
        question, answer, why = info["practice"]
        cur.execute("""INSERT INTO practice_questions(student_id, course, question, answer, explanation,
                           interval_days, correct_streak, next_review_date, last_attempted_at)
                       VALUES(%s,%s,%s,%s,%s,2,1,%s,NOW())""",
                    (sid, course, question, answer, why, today + timedelta(days=2)))

    for days, title in ((1, "Meet with academic advisor"), (3, "Buy or rent textbooks")):
        cur.execute("""INSERT INTO deadlines(student_id, course, title, due_date, status, is_personal, color)
                       VALUES(%s,'Personal',%s,%s,'confirmed',TRUE,'#8B5CF6')""",
                    (sid, title, today + timedelta(days=days)))
    _add_past_semester(cur, rng, sid, courses, term)
    soonest = " and ".join(label for _, label in sorted(first_due)[:2])
    messages = [{"role": "user", "content": "What should I focus on first?"},
                {"role": "assistant", "content": f"In {term}, start with {soonest}."}]
    cur.execute("INSERT INTO conversations(student_id, title, messages) VALUES(%s,'Planning my week',%s)",
                (sid, json.dumps(messages)))


def _add_past_semester(cur, rng, sid, current, term):
    season, year = term.split()
    year = int(year)
    label, ended = ((f"Fall {year - 1}", datetime(year - 1, 12, 15)) if season == "Spring"
                    else (f"Spring {year}", datetime(year, 5, 15)))
    ended = min(ended, utcnow_naive())
    past = rng.sample(sorted(set(CATALOG) - set(current)), 4)
    done = on_time = 0
    for course in past:
        for number, (_, _, title, _) in enumerate(CATALOG[course]["work"]):
            due = ended - timedelta(days=80 - number * 10)
            late = rng.random() < 0.15
            done += 1
            on_time += not late
            cur.execute("""INSERT INTO deadlines(student_id, course, title, due_date, status, completed,
                               completed_at, closed)
                           VALUES(%s,%s,%s,%s,'confirmed',TRUE,%s,TRUE)""",
                        (sid, course, title, due.date(), due + timedelta(days=2 if late else -1)))
    cur.execute("""INSERT INTO semester_history(student_id, label, courses, completed, on_time, missed,
                       missed_by_course, questions, active_days, practiced, ended_at)
                   VALUES(%s,%s,%s,%s,%s,0,'{}',%s,%s,%s,%s)""",
                (sid, label, ", ".join(sorted(past)), done, on_time, rng.randint(30, 90),
                 rng.randint(25, 60), rng.randint(5, 20), ended))


def _add_student(cur, rng, password_hash, first, last, major):
    now = utcnow_naive()
    joined = now - timedelta(days=rng.randint(20, 40))
    cur.execute("""INSERT INTO students(email, password_hash, first_name, last_name, classification,
                       major, university, created_at, email_verified, terms_accepted_at, terms_version, first_generation)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s,%s) RETURNING id""",
                (f"{first}.{last}{DOMAIN}".lower(), password_hash, first, last, "Freshman", major,
                 DEMO_SCHOOL.title(), joined, joined, config.TERMS_VERSION, rng.random() < 0.5))
    sid = cur.fetchone()["id"]

    def event(kind, at, payload=None):
        cur.execute("INSERT INTO events(student_id, event_type, payload, created_at) VALUES(%s,%s,%s,%s)",
                    (sid, kind, json.dumps(payload or {}), at))

    event("account_created", joined)
    courses = SCHEDULES[first]
    _add_classes(cur, rng, sid, courses)
    for course in courses:
        event("file_uploaded", joined, {"course": course})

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
    question, answer, why = CATALOG[course]["practice"]
    answer = f"{answer}. {why}"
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
