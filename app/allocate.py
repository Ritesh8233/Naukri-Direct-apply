"""Dashboard sections – STRICT: only jobs where Naukri itself shows ✓ Keyskills AND ✓ Work Experience.

Section A  foreign_mnc  target 30 different companies
Section B  indian_mnc   target 20 different companies

Freshness: jobs posted in the last 3 days; only if a section has fewer companies than its target,
widen to 7 days, then to 15 days. Never lower the criteria to reach a target – a shortfall is reported.

A job is a CANDIDATE (goes into the hidden verification queue, never shown as a listing) when:
  open status · company type Foreign/Indian MNC · posted within 15 days · experience asks < 5 years and
  allows 3 years · not a senior/lead/architect/manager/principal title unless its experience fits you ·
  not already confirmed ✗ by Naukri.
A candidate is DISPLAYED only after Naukri showed ✓ Keyskills and ✓ Work Experience on its job page.
"""
import re

from . import companies, db, jobs as jobsmod, matcher

TARGETS = {"foreign_mnc": 30, "indian_mnc": 20}         # different companies with at least one ✓✓ job
GROUP_LABEL = {"foreign_mnc": "Foreign MNC", "indian_mnc": "Indian MNC"}
TIERS = (3, 7, 15)
OPEN = ("Discovered", "Shortlisted", "Saved", "Pending Approval", "Approved")
SENIOR = re.compile(r"\b(senior|sr|lead|architect|manager|principal|head|director|vp|staff)\b", re.I)
YEARS = 3.4
# Your role list: AI/ML, GenAI, LLM, Agentic AI, Python developer, ML engineer, data scientist / analyst / engineer,
# computer vision, NLP, applied AI. A title must name one of these; interns / trainees never qualify.
ROLE = re.compile(r"\b(ai|a\.i\.|ml|machine learning|deep learning|gen ?ai|generative|llm|llmops|mlops|agentic|"
                  r"nlp|natural language|computer vision|cv engineer|vision engineer|data scien\w*|data analy\w*|"
                  r"analytics engineer|python|artificial intelligence|applied scientist|"
                  r"research scientist|decision scien\w*|business intelligence|bi developer|etl developer|big data)\b", re.I)
NOT_ROLE = re.compile(r"\b(intern|internship|trainee|apprentice|fresher|data engineer\w*)\b", re.I)  # Data Engineer titles: skipped (your rule, 27 Dec)


def _total_years():
    try:
        from . import profile as prof
        return float(prof.load()["facts"]["total_experience_years"])
    except Exception:  # noqa: BLE001
        return YEARS


def exp_fits(text, have=None):
    """Experience asked must include YOUR experience (about 3.4 years) and must not demand 5+ years.
    '3-8 Yrs' yes · '2-7' yes · '2-5' yes · '3-7' yes · '2-4' yes · '0-3' no (Naukri shows ✗ Work Experience) ·
    '0-2' no · '5-10' no · unknown -> no."""
    lo, hi = matcher.parse_experience(text or "")
    if lo is None:
        return False
    if hi is not None and hi < (have if have is not None else _total_years()):
        return False
    return lo < 5


exp_3plus = exp_fits  # older name used elsewhere


def title_ok(title, exp_text, have=None):
    """Senior / lead / architect / manager / principal roles only when the experience asked fits you."""
    if not SENIOR.search(title or ""):
        return True
    lo, _ = matcher.parse_experience(exp_text or "")
    return lo is not None and lo <= (have if have is not None else _total_years())


def role_ok(title):
    """The job title must be one of your target roles (not e.g. 'Pricing Audit Specialist' or 'Test Lead')."""
    return bool(ROLE.search(title or "")) and not NOT_ROLE.search(title or "")


def _candidates(con, have):
    rows = con.execute(
        f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}) "
        "AND COALESCE(nk_keyskills,1)=1 AND COALESCE(nk_experience,1)=1", OPEN).fetchall()
    out = []
    for r in rows:
        cat = companies.category_of(con, r["company"])
        if cat not in TARGETS:
            continue
        if not role_ok(r["title"]) or not exp_fits(r["experience_text"], have) or not title_ok(r["title"], r["experience_text"], have):
            continue
        age = jobsmod.age_days(r)
        if age is None or age > TIERS[-1]:
            continue
        out.append((r, age, cat))
    out.sort(key=lambda x: (x[1], -(x[0]["match_pct"] or 0), x[0]["id"]))
    return out


def _age(r):
    a = jobsmod.age_days(r)
    return 99 if a is None else a


GREEN_SQL = "verify_state='verified' AND nk_keyskills=1 AND nk_experience=1"


def is_green(r):
    return r["verify_state"] == "verified" and r["nk_keyskills"] == 1 and r["nk_experience"] == 1


def allocate(con, have=None):
    """Mark every candidate with its section (target_group) and queue order (group_rank)."""
    have = have if have is not None else _total_years()
    cands = _candidates(con, have)
    con.execute("UPDATE jobs SET target_group=NULL, group_rank=NULL WHERE target_group IS NOT NULL")
    rank = {g: 0 for g in TARGETS}
    for r, age, cat in cands:
        rank[cat] += 1
        con.execute("UPDATE jobs SET target_group=?, group_rank=? WHERE id=?", (cat, rank[cat], r["id"]))
    summary = {g: {k: v for k, v in section_summary(con, g).items() if k != "rows"} for g in TARGETS}
    summary["total"] = {"companies": sum(s["companies"] for s in summary.values()),
                        "jobs": sum(s["jobs"] for s in summary.values()), "target": sum(TARGETS.values())}
    db.log(con, "allocate", None, summary)
    return summary


def section_summary(con, group):
    """The ✓✓ jobs shown in a section, using the freshness tiers, plus honest counts."""
    rows = [r for r in con.execute("SELECT * FROM jobs WHERE target_group=? ORDER BY group_rank", (group,))]
    green = [r for r in rows if is_green(r)]
    window, shown = TIERS[0], []
    for window in TIERS:
        shown = [r for r in green if _age(r) <= window]
        if len({r["company_norm"] for r in shown}) >= TARGETS[group]:
            break
    # One job per company: the freshest; equal age -> higher weighted (AI) match -> lower id.
    score = {r[0]: r[1] for r in con.execute("SELECT job_id, score FROM job_analysis")}
    best = {}
    for r in sorted(shown, key=lambda r: (_age(r), -(score.get(r["id"]) or r["match_pct"] or 0), r["id"])):
        best.setdefault(r["company_norm"] or r["company"], r)
    hidden = len(shown) - len(best)
    shown = sorted(best.values(), key=lambda r: (_age(r), -(score.get(r["id"]) or 0)))
    return {
        "label": GROUP_LABEL[group], "target": TARGETS[group], "window_days": window,
        "companies": len(shown), "jobs": len(shown), "same_company_hidden": hidden,
        "to_verify": sum(1 for r in rows if r["verify_state"] != "verified"),
        "shortfall": max(0, TARGETS[group] - len({r["company_norm"] for r in shown})),
        "rows": shown,
    }


def group_counts(con):
    out = {g: {k: v for k, v in section_summary(con, g).items() if k != "rows"} for g in TARGETS}
    out["total"] = {"label": "Total", "target": sum(TARGETS.values()),
                    **{k: sum(out[g][k] for g in TARGETS) for k in ("companies", "jobs", "to_verify", "shortfall")}}
    return out
