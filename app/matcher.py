"""Transparent job matching. Eligible = Skills GREEN and Experience GREEN. Nothing is inferred
that the verified profile does not support; unknowns are grey (None), never green."""
import re
from collections import Counter

from . import lexicon, profile as prof

STOP = set("""a about above across after again against all also an and any are as at be because been
before being below between both but by can could did do does doing down during each few for from further
had has have having he her here hers him his how i if in into is it its itself just me more most must my
no nor not now of off on once only or other our ours out over own same she should so some such than that
the their theirs them then there these they this those through to too under until up very was we were
what when where which while who whom why will with would you your yours job role candidate candidates
team teams work working experience years year required requirements preferred skills ability strong good
excellent knowledge understanding using including etc responsibilities responsible company opportunity
apply looking join plus well within across based new across key level related relevant""".split())

CITIES = ["pune", "mumbai", "navi mumbai", "thane", "bengaluru", "bangalore", "hyderabad", "chennai", "delhi",
          "new delhi", "noida", "gurugram", "gurgaon", "kolkata", "ahmedabad", "nagpur", "nashik", "indore",
          "jaipur", "kochi", "coimbatore", "chandigarh", "mohali", "bhubaneswar", "vadodara", "surat",
          "lucknow", "trivandrum", "thiruvananthapuram", "visakhapatnam", "remote", "work from home", "hybrid"]

EXP_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:yrs?|years?)", re.I)
EXP_MIN = re.compile(r"(?:minimum|min\.?|at least|atleast)?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:yrs?|years?)", re.I)


def parse_experience(*texts):
    for t in texts:
        if not t:
            continue
        m = EXP_RANGE.search(t)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo <= hi <= 40:
                return lo, hi
    for t in texts:
        if not t:
            continue
        for m in EXP_MIN.finditer(t):
            v = float(m.group(1))
            if 0 <= v <= 25:
                return v, None
    return None, None


def _words(text):
    return [w for w in re.findall(r"[a-z][a-z+#\-]{3,}", (text or "").lower()) if w not in STOP]


def location_match(p, location):
    if not location or not location.strip():
        return None
    loc = location.lower()
    prefs = [x.lower() for x in p.get("preferences", {}).get("locations", [])]
    if any(x in loc for x in prefs):
        return 1
    if p.get("preferences", {}).get("remote_ok") and re.search(r"remote|work from home|wfh", loc):
        return 1
    return 0


def analyse(p, job):
    """job: dict with title, jd, key_skills, experience_text, location. Returns analysis dict."""
    jd_text = "\n".join(filter(None, [job.get("title"), job.get("key_skills"), job.get("jd")]))
    have = prof.verified(p)
    partial = p.get("partial_skills", {})

    required = lexicon.find_skills(jd_text)
    # Naukri key-skill chips that the lexicon does not know: show them, do not score them.
    unknown_chips = []
    for chip in re.split(r"[,|•·\n]+", job.get("key_skills") or ""):
        chip = chip.strip()
        if chip and len(chip) < 40 and not lexicon.canon_of(chip):
            unknown_chips.append(chip)

    matched = [s for s in required if s in have]
    part = [s for s in required if s not in have and s in partial]
    missing = [s for s in required if s not in have and s not in partial]
    n = len(required)
    skill_score = round(100 * (len(matched) + 0.5 * len(part)) / n) if n else None

    if n < 3:
        skills_ok, skills_reason = None, "Not confirmed: fewer than 3 recognisable skills in the JD. Capture the full JD."
    elif skill_score >= 60 and len(matched) >= 3:
        skills_ok, skills_reason = 1, f"{len(matched)} of {n} required skills are on the verified resume."
    else:
        skills_ok, skills_reason = 0, f"Only {len(matched)} of {n} required skills are on the verified resume."

    # --- experience ---
    total = float(p["facts"]["total_experience_years"])
    lo, hi = parse_experience(job.get("experience_text"), job.get("jd"))
    if lo is None:
        exp_ok, exp_score, exp_reason = None, 50, "Not confirmed: experience requirement not stated."
    elif lo > total:
        exp_ok = 0
        exp_score = max(0, round(100 - (lo - total) * 40))
        exp_reason = f"Needs {lo:g}+ yrs; candidate has {total:g} yrs."
    elif hi is not None and total - hi > 1.5:
        exp_ok, exp_score = 0, 60
        exp_reason = f"Role is {lo:g}-{hi:g} yrs; candidate ({total:g} yrs) is above the band."
    else:
        exp_ok, exp_score = 1, 100
        band = f"{lo:g}-{hi:g}" if hi is not None else f"{lo:g}+"
        exp_reason = f"Role asks {band} yrs; candidate has {total:g} yrs total."
    ai_months = prof.skill_evidence(p, "Machine Learning")["months"]
    exp_note = f"Of the total, AI/ML-specific professional experience is about {ai_months / 12:.1f} yrs."

    # --- responsibilities: overlap of the JD's frequent content words with the resume ---
    resume_words = set(_words(prof.plain_text(p)))
    jd_counts = Counter(_words(job.get("jd")))
    top = [w for w, _ in jd_counts.most_common(30)]
    if len(top) >= 8:
        resp_hit = [w for w in top if w in resume_words]
        resp_score = round(100 * len(resp_hit) / len(top))
    else:
        resp_hit, resp_score = [], None

    # --- qualifications ---
    jdl = (job.get("jd") or "").lower()
    if re.search(r"\b(ph\.?d|doctorate)\b", jdl) and re.search(r"(required|must|mandatory)", jdl):
        qual_score, qual_reason = 30, "JD asks for a PhD; candidate has B.E."
    elif re.search(r"\b(master'?s|m\.?tech|m\.?e\.|m\.?s\.|mca|msc)\b", jdl) and \
            re.search(r"(master'?s|m\.?tech|mca|msc)[^.]{0,40}(required|mandatory|must)", jdl):
        qual_score, qual_reason = 40, "JD requires a master's degree; candidate has B.E."
    elif re.search(r"\b(b\.?e|b\.?tech|bachelor|computer science|engineering|graduate)\b", jdl):
        qual_score, qual_reason = 100, "Bachelor's / engineering degree asked; candidate has B.E. Computer Engineering."
    else:
        qual_score, qual_reason = 100, "No specific degree stated."

    parts = [(skill_score, 0.5), (exp_score, 0.2), (resp_score, 0.2), (qual_score, 0.1)]
    used = [(s, w) for s, w in parts if s is not None]
    overall = round(sum(s * w for s, w in used) / sum(w for _, w in used)) if used else 0
    if skills_ok is None:
        # Fewer than 3 skills known (e.g. only the job title from an email): never show a strong match.
        overall = min(overall, 40)

    loc_ok = location_match(p, job.get("location"))
    eligible = 1 if (skills_ok == 1 and exp_ok == 1) else 0

    if eligible:
        reason = (f"Eligible: {skills_reason} {exp_reason}"
                  + ("" if loc_ok else " Location differs from your preference (not a rejection)."))
    else:
        why = []
        if skills_ok != 1:
            why.append("Skills: " + skills_reason)
        if exp_ok != 1:
            why.append("Experience: " + exp_reason)
        reason = "Not eligible. " + " ".join(why)

    return {
        "overall": overall,
        "skills": {"ok": skills_ok, "score": skill_score, "required": required, "matched": matched,
                   "partial": part, "missing": missing, "unscored_chips": unknown_chips[:20], "reason": skills_reason},
        "experience": {"ok": exp_ok, "score": exp_score, "min": lo, "max": hi, "reason": exp_reason, "note": exp_note},
        "responsibilities": {"score": resp_score, "matching_terms": resp_hit, "jd_terms": top},
        "qualifications": {"score": qual_score, "reason": qual_reason},
        "location": {"ok": loc_ok, "value": job.get("location") or ""},
        "eligible": eligible,
        "reason": reason,
        "disclaimer": "Keyword-based compatibility estimate. Not an ATS score and not a prediction of selection.",
    }


def norm(s):
    s = (s or "").lower()
    s = re.sub(r"\b(pvt|private|ltd|limited|llp|inc|technologies|technology|solutions|services|india)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def fingerprint(job):
    loc = norm((job.get("location") or "").split(",")[0])
    return f'{norm(job.get("company"))}|{norm(job.get("title"))}|{loc}'
