"""One demo visitor's visits: when, how long, where they went and what they did."""
from datetime import timedelta

from .activity import to_local, viewer_zone
from .analytics import PAGE_LABELS, safe_payload

NEW_VISIT_AFTER = timedelta(minutes=30)

ACTIONS = {
    "file_uploaded": "Uploaded a file", "file_replaced": "Replaced a file", "file_deleted": "Deleted a file",
    "temp_file_used": "Attached a file to a question", "practice_questions_generated": "Made practice questions",
    "practice_attempt": "Answered a practice question", "practice_summary_generated": "Made a study summary",
    "study_plan_generated": "Made a study plan", "personal_item_added": "Added a calendar item",
    "personal_item_edited": "Edited a calendar item", "personal_item_deleted": "Deleted a calendar item",
    "deadline_completed_toggled": "Checked off an assignment", "deadline_status_changed": "Reviewed a deadline",
    "deadlines_reprocessed": "Rebuilt the calendar", "grading_weights_extracted": "Read grading rules from a file",
    "grading_weights_saved": "Changed grade weights", "profile_updated": "Changed the profile",
    "demo_reset": "Reset the demo",
}


def _minutes(seconds):
    return round(seconds / 60, 1)


def visitor_report(cur, student_id):
    """None if this is not a demo account."""
    cur.execute("SELECT demo_visitor FROM students WHERE id=%s AND is_demo=TRUE", (student_id,))
    found = cur.fetchone()
    if not found:
        return None
    # The same browser may have had more than one demo.
    cur.execute("""SELECT id FROM students WHERE is_demo=TRUE
                   AND (id=%s OR (demo_visitor <> '' AND demo_visitor=%s))""", (student_id, found["demo_visitor"]))
    ids = [r["id"] for r in cur.fetchall()]
    cur.execute("""SELECT page, started_at, last_at, seconds FROM active_time
                   WHERE student_id = ANY(%s) ORDER BY started_at""", (ids,))
    visits = []
    for r in cur.fetchall():
        if not visits or r["started_at"] - visits[-1]["end"] > NEW_VISIT_AFTER:
            visits.append({"start": r["started_at"], "end": r["last_at"], "seconds": 0, "path": [], "actions": []})
        visit = visits[-1]
        visit["end"] = max(visit["end"], r["last_at"])
        visit["seconds"] += r["seconds"]
        label = PAGE_LABELS.get(r["page"], r["page"].title())
        if visit["path"] and visit["path"][-1][0] == label:
            visit["path"][-1][1] += r["seconds"]
        else:
            visit["path"].append([label, r["seconds"]])

    cur.execute("""SELECT event_type, payload, created_at FROM events
                   WHERE student_id = ANY(%s) ORDER BY created_at""", (ids,))
    happened = []
    for r in cur.fetchall():
        payload = safe_payload(r["payload"])
        if r["event_type"] not in ACTIONS or payload.get("seeded"):
            continue
        detail = payload.get("name") or payload.get("course") or ""
        happened.append((r["created_at"], ACTIONS[r["event_type"]] + (f": {detail}" if detail else "")))
    cur.execute("""SELECT question, answer_text, created_at FROM answer_logs
                   WHERE student_id = ANY(%s) ORDER BY created_at""", (ids,))
    happened += [(r["created_at"], f"Asked: {r['question']}\nWINK replied: {r['answer_text']}") for r in cur.fetchall()]

    zone = viewer_zone()
    features = {}
    out = []
    margin = timedelta(minutes=5)
    for visit in visits:
        start = to_local(visit["start"], zone)
        for label, seconds in visit["path"]:
            features[label] = features.get(label, 0) + seconds
        out.append({
            "date": start.strftime("%a %b %d, %Y"),
            "start": start.strftime("%I:%M %p").lstrip("0"),
            "end": to_local(visit["end"], zone).strftime("%I:%M %p").lstrip("0"),
            "minutes": _minutes(visit["seconds"]),
            "path": [{"page": label, "minutes": _minutes(s)} for label, s in visit["path"]],
            "last_page": visit["path"][-1][0],
            "actions": [{"time": to_local(at, zone).strftime("%I:%M %p").lstrip("0"), "text": text}
                        for at, text in sorted(happened, key=lambda h: h[0])
                        if visit["start"] - timedelta(minutes=1) <= at <= visit["end"] + margin],
        })
    visit_counts = {}
    for visit in visits:
        for label in {p[0] for p in visit["path"]}:
            visit_counts[label] = visit_counts.get(label, 0) + 1
    return {
        "total_visits": len(out),
        "returned": len(out) > 1,
        "days": len({v["date"] for v in out}),
        "total_minutes": _minutes(sum(v["seconds"] for v in visits)),
        "features": [{"page": k, "minutes": _minutes(v), "visits": visit_counts[k]}
                     for k, v in sorted(features.items(), key=lambda kv: -kv[1])],
        "visits": out,
    }
