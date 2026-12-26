"""Daily 80-job allocation into three groups. Only real, open jobs are placed; if fewer exist, fewer are shown.

Group 1  foreign_mnc  30  Foreign MNC, posted within 3 days, experience 3+ years
Group 2  indian_mnc   30  Indian MNC, 3+ years; newest first: 1 day -> widen to 3 days if under 30
                          -> widen to 7 days only if still under 10
Group 3  established  20  any non-startup company of known type (Indian or foreign, incl. MNC jobs not
                          already placed), 3+ years, 3-day jobs before 7-day jobs

Never placed: applied, rejected, duplicates, startups, unknown company type, experience below 3 years,
and jobs Naukri has already confirmed as NOT matching (✗ Keyskills or ✗ Work Experience).
A job is placed in at most one group.
"""
from . import companies, db, jobs as jobsmod, matcher

TARGETS = {"foreign_mnc": 30, "indian_mnc": 30, "established": 20}
GROUP_LABEL = {"foreign_mnc": "Foreign MNC", "indian_mnc": "Indian MNC", "established": "Established companies"}
CANDIDATE_STATUSES = ("Discovered", "Shortlisted", "Saved", "Pending Approval", "Approved")
YEARS = 3.0


def exp_3plus(text, have=None):
    """Job's experience range must allow 3+ years: '3-8 Yrs' yes, '2-7 Yrs' yes, '0-2 Yrs' no, '8-12 Yrs' no
    (above your experience). Unknown range -> False (not shown until known)."""
    lo, hi = matcher.parse_experience(text or "")
    if lo is None:
        return False
    have = have if have is not None else YEARS
    if hi is not None and hi < YEARS:
        return False
    return lo <= max(have, YEARS)


def _candidates(con, have):
    rows = con.execute(
        f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(CANDIDATE_STATUSES))}) "
        "AND COALESCE(nk_keyskills,1)=1 AND COALESCE(nk_experience,1)=1", CANDIDATE_STATUSES).fetchall()
    out = []
    for r in rows:
        if not exp_3plus(r["experience_text"], have):
            continue
        age = jobsmod.age_days(r)
        if age is None or age > 7:
            continue
        cat = companies.category_of(con, r["company"])
        out.append((r, age, cat))
    # newest first; among equals, Naukri-verified eligible first, then higher match
    out.sort(key=lambda x: (x[1], 0 if x[0]["eligible"] else 1, -(x[0]["match_pct"] or 0), x[0]["id"]))
    return out


def allocate(con, have=None):
    """Recompute target_group / group_rank for all jobs. Returns per-group summary."""
    have = have if have is not None else _total_years()
    cands = _candidates(con, have)
    used, groups = set(), {g: [] for g in TARGETS}

    def take(group, pred, limit):
        for r, age, cat in cands:
            if len(groups[group]) >= limit:
                break
            if r["id"] in used or not pred(age, cat):
                continue
            groups[group].append(r["id"])
            used.add(r["id"])

    take("foreign_mnc", lambda a, c: c == "foreign_mnc" and a <= 3, TARGETS["foreign_mnc"])
    take("indian_mnc", lambda a, c: c == "indian_mnc" and a <= 1, TARGETS["indian_mnc"])
    widened = 1
    if len(groups["indian_mnc"]) < TARGETS["indian_mnc"]:
        widened = 3
        take("indian_mnc", lambda a, c: c == "indian_mnc" and a <= 3, TARGETS["indian_mnc"])
    if len(groups["indian_mnc"]) < 10:
        widened = 7
        take("indian_mnc", lambda a, c: c == "indian_mnc" and a <= 7, TARGETS["indian_mnc"])
    ok3 = ("est_indian", "est_foreign", "established", "foreign_mnc", "indian_mnc")
    take("established", lambda a, c: c in ok3 and a <= 3, TARGETS["established"])
    take("established", lambda a, c: c in ok3 and a <= 7, TARGETS["established"])

    con.execute("UPDATE jobs SET target_group=NULL, group_rank=NULL WHERE target_group IS NOT NULL")
    for g, ids in groups.items():
        for i, jid in enumerate(ids, 1):
            con.execute("UPDATE jobs SET target_group=?, group_rank=? WHERE id=?", (g, i, jid))
    summary = {g: {"target": TARGETS[g], "placed": len(ids)} for g, ids in groups.items()}
    summary["indian_mnc"]["freshness_days"] = widened
    summary["total"] = {"target": sum(TARGETS.values()), "placed": sum(len(v) for v in groups.values())}
    db.log(con, "allocate", None, summary)
    return summary


def _total_years():
    try:
        from . import profile as prof
        return float(prof.load()["facts"]["total_experience_years"])
    except Exception:  # noqa: BLE001
        return 3.4


def group_counts(con):
    """Dashboard cards: target, placed (discovered), verified, eligible – straight from the jobs table."""
    out = {}
    for g, t in TARGETS.items():
        r = con.execute("SELECT COUNT(*) n, SUM(verify_state='verified') v, SUM(eligible=1) e "
                        "FROM jobs WHERE target_group=?", (g,)).fetchone()
        out[g] = {"label": GROUP_LABEL[g], "target": t, "discovered": r["n"] or 0,
                  "verified": r["v"] or 0, "eligible": r["e"] or 0}
    out["total"] = {"label": "Total", "target": sum(TARGETS.values()),
                    **{k: sum(out[g][k] for g in TARGETS) for k in ("discovered", "verified", "eligible")}}
    return out
