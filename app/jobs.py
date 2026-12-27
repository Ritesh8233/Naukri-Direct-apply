"""Adding jobs with duplicate prevention, re-scoring, and parsing of captured Naukri pages."""
import datetime as dt
import json
import re
from urllib.parse import urlsplit

from . import companies, db, matcher, profile as prof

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
    if "@" in (job.get("company") or ""):   # a recruiter mailbox shown where the company should be: not a name
        job = {k: v for k, v in job.items() if k != "company"}
    job = {k: (v.strip() if isinstance(v, str) else v) for k, v in job.items() if not k.startswith("_")}
    job["naukri_job_id"] = job.get("naukri_job_id") or naukri_id(job.get("url"))
    job["posted_date"] = job.get("posted_date") or posted_from_id(job["naukri_job_id"])
    ex = find_existing(con, job)
    if ex:
        # Naukri's own match ticks (from a captured page) always refresh, even for known jobs.
        # Only values actually read overwrite: a failed re-read never wipes ticks verified earlier.
        ticks = {k: job[k] for k in NAUKRI_TICKS if job.get(k) not in (None, "")}
        for k in ("posted_text", "search_freshness", "search_company_type"):
            if job.get(k):
                ticks[k] = job[k]
        if job.get("posted_text") and job.get("posted_date"):
            ticks["posted_date"] = job["posted_date"]   # Naukri's own "Posted: x days ago" beats the ID date
        if ticks and ex["status"] not in ("Applied", "Rejected"):
            con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in ticks)} WHERE id=?", (*ticks.values(), ex["id"]))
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
        if job.get("source") == "capture" and job.get("company") and job["company"] != ex["company"]:
            upd["company"] = job["company"]
        if job.get("jd") and len(job["jd"]) > len(ex["jd"] or "") + 40:
            upd["jd"], upd["jd_source"] = job["jd"], job.get("jd_source", "")
        for k in ("app_method", "early_applicant"):
            if job.get(k) and job[k] != "unknown" and ex[k] != job[k]:
                upd[k] = job[k]
        if "company" in upd:
            upd["company_norm"] = companies.ensure(con, upd["company"]) or ""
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
                duplicate_of=dup["id"] if dup else None, status=status, updated_at=db.now(),
                notes=job.get("notes", ""), company_norm=companies.ensure(con, job.get("company", "")) or "",
                posted_text=job.get("posted_text"), search_freshness=job.get("search_freshness"),
                search_company_type=job.get("search_company_type"), **{k: job.get(k) for k in NAUKRI_TICKS})
    cur = con.execute(f"INSERT INTO jobs({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values()))
    jid = cur.lastrowid
    db.log(con, "job:discovered", jid, {"source": cols["source"], "duplicate_of": cols["duplicate_of"]})
    if dup:
        stats["duplicates_skipped"] = stats.get("duplicates_skipped", 0) + 1
        return jid, "duplicate"
    stats["new"] = stats.get("new", 0) + 1
    rescore(con, jid)
    return jid, "new"


NAUKRI_TICKS = ("nk_keyskills", "nk_experience", "nk_location", "nk_early", "nk_score_html")


def posted_from_id(jid):
    """Naukri job IDs start with the posting date: 261226007338 -> 2026-12-26."""
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{2})\d{6}", jid or "")
    if not m:
        return None
    try:
        d = dt.date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    age = (db.ist_now().date() - d).days
    return d.isoformat() if 0 <= age <= 120 else None


def mark_applied_external(con, job, evidence, stats=None):
    """A Naukri email says this job was already applied to (by the user or by Naukri's Neo agent).
    Record it as Applied so it is never suggested or applied to again."""
    stats = stats if stats is not None else {}
    job = {k: v for k, v in job.items() if not k.startswith("_")}
    job["naukri_job_id"] = job.get("naukri_job_id") or naukri_id(job.get("url"))
    ex = find_existing(con, job)
    if ex and ex["status"] == "Applied":
        return ex["id"]
    if ex:
        jid = ex["id"]
    else:
        jid, _ = add_job(con, job, {})
    con.execute("INSERT INTO applications(job_id,method,resume_ref,answers_json,approved_at,submitted_at,confirmation,"
                "status) VALUES(?,?,?,?,?,?,?,?)",
                (jid, "direct", "Naukri profile resume", "[]", None, job.get("first_seen") or db.now(), evidence, "Applied"))
    con.execute("UPDATE jobs SET notes=? WHERE id=?", ("Applied outside Career Manager. " + evidence, jid))
    db.set_status(con, jid, "Applied", evidence)
    stats["applied_recorded"] = stats.get("applied_recorded", 0) + 1
    return jid


_POSTED = re.compile(r"(\d+)\s*\+?\s*(day|week|month)s?\s+ago", re.I)


def posted_text_days(text):
    """Naukri's own "Posted" label ("2 days ago", "3+ weeks ago", "30+ days ago") as days, else None."""
    m = _POSTED.search(text or "")
    if not m:
        return 0 if re.search(r"just now|few hours|today|hours? ago|minutes? ago", text or "", re.I) else None
    n = int(m.group(1))
    return n * {"day": 1, "week": 7, "month": 30}[m.group(2).lower()]


def age_days(row):
    ref = row["posted_date"] or (row["first_seen"] or "")[:10]
    try:
        d = dt.date.fromisoformat(ref[:10])
        age = (db.ist_now().date() - d).days
    except ValueError:
        age = None
    # The job page's "Posted" label is Naukri's own word: a job it calls "3+ weeks ago" is never fresh,
    # even when the search card gave no date (then first_seen would make it look new).
    keys = row.keys() if hasattr(row, "keys") else row
    label = posted_text_days(row["posted_text"]) if "posted_text" in keys else None
    if label is not None and (age is None or label > age):
        age = label
    return age


def rescore(con, job_id, p=None):
    p = p or prof.load()
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    a = matcher.analyse(p, dict(row))
    # Naukri's own "Job match score" ticks, when captured from the job page, decide the indicators.
    nk = {"skills": row["nk_keyskills"], "experience": row["nk_experience"], "location": row["nk_location"]}
    a["naukri"] = {**nk, "early": row["nk_early"]}
    for part, v in nk.items():
        if v is not None:
            a[part]["resume_ok"] = a[part]["ok"]
            a[part]["ok"] = v
            a[part]["source"] = "Naukri job match score"
    # Rule: for a Naukri job, only Naukri's own Keyskills tick counts. Until the job page has been
    # checked, skills stay "not checked" (the resume-vs-email guess is kept only for reference).
    if "naukri.com/job-listings-" in (row["url"] or "") and nk["skills"] is None:
        a["skills"]["resume_ok"] = a["skills"]["ok"]
        a["skills"]["ok"] = None
        a["skills"]["source"] = "not checked on Naukri yet"
    if row["nk_early"] is not None:
        con.execute("UPDATE jobs SET early_applicant=? WHERE id=?", ("yes" if row["nk_early"] else "no", job_id))
    a["eligible"] = 1 if (a["skills"]["ok"] == 1 and a["experience"]["ok"] == 1) else 0
    if not a["eligible"]:
        a["overall"] = min(a["overall"], 40)  # never show a high % for a job that is not eligible
    if any(v is not None for v in nk.values()):
        no = [n for n, k in (("Keyskills", "skills"), ("Work Experience", "experience")) if nk[k] == 0]
        unk = [n for n, k in (("Keyskills", "skills"), ("Work Experience", "experience")) if nk[k] is None]
        a["reason"] = ("Eligible by Naukri's job match score (Keyskills ✓, Work Experience ✓)." if a["eligible"] else
                       ("Not eligible by Naukri's job match score: " + ", ".join(no) + " ✗." if no else
                        "NOT VERIFIED: Naukri's " + ", ".join(unk) + " tick could not be read.")
                       ) + " Resume-based view: " + a["reason"]
    # MATCH / NOT MATCH come only from Naukri's two decisive ticks; anything missing = NOT VERIFIED.
    if nk["skills"] is not None and nk["experience"] is not None:
        con.execute("UPDATE jobs SET verify_state='verified', verified_at=COALESCE(verified_at, ?) WHERE id=?",
                    (db.now(), job_id))
        a["verify_state"] = "verified"
    else:
        a["verify_state"] = row["verify_state"] if row["verify_state"] == "unreadable" else "unverified"
    age = age_days(row)
    bucket = "3d" if age is not None and age <= 3 else ("7d" if age is not None and age <= 7 else "old")
    con.execute("UPDATE jobs SET match_json=?, match_pct=?, skills_ok=?, exp_ok=?, loc_ok=?, eligible=?, bucket=?, "
                "updated_at=? WHERE id=?",
                (json.dumps(a, ensure_ascii=False), a["overall"], a["skills"]["ok"], a["experience"]["ok"],
                 a["location"]["ok"], a["eligible"], bucket, db.now(), job_id))
    return a


# ---------- parsing a Naukri job page captured by the bookmarklet ----------

NK_LABELS = {"early applicant": "nk_early", "keyskills": "nk_keyskills", "key skills": "nk_keyskills",
             "location": "nk_location", "work experience": "nk_experience"}
NK_NEG = re.compile(r"cross|close|unmatch|mismatch|not-?match|nomatch|unchecked|fail|grey|gray|disabled|error|\bred\b", re.I)
NK_POS = re.compile(r"check|tick|success|green|matched|\bmatch\b|done|valid|active", re.I)


def parse_match_score(score_html, ticks_json=None):
    """Naukri's 'Job match score' box -> {nk_keyskills: 1/0, ...}. The bookmarklet sends both the box HTML
    and, per label, the icon's class/colour as seen by the browser (ticks_json); the latter wins."""
    out = {}
    if ticks_json:
        try:
            for label, info in json.loads(ticks_json).items():
                col = NK_LABELS.get(label.strip().lower())
                if not col:
                    continue
                if isinstance(info, dict) and info.get("v") in (0, 1):  # decided in the browser (extension 1.2+)
                    out[col] = int(info["v"])
                    continue
                s = json.dumps(info)
                rgb = re.search(r"rgb\((\d+),\s*(\d+),\s*(\d+)", s)
                if rgb:
                    r, g, b = map(int, rgb.groups())
                    if g > 120 and g > r + 40 and g > b + 20:
                        out[col] = 1
                        continue
                    if abs(r - g) < 30 and abs(g - b) < 30:
                        out[col] = 0
                        continue
                if NK_NEG.search(s):
                    out[col] = 0
                elif NK_POS.search(s):
                    out[col] = 1
        except ValueError:
            pass
    if score_html and len(out) < 4:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(score_html, "html.parser")
        for el in soup.find_all(string=True):
            label = el.strip().lower()
            col = NK_LABELS.get(label)
            if not col or col in out:
                continue
            item = el.parent.parent if el.parent is not None and el.parent.parent is not None else el.parent
            attrs = " ".join(" ".join(v) if isinstance(v, list) else str(v)
                             for t in item.find_all(True) for k, v in t.attrs.items() if k in ("class", "src", "alt",
                                                                                              "aria-label", "fill",
                                                                                              "data-icon", "href"))
            if NK_NEG.search(attrs):
                out[col] = 0
            elif NK_POS.search(attrs):
                out[col] = 1
    if score_html:
        out["nk_score_html"] = score_html[:8000]
    return out


def parse_capture(url, h1, text, score_html="", ticks_json=""):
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
    # "Early Applicant" is always printed in the match-score box; only its tick (nk_early) says yes/no.
    job.update(parse_match_score(score_html, ticks_json))
    posted = re.search(r"Posted:\s*([^\n|]+)", t, re.I)
    if posted:
        job["posted_date"] = _relative_date(posted.group(1))
        job["posted_text"] = posted.group(1).strip()[:40]
    # Company: Naukri shows it on the line just under the title.
    if job["title"] and job["title"] in lines:
        i = lines.index(job["title"])
        for cand in lines[i + 1:i + 4]:
            if not re.search(r"\d+\s*(-|–)\s*\d+\s*yrs|reviews|^\d(\.\d)?$|₹|not disclosed", cand, re.I):
                job["company"] = cand
                break
    # Already applied (by you or by Naukri's Neo agent): Naukri swaps the Apply button for a green "Applied".
    for i, l in enumerate(lines):
        if l.lower().startswith("posted:"):
            if any(re.fullmatch(r"(already\s+)?applied", x, re.I) for x in lines[i:i + 6]):
                job["_applied"] = True
            break
    job["_type_tag"] = companies.tag_in(lines[lines.index(job["title"]):lines.index(job["title"]) + 14]) if job["title"] in lines else None
    # Location: first city line just under the title (the sidebar lists other jobs' cities further down).
    start = lines.index(job["title"]) if job["title"] in lines else 0
    city_re = _city_re()
    for cand in lines[start:start + 14]:
        if city_re.search(cand) and len(cand) < 120:
            job["location"] = cand.strip(" ,|")
            break
    ks = re.search(r"Key Skills\s*\n(.+?)(?:\n\s*(?:About company|Company Info|Similar jobs|Reviews)|$)", t, re.I | re.S)
    if ks:
        job["key_skills"] = ", ".join(l.strip() for l in ks.group(1).splitlines() if 0 < len(l.strip()) < 40)[:1500]
    jd = re.search(r"Job description\s*\n(.+?)(?:\n\s*(?:About company|Company Info|Similar jobs)|$)", t, re.I | re.S)
    job["jd"] = (jd.group(1) if jd else t)[:20000].strip()
    return job


def _city_re():
    return re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(c) for c in matcher.CITIES) + r")(?![A-Za-z])", re.I)


def _is_place(s):
    """A location line ("Pune", "Hybrid - Pune, Chennai", "Mumbai (All Areas)", "Remote"), not a company."""
    rest = re.sub(r"^(hybrid|remote|work from home|wfh|on-?site)\b\s*-?\s*", "", (s or "").strip(), flags=re.I)
    if not rest:
        return True
    rest = _city_re().sub(" ", rest)
    rest = re.sub(r"\b(all areas|ncr|india|pan india|and|or)\b|[(),/|&+-]", " ", rest, flags=re.I)
    return not rest.strip()


POSTED_RE = re.compile(r"(\d+\+?\s*days?\s*ago|today|just now|few hours? ago|\d+\s*hours?\s*ago)", re.I)


def parse_search_card(url, title, text):
    """One job card from a Naukri search-results page that YOU opened. Only what the card shows:
    title, company, experience, location, posted date. Skills are NOT guessed from the card –
    Naukri's own ticks on the job page decide that."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    title = (title or "").strip()
    job = {"url": url, "naukri_job_id": naukri_id(url), "title": title, "source": "search",
           "jd_source": "naukri-search"}
    job["_type_tag"] = companies.tag_in(lines)
    m = matcher.EXP_RANGE.search(text or "")
    if m:
        job["experience_text"] = m.group(0)
    start = lines.index(title) + 1 if title in lines else 0
    for cand in lines[start:start + 4]:
        if _is_place(cand):
            break                                   # reached the location line: the card shows no company
        if not re.search(r"\d+\s*(-|–)\s*\d+\s*yrs|reviews?$|^\d(\.\d)?$|₹|not disclosed|^\d+$", cand, re.I):
            if not re.search(r"(\.\.\.|…)$", cand):   # cut-off name on a suggestion card
                job["company"] = cand
            break
    city_re = _city_re()
    for cand in lines[start:]:
        if city_re.search(cand) and len(cand) < 120:
            job["location"] = cand.strip(" ,|")
            break
    for cand in lines:
        if len(cand) < 25 and POSTED_RE.search(cand):
            job["posted_date"] = _relative_date(cand)
            job["posted_text"] = cand.strip()[:40]
            break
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
