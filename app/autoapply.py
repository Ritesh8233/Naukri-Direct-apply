"""Auto-apply on Naukri (owner's request, 27 Dec 2026).

You tick jobs on the dashboard and approve them. For the approved Naukri Direct Apply jobs, the Chrome
extension then opens each job in YOUR Chrome, clicks Naukri's own Apply button and answers Naukri's
questions, one job at a time at a human pace.

Rules kept:
- Only jobs you approved with "apply automatically" ticked. Nothing else is ever applied to.
- Answers come only from approved facts (screening.answer state 'auto') or answers you typed yourself.
  Any other question stops that job: it goes back to Pending Approval with the question waiting for you.
- A job is recorded as Applied only when Naukri itself shows that the application went through.
- A job already Applied is never started again (never apply twice).
- CAPTCHA, login or anything unexpected stops the whole run: nothing is bypassed.
"""
import re

from . import screening

CONTINUE = ("applied", "already_applied", "needs_input", "company_site")  # outcomes after which the run goes on


def qnorm(q):
    return re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()


def answer_for(con, p, job_id, question):
    """(answer, note) when an approved answer exists, else (None, reason)."""
    n = qnorm(question)
    if not n:
        return None, "Empty question."
    rows = con.execute("SELECT question, answer FROM screening WHERE state='edited' AND answer<>'' AND answer<>? "
                       "ORDER BY (job_id=?) DESC, id DESC", (screening.NEEDS, job_id)).fetchall()
    for r in rows:
        if qnorm(r["question"]) == n:
            return r["answer"], "Your own earlier answer to this question."
    ans, state, note = screening.answer(p, question)
    if state == "auto" and ans and ans != screening.NEEDS:
        return ans, note
    return None, note


def _num(s):
    s = (s or "").replace(",", "").strip()
    return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None


def _first_num(opt):
    m = re.search(r"\d+(?:\.\d+)?", (opt or "").replace(",", ""))
    return float(m.group()) if m else None


def _in_range(x, opt):
    """Does the number x fit an option like '3-5 years', '3+ yrs', 'Less than 1 year', 'More than 5'?
    None when the option has no number."""
    o = opt.lower().replace(",", "")
    nums = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", o)]
    if not nums:
        return None
    if re.search(r"less than|below|under|<", o):
        return x < nums[0]
    if re.search(r"up ?to|at most|or less|or below", o):
        return x <= nums[0]
    if re.search(r"more than|above|over|>", o):
        return x > nums[0]
    if re.search(r"\+|or more|and above|at least|minimum", o):
        return x >= nums[0]
    if len(nums) >= 2 and re.search(r"\d\s*(-|–|to)\s*\d", o):
        return nums[0] <= x <= nums[1]
    if len(nums) == 1:
        return x == nums[0]
    return None


def match_option(answer, options):
    """Index of the one option that says the same as the approved answer, else None (never a guess)."""
    a = qnorm(answer)
    opts = [qnorm(o) for o in options]
    if not a or not opts:
        return None
    exact = [i for i, o in enumerate(opts) if o == a]
    if len(exact) == 1:
        return exact[0]
    if a in ("yes", "no"):
        hit = [i for i, o in enumerate(opts) if o.split(" ")[0] == a]
        return hit[0] if len(hit) == 1 else None
    x = _num(answer)
    if x is not None:
        fits = [i for i, o in enumerate(options) if _in_range(x, o)]
        if len(fits) == 1:
            return fits[0]
        if len(fits) > 1:  # touching ranges such as '1-3' and '3-5' for 3: take the one that starts at x
            start = [i for i in fits if _first_num(options[i]) == x]
            return start[0] if len(start) == 1 else None
        return None
    part = [i for i, o in enumerate(opts) if len(o) >= 3 and (o in a or a in o)]
    return part[0] if len(part) == 1 else None


def text_to_type(answer):
    """What to type into Naukri's text box: '9,00,000' -> '900000'; everything else as written."""
    s = (answer or "").strip()
    return s.replace(",", "") if re.fullmatch(r"[\d,]+(\.\d+)?", s) else s


def queue(con):
    """Approved Naukri Direct Apply jobs you asked to apply to automatically, oldest approval first."""
    return con.execute(
        "SELECT j.* FROM jobs j JOIN applications a ON a.id = (SELECT MAX(id) FROM applications WHERE job_id=j.id) "
        "WHERE a.auto_apply=1 AND j.app_method='direct' AND j.status IN ('Approved','Submitting') "
        "AND j.url LIKE '%naukri.com/job-listings-%' ORDER BY a.approved_at, j.id").fetchall()
