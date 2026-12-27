"""Dashboard sections – STRICT: only jobs where Naukri itself shows ✓ Keyskills AND ✓ Work Experience.
(Rules set by the owner on 27 Dec 2026.)

Naukri filters, always: Experience 3 years; Freshness 3 days, widened to 7 days only when a section is short.
Section A  foreign_mnc  Company type "Foreign MNC"   target 20 different companies
Section B  indian_mnc   Company type "Indian MNC"    target 20 different companies
Section C  other        no Company type filter       fills ONLY what A + B are short of (same rule: ✓ Keyskills AND
                        ✓ Work Experience; Early Applicant / Location not required – your rule of 27 Dec 2026)
Daily total: 50 jobs on the dashboard by 10:00 IST (owner, 27 Dec 2026): A up to 20, B up to 20, C fills the rest.
One job per company (the freshest). Never padded: a shortfall is reported.

Roles (your Naukri preferred roles): Data Scientist first, then AI Engineer, Agentic AI Engineer,
Gen AI Engineer, Machine Learning Engineer. Nothing else (no Data Engineer, Data Analyst, Python Developer...).
A candidate goes into the hidden check queue; it is DISPLAYED only after Naukri showed ✓✓ on its job page.
"""
import re

from . import companies, db, jobs as jobsmod, matcher

TARGETS = {"foreign_mnc": 20, "indian_mnc": 20, "other": 0}   # "other" target = DAILY_TOTAL - what A + B show
DAILY_TOTAL = 50
MAIN = ("foreign_mnc", "indian_mnc")
GROUP_LABEL = {"foreign_mnc": "Foreign MNC", "indian_mnc": "Indian MNC",
               "other": "Other companies (fills the gap)"}
TIERS = (3, 7)
OPEN = ("Discovered", "Shortlisted", "Saved", "Pending Approval", "Approved")
SENIOR = re.compile(r"\b(senior|sr|lead|architect|manager|principal|head|director|vp|staff)\b", re.I)
YEARS = 3.4
# Title must name one of your roles: Data Scientist / AI Engineer / Agentic AI / Gen AI / ML Engineer ...
ROLE_TOPIC = re.compile(r"\b(data scien\w*|machine learning|ml|ai|a\.i\.|gen ?ai|generative|agentic|llm|"
                        r"artificial intelligence)\b", re.I)
# ... and be an engineer / scientist / developer job (not consultant, analyst, researcher, manager ...).
ROLE_KIND = re.compile(r"\b(engineer\w*|scientist\w*|science|developer\w*)\b", re.I)
NOT_ROLE = re.compile(r"\b(intern|internship|trainee|trainer|teacher|tutor|faculty|instructor|mentor|qa|quality assurance|tester|apprentice|fresher|data engineer\w*|data analy\w*|"
                      r"business intelligence|bi developer|etl)\b", re.I)


def _total_years():
    try:
        from . import profile as prof
        return float(prof.load()["facts"]["total_experience_years"])
    except Exception:  # noqa: BLE001
        return YEARS


def exp_fits(text, have=None):
    """Experience asked must include YOUR experience (about 3.4 years) and must not demand 5+ years.
    '3-8 Yrs' yes · '2-7' yes · '2-5' yes · '2-4' yes · '0-3' no · '0-2' no · '5-10' no · unknown -> no."""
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
    t = title or ""
    return bool(ROLE_TOPIC.search(t)) and bool(ROLE_KIND.search(t)) and not NOT_ROLE.search(t)


def _group(cat):
    return cat if cat in MAIN else "other"


def _candidates(con, have):
    rows = con.execute(
        f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}) "
        "AND COALESCE(nk_keyskills,1)=1 AND COALESCE(nk_experience,1)=1", OPEN).fetchall()
    out = []
    for r in rows:
        grp = _group(companies.category_of(con, r["company"]))
        if not role_ok(r["title"]):
            continue
        # Experience not on the card (right-hand "Jobs you might be interested in"): check the job page first;
        # once checked, the page's experience must fit like any other job.
        exp_unknown = matcher.parse_experience(r["experience_text"] or "")[0] is None and r["verify_state"] != "verified"
        if not exp_unknown and (not exp_fits(r["experience_text"], have) or not title_ok(r["title"], r["experience_text"], have)):
            continue
        age = jobsmod.age_days(r)
        if age is None or age > TIERS[-1]:
            continue
        out.append((r, age, grp))
    out.sort(key=lambda x: (x[1], -(x[0]["match_pct"] or 0), x[0]["id"]))
    return out


def _age(r):
    a = jobsmod.age_days(r)
    return 99 if a is None else a


GREEN_SQL = "verify_state='verified' AND nk_keyskills=1 AND nk_experience=1"


def is_green(r):
    return r["verify_state"] == "verified" and r["nk_keyskills"] == 1 and r["nk_experience"] == 1


def shows(r, group):
    """Displayed in its section: Naukri shows ✓ Keyskills AND ✓ Work Experience (every section, C included)."""
    if not is_green(r):
        return False
    return True


def allocate(con, have=None):
    """Mark every candidate with its section (target_group) and queue order (group_rank)."""
    have = have if have is not None else _total_years()
    cands = _candidates(con, have)
    con.execute("UPDATE jobs SET target_group=NULL, group_rank=NULL WHERE target_group IS NOT NULL")
    rank = {g: 0 for g in TARGETS}
    for r, age, grp in cands:
        rank[grp] += 1
        con.execute("UPDATE jobs SET target_group=?, group_rank=? WHERE id=?", (grp, rank[grp], r["id"]))
    summary = group_counts(con)
    db.log(con, "allocate", None, summary)
    return summary


def _target(con, group):
    if group != "other":
        return TARGETS[group]
    return max(0, DAILY_TOTAL - sum(min(TARGETS[g], section_summary(con, g)["companies"]) for g in MAIN))


def section_summary(con, group):
    """The jobs shown in a section, using the freshness tiers, plus honest counts."""
    target = _target(con, group)
    rows = [r for r in con.execute("SELECT * FROM jobs WHERE target_group=? ORDER BY group_rank", (group,))]
    ok = [r for r in rows if shows(r, group)]
    window, shown = TIERS[0], []
    for window in TIERS:
        shown = [r for r in ok if _age(r) <= window]
        if len({r["company_norm"] for r in shown}) >= target:
            break
    # One job per company: the freshest; equal age -> higher weighted (AI) match -> lower id.
    score = {r[0]: r[1] for r in con.execute("SELECT job_id, score FROM job_analysis")}
    best = {}
    for r in sorted(shown, key=lambda r: (_age(r), -(score.get(r["id"]) or r["match_pct"] or 0), r["id"])):
        best.setdefault(r["company_norm"] or r["company"], r)
    hidden = len(shown) - len(best)
    shown = sorted(best.values(), key=lambda r: (_age(r), -(score.get(r["id"]) or 0)))
    if group == "other":
        shown = shown[:target]  # C only fills the gap left by A and B
    return {
        "group": group, "label": GROUP_LABEL[group], "target": target, "window_days": window,
        "companies": len(shown), "jobs": len(shown), "same_company_hidden": hidden,
        "to_verify": sum(1 for r in rows if r["verify_state"] != "verified"),
        "shortfall": max(0, target - len(shown)),
        "rows": shown,
    }


def group_counts(con):
    out = {g: {k: v for k, v in section_summary(con, g).items() if k != "rows"} for g in TARGETS}
    main_target = DAILY_TOTAL
    out["total"] = {"label": "Total", "target": main_target,
                    "companies": sum(out[g]["companies"] for g in TARGETS),
                    "jobs": sum(out[g]["jobs"] for g in TARGETS),
                    "to_verify": sum(out[g]["to_verify"] for g in TARGETS),
                    "shortfall": max(0, main_target - sum(out[g]["companies"] for g in TARGETS))}
    return out
