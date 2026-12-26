"""Orchestrator: one run = a list of tasks, each recorded in agent_tasks under an agent_runs row.

What it does:  sync skill evidence -> analyse ✓✓ jobs (weighted score) -> interview prep for jobs in
Interview -> (opt-in) link employer e-mails.
What it never does: approve, submit, or mark anything Applied. Those stay with you."""
import json
import traceback

from . import allocate, config, db, email_responses, interview_prep, jd_intel, profile as prof

MAX_ANALYSES = 60


def sync_skill_evidence(con, p):
    n = 0
    partial = p.get("partial_skills", {})
    for skill in sorted(prof.verified(p) | set(partial)):
        ev = prof.skill_evidence(p, skill)
        con.execute("INSERT OR REPLACE INTO skill_evidence(skill,level,months,sources_json,updated_at) VALUES(?,?,?,?,?)",
                    (skill, "verified" if skill in prof.verified(p) else "partial", ev["months"],
                     json.dumps({"roles": ev["roles"], "projects": ev["projects"],
                                 "note": partial.get(skill) if isinstance(partial, dict) else None},
                                ensure_ascii=False), db.now()))
        n += 1
    return n


def _task(con, run_id, kind, job_id, state, result=None, error=None):
    con.execute("INSERT INTO agent_tasks(run_id,kind,job_id,state,result,error,attempts,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,1,?,?)", (run_id, kind, job_id, state, result, error, db.now(), db.now()))


def run(con, trigger="manual"):
    if db.get_setting(con, "agent:paused", False):
        return {"paused": True}
    cur = con.execute("INSERT INTO agent_runs(started,trigger) VALUES(?,?)", (db.now(), trigger))
    run_id = cur.lastrowid
    stats, errors = {"analysed": 0, "prep": 0, "emails": 0}, []
    p = prof.load()
    stats["skills"] = sync_skill_evidence(con, p)

    green = con.execute(f"SELECT * FROM jobs WHERE {allocate.GREEN_SQL} AND status NOT IN "
                        "('Expired','Rejected','Duplicate Skipped','Closed') ORDER BY id DESC").fetchall()
    for j in green:
        if stats["analysed"] >= MAX_ANALYSES:
            break
        if not jd_intel.stale(con, j):
            continue
        try:
            an = jd_intel.analyse(con, p, j)
            _task(con, run_id, "analyse", j["id"], "done", f"score {an['score']}" + (" (AI)" if an["ai_used"] else ""))
            stats["analysed"] += 1
        except Exception as e:
            _task(con, run_id, "analyse", j["id"], "failed", error=str(e)[:300])
            errors.append(f"analyse {j['id']}: {e}")
        con.commit()

    for j in con.execute("SELECT * FROM jobs WHERE status='Interview'").fetchall():
        if interview_prep.get(con, j["id"]):
            continue
        try:
            c = interview_prep.build(con, p, j)
            _task(con, run_id, "interview_prep", j["id"], "done", f"{len(c['talking_points'])} talking points")
            stats["prep"] += 1
        except Exception as e:
            _task(con, run_id, "interview_prep", j["id"], "failed", error=str(e)[:300])
            errors.append(f"prep {j['id']}: {e}")
        con.commit()

    if db.get_setting(con, "email:responses", False):
        s = config.secrets()
        if s.get("GMAIL_USER") and s.get("GMAIL_APP_PASSWORD"):
            try:
                stats["emails"] = email_responses.scan(con, s["GMAIL_USER"], s["GMAIL_APP_PASSWORD"])
                _task(con, run_id, "link_email", None, "done", f"{stats['emails']} employer replies linked")
            except Exception as e:
                _task(con, run_id, "link_email", None, "failed", error=str(e)[:300])
                errors.append("email: " + str(e)[:200])

    con.execute("UPDATE agent_runs SET finished=?, stats_json=?, errors=? WHERE id=?",
                (db.now(), json.dumps(stats), "\n".join(errors) or None, run_id))
    con.commit()
    return {"run_id": run_id, **stats, "errors": errors}


CONFIRM_TO_STATE = {"confirm_interview": "Interview", "confirm_offer": "Offer", "confirm_rejection": "Closed",
                    "confirm_assessment": None}


def resolve(con, task_id, accept):
    t = con.execute("SELECT * FROM agent_tasks WHERE id=? AND state='needs_user'", (task_id,)).fetchone()
    if not t:
        return "Task not found or already handled."
    if accept and CONFIRM_TO_STATE.get(t["kind"]):
        db.set_status(con, t["job_id"], CONFIRM_TO_STATE[t["kind"]], "confirmed by you from e-mail: " + (t["result"] or "")[:200])
    con.execute("UPDATE agent_tasks SET state=?, updated_at=? WHERE id=?",
                ("done" if accept else "skipped", db.now(), task_id))
    return "Confirmed." if accept else "Dismissed."


def safe_run(con, trigger):
    try:
        return run(con, trigger)
    except Exception:
        return {"errors": [traceback.format_exc(limit=3)]}
