"""JD intelligence: weighted match score stored in job_analysis.

Weights (Master Project): mandatory skills 30, experience 20, tech stack 20, responsibilities 10,
projects 10, education 5, domain 5.
This score is ADVICE ONLY. Whether a job is shown is still decided by Naukri's own
✓ Keyskills AND ✓ Work Experience (allocate.is_green); this score never overrides that.

AI (optional): Claude reads the JD text only (no resume, no personal data) and lists the mandatory
and nice-to-have skills, responsibilities, domain and degree. Its skill names are mapped onto the
local skill lexicon; anything the lexicon does not know is shown but not scored.
"""
import hashlib
import json
import re

from . import ai, db, lexicon, matcher, profile as prof

WEIGHTS = {"mandatory": 30, "experience": 20, "tech": 20, "responsibilities": 10, "projects": 10,
           "education": 5, "domain": 5}

DOMAINS = {
    "healthcare": r"health ?care|hospital|clinical|medical|pharma|patient|life ?sciences",
    "finance": r"bank|banking|fintech|financial services|insurance|payments|trading|lending",
    "retail": r"retail|e-?commerce|consumer goods|cpg|fmcg",
    "telecom": r"telecom|5g|network operator",
    "manufacturing": r"manufactur|industrial|automotive|supply chain",
    "education": r"edtech|education|learning platform",
    "media": r"media|advertis|marketing analytics|adtech",
}

MUST = re.compile(r"(must[- ]have|mandatory|required|requirements?|essential|strong (knowledge|experience))", re.I)

SYSTEM = (
    "You extract structured requirements from one job description. Use only what the text states; "
    "never guess. Skills are short canonical names (e.g. 'Python', 'PyTorch', 'SQL', 'LLM', 'RAG'). "
    "mandatory_skills: skills the JD says are required or must-have. nice_to_have_skills: preferred or "
    "plus. responsibilities: up to 8 short phrases. domain: the industry if stated, else ''. "
    "degree: the degree asked for, else ''. min_years and max_years: the experience band if stated, else null."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "mandatory_skills": {"type": "array", "items": {"type": "string"}},
        "nice_to_have_skills": {"type": "array", "items": {"type": "string"}},
        "responsibilities": {"type": "array", "items": {"type": "string"}},
        "domain": {"type": "string"},
        "degree": {"type": "string"},
        "min_years": {"type": ["number", "null"]},
        "max_years": {"type": ["number", "null"]},
    },
    "required": ["mandatory_skills", "nice_to_have_skills", "responsibilities", "domain", "degree",
                 "min_years", "max_years"],
    "additionalProperties": False,
}


def _frac(skills, have, partial):
    if not skills:
        return None
    pts = sum(1 if s in have else 0.5 if s in partial else 0 for s in skills)
    return round(100 * pts / len(skills))


def _mandatory_rule(job):
    """Skills in Naukri's key-skill chips plus JD sentences that say must/required/mandatory."""
    found = list(lexicon.find_skills(job.get("key_skills") or ""))
    for sent in re.split(r"(?<=[.;\n])", job.get("jd") or ""):
        if MUST.search(sent):
            found += lexicon.find_skills(sent)
    return list(dict.fromkeys(found))


def _canon(names):
    out, unknown = [], []
    for n in names or []:
        c = lexicon.canon_of(n) or next(iter(lexicon.find_skills(n)), None)
        (out if c else unknown).append(c or n)
    return list(dict.fromkeys(out)), unknown


def jd_hash(job):
    return hashlib.sha256("\n".join([job.get("title") or "", job.get("key_skills") or "",
                                     job.get("jd") or ""]).encode("utf-8")).hexdigest()[:16]


def analyse(con, p, job, use_ai=True):
    job = dict(job)
    base = matcher.analyse(p, job)
    have = prof.verified(p)
    partial = set(p.get("partial_skills", {}))

    extracted = None
    if use_ai and len(job.get("jd") or "") >= 200:
        extracted = ai.call_json(con, "jd_extract", SYSTEM,
                                 f"Job title: {job.get('title')}\nKey skills: {job.get('key_skills')}\n\n{job.get('jd')}",
                                 SCHEMA, max_tokens=4000)
    if extracted:
        mandatory, unknown = _canon(extracted["mandatory_skills"])
        nice, unknown2 = _canon(extracted["nice_to_have_skills"])
        unknown += unknown2
    else:
        mandatory, nice, unknown = _mandatory_rule(job), [], []
    tech = list(dict.fromkeys(base["skills"]["required"] + mandatory + nice))
    if not mandatory:
        mandatory = tech

    project_skills = set()
    for pr in p.get("projects", []):
        project_skills |= set(pr.get("skills", [])) | set(lexicon.find_skills(pr["stack"] + " " + " ".join(pr["bullets"])))
    proj_score = round(100 * len([s for s in tech if s in project_skills]) / len(tech)) if tech else None

    text = " ".join([job.get("title") or "", job.get("jd") or ""]).lower()
    jd_domains = [d for d, rx in DOMAINS.items() if re.search(rx, text)]
    mine = prof.plain_text(p).lower()
    my_domains = [d for d, rx in DOMAINS.items() if re.search(rx, mine)]
    if extracted and extracted["domain"]:
        jd_domains = jd_domains or [extracted["domain"].lower()]
    if not jd_domains:
        dom_score, dom_reason = 100, "No specific industry stated."
    elif set(jd_domains) & set(my_domains):
        dom_score, dom_reason = 100, "Industry matches your experience: " + ", ".join(set(jd_domains) & set(my_domains))
    else:
        dom_score, dom_reason = 50, "JD industry (" + ", ".join(jd_domains) + ") is not in your experience."

    parts = {
        "mandatory": {"score": _frac(mandatory, have, partial), "skills": mandatory,
                      "missing": [s for s in mandatory if s not in have and s not in partial]},
        "experience": {"score": base["experience"]["score"], "reason": base["experience"]["reason"]},
        "tech": {"score": _frac(tech, have, partial), "skills": tech},
        "responsibilities": {"score": base["responsibilities"]["score"],
                             "items": (extracted or {}).get("responsibilities", [])},
        "projects": {"score": proj_score},
        "education": {"score": base["qualifications"]["score"], "reason": base["qualifications"]["reason"]},
        "domain": {"score": dom_score, "reason": dom_reason},
    }
    used = [(v["score"], WEIGHTS[k]) for k, v in parts.items() if v["score"] is not None]
    score = round(sum(s * w for s, w in used) / sum(w for _, w in used)) if used else 0
    out = {"score": score, "weights": WEIGHTS, "parts": parts, "unscored_skills": unknown[:20],
           "ai_used": bool(extracted),
           "note": "Advice only. Jobs are shown only when Naukri shows ✓ Keyskills and ✓ Work Experience."}
    con.execute("INSERT OR REPLACE INTO job_analysis(job_id,score,breakdown_json,ai_used,jd_hash,created_at) "
                "VALUES(?,?,?,?,?,?)", (job["id"], score, json.dumps(out, ensure_ascii=False), int(bool(extracted)),
                                        jd_hash(job), db.now()))
    return out


def get(con, job_id):
    r = con.execute("SELECT * FROM job_analysis WHERE job_id=?", (job_id,)).fetchone()
    return json.loads(r["breakdown_json"]) if r else None


def stale(con, job):
    r = con.execute("SELECT jd_hash FROM job_analysis WHERE job_id=?", (job["id"],)).fetchone()
    return not r or r["jd_hash"] != jd_hash(dict(job))
