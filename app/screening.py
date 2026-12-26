"""Proposes answers to screening questions from APPROVED facts only.
state: auto (backed by approved facts) | needs_confirm (a value is proposed but you must check it)
       | needs_input (no approved fact - you must answer)."""
import re

from . import lexicon, profile as prof

NEEDS = "NEEDS USER INPUT"


def _has(q, *pats):
    return any(re.search(p, q) for p in pats)


def answer(p, question, job=None):
    q = question.lower().strip()
    f = p["facts"]
    have = prof.verified(p)
    skills = [s for s in lexicon.find_skills(question)]
    years_q = _has(q, r"how many years", r"years?\s+(of\s+)?([\w/+#.-]+\s+){0,4}experience", r"experience in years",
                   r"\byrs\b", r"how much experience", r"years have you", r"total (work |professional )?experience",
                   r"overall experience", r"^(what is your )?(work|professional) experience")

    # --- money / dates / logistics first: they never name a skill ---
    if _has(q, r"expected (ctc|salary|compensation|package)", r"salary expectation", r"expected annual"):
        return f["expected_ctc"], "auto", "Approved: expected salary INR 9,00,000 per annum."
    if _has(q, r"current (ctc|salary|compensation|package)", r"last drawn", r"present (ctc|salary)"):
        return f["current_ctc"], "auto", "Approved: current/last salary INR 3,30,000 per annum."
    if _has(q, r"last working day", r"\blwd\b", r"relieving date"):
        return f["last_working_day"], "auto", "Approved."
    if _has(q, r"notice period", r"how soon can you join", r"when can you join", r"joining date", r"immediate joiner"):
        return f["notice_period"], "auto", "Resume says available immediately; last working day 30 Sep 2026."
    if _has(q, r"relocat"):
        return NEEDS, "needs_input", "Relocation willingness is not in your approved information."
    if _has(q, r"current location", r"where are you (based|located)", r"current city", r"residing"):
        return f["current_location"], "auto", "From resume."
    if _has(q, r"preferred (job )?location", r"preferred city"):
        return ", ".join(p["preferences"]["locations"]), "needs_confirm", "From your location preferences in Settings."
    if _has(q, r"authori[sz]ed to work", r"work permit", r"visa", r"citizen"):
        return NEEDS, "needs_input", "Employment authorisation is not in your approved information."
    if _has(q, r"graduat\w* year", r"year of (passing|graduation)", r"passing year"):
        return f["graduation_year"], "auto", "From resume (B.E. 2019 – 2023)."
    if _has(q, r"highest (qualification|education|degree)", r"education", r"degree", r"qualification"):
        return f["education"], "auto", "From resume."
    if _has(q, r"certif"):
        return f["certifications"], "auto", "From resume."

    # --- experience questions ---
    if years_q:
        if not skills:
            if _has(q, r"relevant"):
                ai = prof.skill_evidence(p, "Machine Learning")["years"]
                return str(f["total_experience_years"]), "needs_confirm", (
                    f"Total experience is {f['total_experience_years']} yrs. If 'relevant' means AI/ML for this role, "
                    f"resume evidence is about {ai} yrs. Choose before submitting.")
            return str(f["total_experience_years"]), "auto", "Approved: total work experience 3.4 years."
        return _skill_years(p, skills, have)

    # --- yes/no skill questions ---
    if skills and _has(q, r"^(do|are|have|can|did|is|would)\b", r"familiar", r"worked (on|with)", r"hands[- ]on",
                       r"proficien", r"experience (with|in|on)", r"knowledge of", r"comfortable"):
        missing = [s for s in skills if s not in have]
        if not missing:
            return "Yes", "auto", "Verified on resume: " + ", ".join(skills) + "."
        return NEEDS, "needs_input", "Not on your verified resume: " + ", ".join(missing) + ". Answer yourself."

    return NEEDS, "needs_input", "No approved information matches this question."


def _skill_years(p, skills, have):
    default = p["facts"].get("skill_years_default", 3)
    unverified = [s for s in skills if s not in have]
    if unverified:
        return NEEDS, "needs_input", ("Not on your verified resume: " + ", ".join(unverified)
                                      + f". The configured {default}-year answer is not used for unverified skills.")
    ev = [(s, prof.skill_evidence(p, s)) for s in skills]
    best = min(ev, key=lambda x: x[1]["months"])  # if several skills are named, the weakest one limits the answer
    s, e = best
    if e["years"] >= default:
        return str(default), "auto", f"{s}: about {e['years']} yrs in roles ({'; '.join(e['roles'])}). Configured answer {default}."
    if e["months"] == 0:
        where = ("project only: " + ", ".join(e["projects"])) if e["projects"] else "skills section only"
        return NEEDS, "needs_input", (f"{s}: no professional duration on the resume ({where}). "
                                      f"The configured {default}-year answer would overstate it.")
    return str(e["years"]), "needs_confirm", (
        f"{s}: resume shows about {e['years']} yrs ({e['months']} months: {'; '.join(e['roles'])}). "
        f"The configured {default}-year answer would overstate it, so {e['years']} is proposed. Confirm or edit.")
