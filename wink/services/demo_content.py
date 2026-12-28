"""The fictional student's five courses for the demo.

Nothing here has a fixed year. Every demo visit builds the syllabi and due
dates for the latest semester that has started."""
from datetime import date, timedelta

SCHOOL = "Demo State University (a fictional school used for the WINK demo)"
WEEKS = 15


def _nth_monday(year, month, n):
    first = date(year, month, 1)
    return first + timedelta(days=(7 - first.weekday()) % 7 + 7 * (n - 1))


def current_term(today):
    """(name, first Monday) of the latest semester that has started. During a
    break the demo keeps the last semester's dates. Spring starts the third
    Monday of January and Fall the fourth Monday of August."""
    terms = []
    for year in (today.year - 1, today.year):
        terms.append((f"Spring {year}", _nth_monday(year, 1, 3)))
        terms.append((f"Fall {year}", _nth_monday(year, 8, 4)))
    # One time only: show Spring 2027 over the 2026 winter break, for demos
    # before classes start. Every later semester follows the rule above.
    if date(2026, 12, 27) <= today < _nth_monday(2027, 1, 3):
        return "Spring 2027", _nth_monday(2027, 1, 3)
    return [t for t in terms if t[1] <= today][-1]


def due_date(term, start, week, weekday):
    """weekday: 0 Monday to 6 Sunday. Skips spring break and Thanksgiving week."""
    break_after = 8 if term.startswith("Spring") else 13
    skipped = 1 if week > break_after else 0
    return start + timedelta(weeks=week - 1 + skipped, days=weekday)


# (week, weekday, title, category)
COURSES = [
    {"course": "UNIV 1301", "crn": "10196", "title": "First-Year Seminar", "instructor": "Dr. Jordan Rivera",
     "email": "jrivera@demostate.example", "meets": "MWF 12:30-1:20 p.m., Education Building 318",
     "about": "Builds study skills, teamwork and an entrepreneurial mindset around four themes: "
              "Identity, Agency, Belonging and Aspirations. AI tools are required; cite and verify their output.",
     "weights": [("Class Activities", 20), ("Group Project", 30), ("Reflections", 25), ("Campus Engagement", 25)],
     "work": [(1, 6, "Syllabus Quiz", "Class Activities"), (2, 4, "Strengths Assessment", "Class Activities"),
              (3, 6, "Project Plan and First Two Slides", "Group Project"), (5, 6, "Identity Reflection", "Reflections"),
              (6, 6, "Campus Engagement Activity", "Campus Engagement"), (7, 6, "Agency Slides", "Group Project"),
              (9, 4, "Meet with Peer Leader", "Campus Engagement"), (10, 6, "Belonging Reflection", "Reflections"),
              (12, 6, "Career Activity", "Class Activities"), (13, 6, "Final Group Video", "Group Project"),
              (15, 2, "Aspirations Essay", "Reflections")],
     "practice": ("Name one effective help-seeking strategy.", "Use office hours or tutoring early.",
                  "Seeking help before a crisis supports learning.")},
    {"course": "MATH 1324", "crn": "23456", "title": "Mathematics for Business", "instructor": "Dr. Priya Shah",
     "email": "pshah@demostate.example", "meets": "TR 9:00-10:20 a.m., Science Hall 112",
     "about": "Equations, functions, systems, matrices and the mathematics of finance.",
     "weights": [("Homework", 25), ("Quizzes", 15), ("Midterm Exams", 35), ("Final Exam", 25)],
     "work": [(2, 1, "Homework 1: Linear Equations", "Homework"), (3, 3, "Quiz 1", "Quizzes"),
              (4, 1, "Homework 2: Functions", "Homework"), (6, 3, "Midterm Exam 1", "Midterm Exams"),
              (7, 1, "Homework 3: Systems of Equations", "Homework"), (9, 3, "Quiz 2", "Quizzes"),
              (10, 1, "Homework 4: Matrices", "Homework"), (11, 3, "Midterm Exam 2", "Midterm Exams"),
              (13, 1, "Homework 5: Finance", "Homework"), (15, 3, "Final Exam", "Final Exam")],
     "practice": ("What is the slope-intercept form of a line?", "y = mx + b",
                  "m is the slope and b is the y-intercept.")},
    {"course": "HIST 1301", "crn": "34567", "title": "U.S. History to 1865", "instructor": "Dr. Marcus Bell",
     "email": "mbell@demostate.example", "meets": "MWF 10:30-11:20 a.m., Liberal Arts 204",
     "about": "Colonization, revolution, the early republic, expansion, slavery and the Civil War.",
     "weights": [("Reading Responses", 20), ("Source Analysis", 25), ("Midterm", 25), ("Final Project", 30)],
     "work": [(2, 4, "Reading Response 1", "Reading Responses"), (4, 4, "Reading Response 2", "Reading Responses"),
              (5, 2, "Primary Source Analysis", "Source Analysis"), (6, 4, "Reading Response 3", "Reading Responses"),
              (8, 2, "Midterm Exam", "Midterm"), (10, 4, "Reading Response 4", "Reading Responses"),
              (11, 4, "Final Project Proposal", "Final Project"), (13, 4, "Reading Response 5", "Reading Responses"),
              (15, 0, "Final Project", "Final Project")],
     "practice": ("What document declared the colonies independent?", "The Declaration of Independence",
                  "Adopted July 4, 1776.")},
    {"course": "BIOL 1305", "crn": "45678", "title": "General Biology", "instructor": "Dr. Elena Ortiz",
     "email": "eortiz@demostate.example", "meets": "TR 1:30-2:50 p.m., Life Sciences 101",
     "about": "Scientific method, cells, metabolism, DNA, genetics, evolution and ecology.",
     "weights": [("Lab Work", 20), ("Homework", 20), ("Quizzes", 20), ("Exams", 40)],
     "work": [(2, 3, "Lab Safety Quiz", "Quizzes"), (3, 1, "Cell Lab Worksheet", "Lab Work"),
              (4, 3, "Chapter 4 Quiz", "Quizzes"), (5, 4, "Homework: Membranes", "Homework"),
              (7, 3, "Exam 1", "Exams"), (8, 1, "Metabolism Lab Report", "Lab Work"),
              (10, 4, "Homework: DNA", "Homework"), (11, 1, "Genetics Lab Report", "Lab Work"),
              (12, 3, "Exam 2", "Exams"), (14, 3, "Ecology Quiz", "Quizzes"), (15, 4, "Final Exam", "Exams")],
     "practice": ("What organelle is the main site of ATP production?", "Mitochondrion",
                  "Cellular respiration produces most ATP there.")},
    {"course": "ENGL 1301", "crn": "56789", "title": "Rhetoric and Composition", "instructor": "Prof. Dana Kim",
     "email": "dkim@demostate.example", "meets": "TR 10:30-11:50 a.m., Humanities 215",
     "about": "Critical reading, argument, research and revision in academic writing.",
     "weights": [("Journals", 15), ("Essays", 45), ("Research Paper", 30), ("Participation", 10)],
     "work": [(1, 4, "Introductory Journal", "Journals"), (3, 4, "Essay 1: Personal Narrative Draft", "Essays"),
              (4, 4, "Essay 1: Final", "Essays"), (6, 1, "Peer Review Workshop", "Participation"),
              (7, 4, "Essay 2: Rhetorical Analysis", "Essays"), (9, 4, "Annotated Bibliography", "Research Paper"),
              (11, 2, "Research Paper Draft", "Research Paper"), (12, 4, "Essay 3: Argument", "Essays"),
              (14, 4, "Research Paper Final", "Research Paper"), (15, 1, "Reflection Journal", "Journals")],
     "practice": ("What are the three classic rhetorical appeals?", "Ethos, pathos and logos",
                  "Credibility, emotion and logic.")},
]

RESOURCES = """Campus Resources (Demo State University)
Academic Advising Center | advising@demostate.example | 555-0110 | Student Union 120 | Mon-Fri 8 a.m.-5 p.m.
Counseling Center | counseling@demostate.example | 555-0120 (24/7 crisis line) | Health Building 200
Accessibility Services | access@demostate.example | 555-0130 | Student Union 106
Tutoring and Writing Center | tutoring@demostate.example | 555-0140 | Library 2nd floor | Mon-Thu 9 a.m.-8 p.m.
Financial Aid Office | finaid@demostate.example | 555-0150 | Administration Building 101
Career Center | careers@demostate.example | 555-0160 | Student Union 220
Food Pantry | pantry@demostate.example | Student Union 015 | Tue and Thu 10 a.m.-2 p.m."""


def _long(day):
    return f"{day:%A, %B} {day.day}, {day.year}"


def syllabus(info, term, start):
    weights = "\n".join(f"{name} | {value}%" for name, value in info["weights"])
    schedule = "\n".join(f"Week {week} | {_long(due_date(term, start, week, weekday))} | {title} | {category}"
                         for week, weekday, title, category in info["work"])
    return f"""{info['course']}: {info['title']}
{SCHOOL}
{term} | CRN {info['crn']}
Instructor: {info['instructor']} | {info['email']}
Class meets: {info['meets']}
Classes begin {_long(start)}. {WEEKS} weeks of instruction.

Course Description
{info['about']}

Grading
{weights}
A 90-100 | B 80-89 | C 70-79 | D 60-69 | F below 60

Assignments and Due Dates (due by 11:59 p.m.)
{schedule}

Policies
Attend every class. Ask for extensions before the due date. Academic integrity rules apply.

{RESOURCES}"""


def build(today):
    term, start = current_term(today)
    tag = term.replace(" ", "")
    courses = []
    for info in COURSES:
        courses.append({**info,
                        "filename": f"{info['course'].replace(' ', '')}_Syllabus_{tag}.txt",
                        "content": syllabus(info, term, start),
                        "due": [(title, due_date(term, start, week, weekday))
                                for week, weekday, title, _ in info["work"]]})
    return {"term": term, "start": start, "courses": courses}
