"""Interview preparation for a job you applied to.
Talking points quote ONLY your real resume bullets (never invented achievements).
AI (optional) adds likely questions; it receives the JD and your approved bullets, no contact data."""
import json

from . import ai, db, jd_intel, lexicon, profile as prof

SYSTEM = (
    "You help a candidate prepare for one job interview. Use only the job description and the candidate's "
    "resume bullets given. Never invent experience, employers, numbers or projects. For each question, "
    "'evidence' must quote one of the given bullets exactly, or be '' when no bullet fits (then the "
    "candidate must prepare it honestly)."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {"type": "array", "items": {
            "type": "object",
            "properties": {"question": {"type": "string"}, "why": {"type": "string"}, "evidence": {"type": "string"}},
            "required": ["question", "why", "evidence"], "additionalProperties": False}},
        "study_topics": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["questions", "study_topics"],
    "additionalProperties": False,
}


def _bullets(p):
    out = []
    for e in p["experience"]:
        out += [(f'{e["title"]} ({e["dates"]})', b) for b in e["bullets"]]
    for pr in p.get("projects", []):
        out += [(pr["title"], b) for b in pr["bullets"]]
    return out


def build(con, p, job, use_ai=True):
    job = dict(job)
    an = jd_intel.get(con, job["id"]) or jd_intel.analyse(con, p, job, use_ai=use_ai)
    skills = an["parts"]["tech"]["skills"]
    missing = an["parts"]["mandatory"]["missing"]
    bullets = _bullets(p)
    points = []
    for s in skills:
        ev = prof.skill_evidence(p, s)
        hits = [f"{where}: {b}" for where, b in bullets if s in lexicon.find_skills(b)][:2]
        if hits or ev["months"]:
            points.append({"skill": s, "years": ev["years"], "evidence": hits})
    content = {"talking_points": points, "gaps_to_prepare": missing,
               "questions": [], "study_topics": [], "ai_used": False}
    if use_ai:
        listed = "\n".join(f"- {b}" for _, b in bullets)
        res = ai.call_json(con, "interview_prep", SYSTEM,
                           f"Job: {job.get('title')} at {job.get('company')}\n\nJob description:\n{job.get('jd')}\n\n"
                           f"Candidate resume bullets:\n{listed}", SCHEMA, max_tokens=8000)
        if res:
            real = {b for _, b in bullets}
            for q in res["questions"]:
                if q["evidence"] and q["evidence"] not in real:  # drop any evidence that is not a real bullet
                    q["evidence"] = ""
            content.update(questions=res["questions"], study_topics=res["study_topics"], ai_used=True)
    con.execute("INSERT OR REPLACE INTO interview_prep(job_id,content_json,ai_used,created_at) VALUES(?,?,?,?)",
                (job["id"], json.dumps(content, ensure_ascii=False), int(content["ai_used"]), db.now()))
    return content


def get(con, job_id):
    r = con.execute("SELECT content_json FROM interview_prep WHERE job_id=?", (job_id,)).fetchone()
    return json.loads(r["content_json"]) if r else None
