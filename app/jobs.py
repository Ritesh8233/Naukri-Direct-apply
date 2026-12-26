"""Adding jobs with duplicate prevention, re-scoring, and parsing of captured Naukri pages."""
import datetime as dt
import json
import re
from urllib.parse import urlsplit

from . import db, matcher, profile as prof

JOB_ID_RE = re.compile(r"job-listings-([a-z0-9\-]*?)-?(\d{9,14})(?:\b|$)", re.I)
ACTIVE_LIKE = ("Shortlisted", "Saved", "Pending Approval", "Approved", "Submitting", "Applied", "Failed")


def naukri_id(url):
    if not url:
        return None
    m = JOB_ID_RE.search(url)
    if m:
        return m.group(2)
    m = re.search(r"[?&]jobId=(\d{6,14})", url)
    return m.group(1) if m else None


def norm_url(url):
    if not url:
        return None
    u = urlsplit(url.strip())
    if not u.netloc:
        return None
    return (u.netloc.lower().replace("www.", "") + u.path.rstrip("/")).lower()


def find_existing(con, job):
    jid = job.get("naukri_job_id") or naukri_id(job.get("url"))
    if jid:
        r = con.execute("SELECT * FROM jobs WHERE naukri_job_id=?", (jid,)).fetchone()
        if r:
            return r
    nu = norm_url(job.get("url"))
    if nu:
        r = con.execute("SELECT * FROM jobs WHERE url_norm=?", (nu,)).fetchone()
        if r:
            return r
    return None


def add_job(con, job, stats=None):
    """Insert a job unless it is already known. Returns (job_id, outcome).
    outcome: new | updated | already_applied | rejected_before | known | duplicate"""
    stats = stats if stats is not None else {}
    job = {k: (v.strip() if isinstance(v, str) else v) for k, v in job.items()}
    job["naukri_job_id"] = job.get("naukri_job_id") or naukri_id(job.get("url"))
    ex = find_existing(con, job)
    if ex:
        if ex["status"] == "Applied":
            stats["already_applied_skipped"] = stats.get("already_applied_skipped", 0) + 1
            return ex["id"], "already_applied"
        if ex["status"] == "Rejected":
            stats["rejected_skipped"] = stats.get("rejected_skipped", 0) + 1
            return ex["id"], "rejected_before"
        # Fill in anything we did not know before (e.g. full JD captured later).
        upd = {}
        for k in ("company", "title", "location", "experience_text", "salary", "employment_type", "posted_date",
                  "key_skills", "company_apply_url"):
            if job.get(k) and not ex[k]:
                upd[k] = job[k]
        if job.get("jd") and len(job["jd"]) > len(ex["jd"] or "") + 40:
            upd["jd"], upd["jd_source"] = job["jd"], job.get("jd_source", "")
        for k in ("app_method", "early_applicant"):
            if job.get(k) and job[k] != "unknown" and ex[k] != job[k]:
                upd[k] = job[k]
        if upd:
            upd["updated_at"] = db.now()
            con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), ex["id"]))
            db.log(con, "job:updated", ex["id"], list(upd))
            return ex["id"], "updated"
        stats["known_skipped"] = stats.get("known_skipped", 0) + 1
        return ex["id"], "known"

    fp = matcher.fingerprint(job)
    dup = None
    if fp.count("|") == 2 and not fp.startswith("|") and "||" not in fp:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=45)).isoformat()
        dup = con.execute("SELECT id, status FROM jobs WHERE fingerprint=? AND (first_seen>=? OR status IN (%s)) "
                          "ORDER BY id LIMIT 1" % ",".join("?" * len(ACTIVE_LIKE)),
                          (fp, since, *ACTIVE_LIKE)).fetchone()
    status = "Duplicate Skipped" if dup else "Discovered"
    cols = dict(naukri_job_id=job.get("naukri_job_id"), url=job.get("url"), url_norm=norm_url(job.get("url")),
                company=job.get("company", ""), title=job.get("title", ""), location=job.get("location", ""),
                experience_text=job.get("experience_text", ""), salary=job.get("salary", ""),
                employment_type=job.get("employment_type", ""), posted_date=job.get("posted_date"),
                first_seen=job.get("first_seen") or db.now(), source=job.get("source", "manual"),
                jd=job.get("jd", ""), jd_source=job.get("jd_source", ""), key_skills=job.get("key_skills", ""),
                app_method=job.get("app_method", "unknown"), company_apply_url=job.get("company_apply_url", ""),
                early_applicant=job.get("early_applicant", "unknown"), fingerprint=fp,
                duplicate_of=dup["id"] if dup else None, status=status, updated_at=db.now())
    cur = con.execute(f"INSERT INTO jobs({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values()))
    jid = cur.lastrowid
    db.log(con, "job:discovered", jid, {"source": cols["source"], "duplicate_of": cols["duplicate_of"]})
    if dup:
        stats["duplicates_skipped"] = stats.get("duplicates_skipped", 0) + 1
        return jid, "duplicate"
    stats["new"] = stats.get("new", 0) + 1
    rescore(con, jid)
    return jid, "new"


def age_days(row):
    ref = row["posted_date"] or (row["first_seen"] or "")[:10]
    try:
        d = dt.date.fromisoformat(ref[:10])
    except ValueError:
        return None
    return (db.ist_now().date() - d).days


def rescore(con, job_id, p=None):
    p = p or prof.load()
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    a = matcher.analyse(p, dict(row))
    age = age_days(row)
    bucket = "3d" if age is not None and age <= 3 else ("7d" if age is not None and age <= 7 else "old")
    con.execute("UPDATE jobs SET match_json=?, match_pct=?, skills_ok=?, exp_ok=?, loc_ok=?, eligible=?, bucket=?, "
                "updated_at=? WHERE id=?",
                (json.dumps(a, ensure_ascii=False), a["overall"], a["skills"]["ok"], a["experience"]["ok"],
                 a["location"]["ok"], a["eligible"], bucket, db.now(), job_id))
    return a


# ---------- parsing a Naukri job page captured by the bookmarklet ----------

def parse_capture(url, h1, text):
    t = text or ""
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    job = {"url": url, "naukri_job_id": naukri_id(url), "title": (h1 or "").strip(), "source": "capture",
           "jd_source": "naukri-page"}
    m = matcher.EXP_RANGE.search(t)
    if m:
        job["experience_text"] = m.group(0)
    sal = re.search(r"(₹\s?[\d.,]+\s*(?:-|–|to)\s*[\d.,]+\s*(?:Lacs|Lakhs?|LPA|PA)[^\n]*|Not Disclosed)", t, re.I)
    if sal:
        job["salary"] = sal.group(1).strip()
    if re.search(r"apply on company site", t, re.I):
        job["app_method"] = "company"
    elif re.search(r"^\s*apply\s*$", t, re.I | re.M):
        job["app_method"] = "direct"
    job["early_applicant"] = "yes" if re.search(r"early applicant", t, re.I) else "unknown"
    posted = re.search(r"Posted:\s*([^\n|]+)", t, re.I)
    if posted:
        job["posted_date"] = _relative_date(posted.group(1))
    # Company: Naukri shows it on the line just under the title.
    if job["title"] and job["title"] in lines:
        i = lines.index(job["title"])
        for cand in lines[i + 1:i + 4]:
            if not re.search(r"\d+\s*(-|–)\s*\d+\s*yrs|reviews|^\d(\.\d)?$|₹|not disclosed", cand, re.I):
                job["company"] = cand
                break
    for city in matcher.CITIES:
        mm = re.search(r"(?<![A-Za-z])" + re.escape(city) + r"(?![A-Za-z])[^\n]{0,60}", t, re.I)
        if mm and len(mm.group(0)) < 90:
            job["location"] = mm.group(0).strip(" ,|")
            break
    ks = re.search(r"Key Skills\s*\n(.+?)(?:\n\s*(?:About company|Company Info|Similar jobs|Reviews)|$)", t, re.I | re.S)
    if ks:
        job["key_skills"] = ", ".join(l.strip() for l in ks.group(1).splitlines() if 0 < len(l.strip()) < 40)[:1500]
    jd = re.search(r"Job description\s*\n(.+?)(?:\n\s*(?:About company|Company Info|Similar jobs)|$)", t, re.I | re.S)
    job["jd"] = (jd.group(1) if jd else t)[:20000].strip()
    return job


def _relative_date(s):
    s = s.strip().lower()
    today = db.ist_now().date()
    if "today" in s or "just now" in s or "few hours" in s or "hour" in s:
        return today.isoformat()
    m = re.search(r"(\d+)\+?\s*day", s)
    if m:
        return (today - dt.timedelta(days=int(m.group(1)))).isoformat()
    return None
