import json
import secrets
import os
from datetime import date, datetime, timedelta

from flask import Blueprint, redirect, session, url_for
from werkzeug.security import generate_password_hash

from .. import config
from ..extensions import csrf, db_cursor
from ..security import rate_limited
from ..services.cron import cron_job
from ..timeutil import utcnow_naive
from ..services.demo import delete_unused_expired_demos, end_demo_session
from ..services.demo_content import build

bp = Blueprint("demo", __name__)
DEMO_TTL_HOURS = 1


def _purge_expired(cur):
    """Ends expired demo sessions WITHOUT deleting anything -- see
    services/demo.py's end_demo_session for why. is_active=FALSE is what
    actually stops this from re-matching on the next run (demo_expires_at
    alone would just keep re-selecting the same rows forever) and also
    removes it from 'Active Right Now' in the demo usage stats. Returns
    the number of sessions actually ended, so callers don't need (and
    can't get out of sync with) a separate count query -- see
    purge_expired_demos_cron's history for what happens when the two
    counts disagree."""
    cur.execute("SELECT id FROM students WHERE is_demo=TRUE AND is_active=TRUE AND demo_expires_at < NOW()")
    expired = [r["id"] for r in cur.fetchall()]
    for sid in expired:
        end_demo_session(cur, sid, "expired")
    # Also clears out older expired demos that never used the AI (ones
    # that ended before this rule existed, or via logout).
    delete_unused_expired_demos(cur)
    return len(expired)


def delete_demo_student(student_id, reason="logout"):
    """Historically hard-deleted the demo account on logout/replacement.
    Now just ends the session the same non-destructive way expiry does
    (services/demo.py's end_demo_session) -- nothing is deleted, so the
    demo's statistics and full conversation history stay available in
    Analytics."""
    if not student_id or not config.DB_URL:
        return
    with db_cursor(commit=True) as cur:
        end_demo_session(cur, student_id, reason)


def _seed_past_semester(cur, sid, term, today):
    """A made-up previous semester, so the demo shows how My History builds up."""
    year = int(term.split()[1])
    if term.startswith("Spring"):
        past, ended = build(date(year - 1, 12, 1)), datetime(year - 1, 12, 15)
    else:
        past, ended = build(date(year, 5, 1)), datetime(year, 5, 15)
    ended = min(ended, datetime.combine(today, datetime.min.time()))
    # Different classes from this semester's.
    names = {"UNIV 1301": "PSYC 1301", "ENGL 1301": "COMM 1302", "MATH 1324": "MATH 1314",
             "HIST 1301": "POLS 2305", "BIOL 1305": "GEOL 1313"}
    for info in past["courses"]:
        info["course"] = names.get(info["course"], info["course"])
    done = on_time = number = 0
    missed = {}
    for info in past["courses"]:
        for title, due in info["due"]:
            number += 1
            if number % 13 == 0:  # a few were missed, as in real life
                missed[info["course"]] = missed.get(info["course"], 0) + 1
                continue
            late = number % 9 == 0
            done += 1
            on_time += not late
            finished = datetime.combine(due + timedelta(days=2 if late else -1), datetime.min.time().replace(hour=18))
            cur.execute("""INSERT INTO deadlines(student_id,course,title,due_date,status,completed,completed_at,closed)
                           VALUES(%s,%s,%s,%s,'confirmed',TRUE,%s,TRUE)""",
                        (sid, info["course"], title, due, finished))
    cur.execute("""INSERT INTO semester_history(student_id,label,courses,completed,on_time,missed,missed_by_course,
                       questions,active_days,practiced,ended_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,86,54,12,%s)""",
                (sid, past["term"], ", ".join(sorted(c["course"] for c in past["courses"])), done, on_time,
                 sum(missed.values()), json.dumps(missed), ended))


def _seed_demo(cur, sid):
    today = date.today()
    data = build(today)
    completed_ids = []
    demo_dir = os.path.join(config.UPLOAD_FOLDER, str(sid))
    os.makedirs(demo_dir, exist_ok=True)
    for info in data["courses"]:
        course, name, content = info["course"], info["filename"], info["content"]
        cur.execute("""INSERT INTO documents(student_id,filename,orig_name,course,crn,size_bytes,content,doc_type)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,'syllabus') RETURNING id""",
                    (sid, f"demo_{sid}_{name}", name, course, info["crn"], len(content.encode()), content))
        doc_id = cur.fetchone()["id"]
        with open(os.path.join(demo_dir, f"demo_{sid}_{name}"), "w", encoding="utf-8") as f:
            f.write(content)
        # Dates come from the same list as the syllabus text, so no AI call
        # is needed to extract them.
        for title, due in info["due"]:
            done = due < today
            cur.execute("""INSERT INTO deadlines(student_id,document_id,course,title,due_date,status,source_snippet,completed,completed_at)
                           VALUES(%s,%s,%s,%s,%s,'confirmed',%s,%s,%s) RETURNING id""",
                        (sid, doc_id, course, title, due, name, done,
                         datetime.combine(due - timedelta(days=1), datetime.min.time().replace(hour=18)) if done else None))
            did = cur.fetchone()["id"]
            if done:
                completed_ids.append((did, due))
        for i, (category, weight) in enumerate(info["weights"]):
            cur.execute("INSERT INTO grading_weights(student_id,course,category,weight,sort_order) VALUES(%s,%s,%s,%s,%s)",
                        (sid, course, category, weight, i))
        question, answer, why = info["practice"]
        cur.execute("""INSERT INTO practice_questions(student_id,course,question,answer,explanation,interval_days,correct_streak,next_review_date,last_attempted_at)
                       VALUES(%s,%s,%s,%s,%s,2,1,%s,NOW()-INTERVAL '2 days')""",
                    (sid, course, question, answer, why, today + timedelta(days=2)))

    _seed_past_semester(cur, sid, data["term"], today)

    # Personal to-dos are dated from today, so the week is never empty,
    # even during a break.
    for days, title in ((1, "Meet with academic advisor"), (3, "Buy or rent textbooks"),
                        (5, "Visit the Tutoring and Writing Center")):
        cur.execute("""INSERT INTO deadlines(student_id,course,title,due_date,status,is_personal,color)
                       VALUES(%s,'Personal',%s,%s,'confirmed',TRUE,'#8B5CF6')""",
                    (sid, title, today + timedelta(days=days)))

    # Every event below is fabricated backstory (backdated up to 7 weeks
    # before this account even existed) purely so a brand-new demo visitor
    # immediately sees a populated dashboard/progress chart instead of an
    # empty one. It is NOT something the visitor did. Each payload carries
    # "seeded": True so admin-facing analytics (real questions asked, real
    # pages visited/time spent) can tell it apart from the visitor's actual
    # activity -- without that flag, these ~24 fake "questions" and ~48
    # fake "page views" per demo session silently swamped the real counts
    # (a visitor who asked exactly 1 real question showed up as having
    # asked 25).
    event_rows=[]
    for weeks_ago in range(7,-1,-1):
        base=utcnow_naive()-timedelta(weeks=weeks_ago)
        for dayoff in (0,2,4):
            at=base+timedelta(days=dayoff)
            event_rows.extend([
                ("page_view",{"page":"dashboard","seeded":True},at),
                ("page_view",{"page":"calendar","seeded":True},at+timedelta(minutes=2)),
                ("question_asked",{"question":"Sample demo academic question","seeded":True},at+timedelta(minutes=5)),
            ])
        if weeks_ago < 5:
            event_rows.append(("practice_attempt",{"course":"MATH 1324","correct":True,"seeded":True},base+timedelta(days=3)))
    for did,due in completed_ids:
        event_rows.append(("deadline_completed_toggled",{"deadline_id":did,"completed":True,"seeded":True},datetime.combine(due-timedelta(days=1),datetime.min.time())))
    for etype,payload,created in event_rows:
        cur.execute("INSERT INTO events(student_id,event_type,payload,created_at) VALUES(%s,%s,%s,%s)",
                    (sid,etype,json.dumps(payload),created))

    messages=json.dumps([
        {"role":"user","content":"What should I focus on first?"},
        {"role":"assistant","content":f"In {data['term']}, start with your UNIV 1301 Syllabus Quiz and your ENGL 1301 Introductory Journal, then set up your MATH 1324 homework time."}
    ])
    cur.execute("INSERT INTO conversations(student_id,title,messages,updated_at) VALUES(%s,%s,%s,NOW())",
                (sid,"Planning my week",messages))


@bp.route("/demo/start", methods=["POST"])
def start_demo():
    if not config.DB_URL:
        return "Demo mode requires the database.", 503
    # Capped per source IP: each demo session carries up to a 25-call AI
    # budget (see chat.py), so an unbounded number of sessions from one
    # address is a real cost-exposure surface. This is a meaningful
    # limit, not a complete fix — IP-based limits are inherently weak
    # against VPNs/proxies/distributed requests, so a motivated abuser
    # can still route around it — but 3/hour is generous for a real
    # visitor restarting a demo they messed up while keeping the
    # single-IP worst case bounded.
    wait = rate_limited(f"demo-start:{__import__('flask').request.remote_addr}", max_calls=3, window_seconds=3600)
    if wait:
        return "Too many demo sessions started from this connection. Please try again later.", 429
    old_sid=session.get("sid") if session.get("is_demo") else None
    if old_sid:
        delete_demo_student(old_sid, reason="replaced")
    with db_cursor(commit=True) as cur:
        _purge_expired(cur)
        token=secrets.token_hex(8)
        email=f"demo-{token}@wink-demo.invalid"
        cur.execute("""INSERT INTO students(email,password_hash,first_name,last_name,classification,major,university,preferred_language,email_verified,is_active,is_demo,demo_expires_at)
                       VALUES(%s,%s,'DemoWINK','Demo','Freshman','Business','Demo State University','',TRUE,TRUE,TRUE,NOW() + %s * INTERVAL '1 hour') RETURNING id""",
                    (email,generate_password_hash(secrets.token_urlsafe(24)),DEMO_TTL_HOURS))
        sid=cur.fetchone()["id"]
        _seed_demo(cur,sid)
    session.clear(); session.permanent=False
    session["sid"]=sid; session["is_demo"]=True
    return redirect(url_for("documents.documents_page"))


@bp.route("/purge-expired-demos", methods=["POST"])
@csrf.exempt
@cron_job("purge_expired_demos")
def purge_expired_demos_cron(run_id):
    """Independently, reliably cleans up expired demo accounts on a
    schedule, rather than relying only on the opportunistic cleanup that
    happens as a side effect of a new demo starting (_purge_expired()
    called from start_demo() above) or of an expired demo's own session
    being accessed again. Meant to be called by an external scheduler,
    same pattern as /send-deadline-reminders, /send-weekly-digest, and
    /purge-deleted-conversations — same header-based auth, same run
    logging, both centralized in services/cron.py."""
    with db_cursor(commit=True) as cur:
        expired_count = _purge_expired(cur)
    return {"number_processed": expired_count, "purged": expired_count}
