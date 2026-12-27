import json

from .. import config
from ..errors import log_error
from ..extensions import db_cursor



def log_answer(student_id, question, answer_text="", conversation_id=None, message_index=None,
                retrieval_backend="full_context", chunk_count=0,
                document_ids=None, latency_ms=None, prompt_version="v1", retrieved_context="",
                unverified_citations=None):
    if not config.DB_URL:
        return None
    try:
        with db_cursor(commit=True) as cur:
            cur.execute("""INSERT INTO answer_logs
                           (student_id, conversation_id, message_index, question, answer_text, model,
                            retrieval_backend, chunk_count, document_ids, latency_ms, prompt_version,
                            retrieved_context, unverified_citations)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (student_id, conversation_id, message_index, question or "", answer_text or "",
                         config.CHAT_MODEL, retrieval_backend, chunk_count,
                         json.dumps(document_ids or []), latency_ms, prompt_version, retrieved_context or "",
                         json.dumps(unverified_citations or [])))
            return cur.fetchone()["id"]
    except Exception as e:
        log_error("services.answer_log.log_answer", e)
        return None


def get_config_snapshot():
    return {
        "chat_model": config.CHAT_MODEL,
        "embedding_model": config.EMBEDDING_MODEL,
        "neural_embeddings_configured": bool(config.VOYAGE_API_KEY),
        "retrieval_chunk_chars": config.RETRIEVAL_CHUNK_CHARS,
        "retrieval_chunk_overlap_chars": config.RETRIEVAL_CHUNK_OVERLAP_CHARS,
        "retrieval_top_n_student_docs": config.RETRIEVAL_TOP_N_STUDENT_DOCS,
        "retrieval_top_n_global_docs": config.RETRIEVAL_TOP_N_GLOBAL_DOCS,
        "max_doc_context_chars": config.MAX_DOC_CONTEXT_CHARS,
        "max_global_doc_context_chars": config.MAX_GLOBAL_DOC_CONTEXT_CHARS,
        "deadline_extraction_max_chars": config.DEADLINE_EXTRACTION_MAX_CHARS,
        "max_chat_history_messages": config.MAX_CHAT_HISTORY_MESSAGES,
    }


def get_answer_log_stats(days=30):
    if not config.DB_URL:
        return None
    try:
        with db_cursor() as cur:
            cur.execute("""SELECT COUNT(*) as n, COUNT(DISTINCT student_id) as students,
                                  AVG(latency_ms) as avg_latency, AVG(chunk_count) as avg_chunks
                           FROM answer_logs WHERE NOT EXISTS (SELECT 1 FROM students xs WHERE xs.id = answer_logs.student_id AND xs.is_admin) AND created_at >= NOW() - (%s * INTERVAL '1 day')""",
                        (days,))
            base = cur.fetchone()

            cur.execute("""SELECT retrieval_backend, COUNT(*) as n FROM answer_logs
                           WHERE NOT EXISTS (SELECT 1 FROM students xs WHERE xs.id = answer_logs.student_id AND xs.is_admin) AND created_at >= NOW() - (%s * INTERVAL '1 day')
                           GROUP BY retrieval_backend""", (days,))
            backend_breakdown = {r["retrieval_backend"]: r["n"] for r in cur.fetchall()}

        return {
            "window_days": days,
            "total_answers": base["n"] or 0,
            "unique_students": base["students"] or 0,
            "avg_latency_ms": round(base["avg_latency"], 0) if base["avg_latency"] else None,
            "avg_chunk_count": round(base["avg_chunks"], 1) if base["avg_chunks"] else None,
            "retrieval_backend_breakdown": backend_breakdown,
        }
    except Exception as e:
        log_error("services.answer_log.get_answer_log_stats", e)
        return None


def get_full_sample(limit=100000):
    """Every logged question/answer exchange, for content
    analysis that needs the full corpus, not only counts. This is the
    only place the full answer text is stored outside a student's own live
    conversation history; the events table (used for behavioral analytics
    elsewhere) never duplicates it.

    limit defaults high rather than unbounded, as a safety ceiling against
    an unexpectedly large export rather than a real cap — a
    full semester of data should comfortably fit under it.
    """
    if not config.DB_URL:
        return []
    try:
        with db_cursor() as cur:
            cur.execute("""SELECT id, student_id, question, answer_text, model, retrieval_backend,
                                  chunk_count, document_ids, latency_ms, prompt_version,
                                  created_at, retrieved_context, unverified_citations
                           FROM answer_logs
                           WHERE NOT EXISTS (SELECT 1 FROM students xs WHERE xs.id = answer_logs.student_id AND xs.is_admin)
                           ORDER BY created_at ASC LIMIT %s""", (limit,))
            rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            r["document_ids"] = json.loads(r["document_ids"]) if r["document_ids"] else []
            r["unverified_citations"] = json.loads(r["unverified_citations"]) if r.get("unverified_citations") else []
            r["created_at"] = r["created_at"].isoformat() if r["created_at"] else None
        return rows
    except Exception as e:
        log_error("services.answer_log.get_full_sample", e)
        return []


def get_export_history(limit=25):
    """Who exported the answer records, when, and what — makes the
    audit trail actually reviewable, not just silently logged. Reads
    from the same events table log_event() (called at each export site
    in blueprints/quality.py) already writes to."""
    if not config.DB_URL:
        return []
    try:
        with db_cursor() as cur:
            cur.execute("""SELECT e.created_at, e.payload, s.email
                           FROM events e LEFT JOIN students s ON s.id = e.student_id
                           WHERE e.event_type = 'quality_export'
                           ORDER BY e.created_at DESC LIMIT %s""", (limit,))
            fetched = cur.fetchall()
        rows = []
        for r in fetched:
            payload = json.loads(r["payload"] or "{}")
            rows.append({
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "exported_by": payload.get("exported_by") or r["email"] or "unknown",
                "export_type": payload.get("export_type", "unknown"),
                "row_count": payload.get("row_count"),
            })
        return rows
    except Exception as e:
        log_error("services.answer_log.get_export_history", e)
        return []
