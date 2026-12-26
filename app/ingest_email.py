"""Reads Naukri emails from the user's own Gmail (IMAP, app password) and extracts jobs.
This never logs in to, or fetches pages from, naukri.com.

Email kinds handled (Naukri wraps links in a tr.naukri.com tracker; the real URL is its `redirect` param):
  * job alerts / suggestions   -> job-listings-<slug>-<jobId>             -> new job
  * "You applied for N jobs"   -> job-listings-<jobId>?utm_source=appliedJD -> ALREADY APPLIED
  * Neo "daily update"         -> job-apply-agent?notifType=auto_applied_job&jobId= -> ALREADY APPLIED (by Neo)
  * Neo "Early Alert"          -> job-apply-agent?notifType=new_job&jobId=  -> new job, early applicant
  * recruiter invite "✉️ Job"  -> no public job id; the full JD is in the email body -> new job
"""
import datetime as dt
import email
import email.utils
import hashlib
import imaplib
import re
from email.header import decode_header, make_header
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup

from . import db, jobs, matcher

CITY_RE = re.compile(r"(?<![a-z])(" + "|".join(re.escape(c) for c in matcher.CITIES) + r")(?![a-z])", re.I)
EXP_LINE = re.compile(r"\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*(?:yrs?|years?)|\d+\+?\s*(?:yrs?|years?)|entry level|fresher", re.I)
SAL_LINE = re.compile(r"₹|lpa|lacs?|lakhs?|not disclosed", re.I)
JUNK = re.compile(r"^(null|\d(\.\d)?|\d+ reviews?|apply|apply now|view|view job|read more|get app|new|hot job|"
                  r"early applicant|track application|track applications|save|share)$", re.I)
FOOTER = re.compile(r"^(applies are a click away|you have received this mail|you are receiving this e-?mail|unsubscribe|"
                    r"industry type|similar jobs for you|view all recommendations|boost your hiring)", re.I)


def _candidate_urls(a):
    """The real destination first (a tracker's `redirect` / `u` / `url` param), then the raw link."""
    h = a.get("href", "")
    out = []
    q = parse_qs(urlsplit(h).query)
    for key in ("redirect", "u", "url", "target"):
        for v in q.get(key, []):
            out += [v, unquote(v)]
    return out + [h, unquote(h)]


def _real_url(a):
    """First candidate that is not a click tracker."""
    for u in _candidate_urls(a):
        net = urlsplit(u).netloc.lower()
        if net and not net.startswith(("tr.", "click.", "dl.")):
            return u
    return a.get("href", "")


def _job_ref(a):
    """(job_id, slug, kind) for a link, kind in new|applied|early|applied_neo; or None."""
    cands = _candidate_urls(a)
    for u in cands:  # pass 1: proper URL paths, destination first
        sp = urlsplit(u)
        q = parse_qs(sp.query)
        if "job-apply-agent" in sp.path and q.get("jobId"):
            nt = (q.get("notifType") or [""])[0]
            return q["jobId"][0], "", ("applied_neo" if "applied" in nt else "early")
        m = jobs.JOB_ID_RE.search(sp.path)
        if m:
            src = (q.get("utm_source") or q.get("src") or [""])[0].lower()
            return m.group(2), m.group(1), ("applied" if src == "appliedjd" else "new")
    for u in cands:  # pass 2: id buried somewhere in an unknown tracker
        m = jobs.JOB_ID_RE.search(u)
        if m:
            return m.group(2), m.group(1), ("applied" if "appliedjd" in u.lower() else "new")
    return None


def _lines(node):
    return [l.strip() for l in node.get_text("\n").splitlines() if l.strip()]


def _clean(lines):
    return [l for l in lines if not JUNK.match(l)]


def _fields(lines):
    """Pick experience / salary / location / skills / company out of a job's short text lines."""
    f = {}
    rest = []
    for l in lines:
        if "experience_text" not in f and EXP_LINE.search(l) and len(l) < 40:
            f["experience_text"] = EXP_LINE.search(l).group(0)
        elif "salary" not in f and SAL_LINE.search(l) and len(l) < 60:
            f["salary"] = l
        elif "location" not in f and CITY_RE.search(l) and len(l) < 90:
            f["location"] = l.strip("()")
        elif re.search(r"posted|ago$", l, re.I) and len(l) < 40:
            f["posted_date"] = jobs._relative_date(l)
        else:
            rest.append(l)
    sk = [l for l in rest if l.count(",") >= 2 and len(l) > 15]
    if sk:
        f["key_skills"] = max(sk, key=len)[:600].strip("()")
    return f, rest


def _anchor_job(a, ref, received_iso, subject):
    jid, slug, kind = ref
    raw = _lines(a)
    lines = _clean(raw)
    job = {"naukri_job_id": jid, "first_seen": received_iso, "source": "email", "jd_source": "naukri-email",
           "url": f"https://www.naukri.com/job-listings-{slug + '-' if slug else ''}{jid}", "_kind": kind}
    if any(l.lower() == "early applicant" for l in raw):
        job["early_applicant"] = "yes"
    if lines:
        job["title"] = lines[0][:150]
        f, rest = _fields(lines[1:])
        job.update(f)
        if rest and not rest[0].count(",") >= 2:
            job["company"] = rest[0][:100]
    if not job.get("title") and slug:
        job["title"] = re.sub(r"-\d+-to-\d+-years?$", "", slug).replace("-", " ").title()[:120]
    if not job.get("experience_text"):
        m = re.search(r"(\d+)-to-(\d+)-years?", slug)
        if m:
            job["experience_text"] = f"{m.group(1)}-{m.group(2)} Yrs"
    if not job.get("location") and slug:
        m = CITY_RE.search(slug.replace("-", " "))
        if m:
            job["location"] = m.group(1).title()
    job["jd"] = "\n".join(lines)[:3000]
    return job


def _neo_early(text_lines, jid, received_iso):
    """Neo Early Alert body: ... 'Early apply ends at 6 AM' / title / company / location / experience."""
    i = next((k for k, l in enumerate(text_lines) if l.lower().startswith("early apply ends")), None)
    block = text_lines[i + 1:i + 6] if i is not None else []
    block = [l for l in block if not JUNK.match(l)]
    job = {"naukri_job_id": jid, "url": f"https://www.naukri.com/job-listings-{jid}", "first_seen": received_iso,
           "source": "email", "jd_source": "naukri-email", "early_applicant": "yes", "_kind": "early"}
    if block:
        job["title"] = block[0]
        f, rest = _fields(block[1:])
        job.update(f)
        if rest:
            job["company"] = rest[0]
    job["jd"] = "\n".join(block)
    return job


def _neo_applied(text_lines, jid, received_iso):
    """'Your application for' / title / 'at' / company / ', Location has been submitted.'"""
    job = {"naukri_job_id": jid, "url": f"https://www.naukri.com/job-listings-{jid}", "first_seen": received_iso,
           "source": "email", "jd_source": "naukri-email", "_kind": "applied_neo"}
    i = next((k for k, l in enumerate(text_lines) if l.lower().startswith("your application for")), None)
    if i is not None:
        seg = text_lines[i + 1:i + 6]
        if seg:
            job["title"] = seg[0]
        if "at" in [s.lower() for s in seg]:
            k = [s.lower() for s in seg].index("at")
            if k + 1 < len(seg):
                job["company"] = seg[k + 1]
            if k + 2 < len(seg):
                job["location"] = re.sub(r"^,\s*|\s*has been submitted\.?$", "", seg[k + 2]).strip()
    return job


def _recruiter_invite(text_lines, apply_href, msg_id, received_iso):
    """'Posted by <company>' / title / location / exp / salary / mode / skills ... 'Job description' ..."""
    i = next((k for k, l in enumerate(text_lines) if l.lower().startswith("posted by ")), None)
    if i is None:
        return None
    company = text_lines[i][len("posted by "):].strip()
    head = []
    for l in text_lines[i + 1:i + 9]:
        if l.lower() in ("apply now",) or "job description" in l.lower():
            break
        head.append(l)
    if not head:
        return None
    m = re.search(r"[?&](?:mid|rdxMsgId)=(\d+)", apply_href or "")
    # The mail id is shared by different invites, so the job's own company+title is part of the identity.
    who = hashlib.sha1(f"{company}|{head[0]}".lower().encode()).hexdigest()[:6]
    ident = "nvite-" + (m.group(1) if m else hashlib.sha1(msg_id.encode()).hexdigest()[:12]) + "-" + who
    job = {"naukri_job_id": ident, "url": apply_href or "", "first_seen": received_iso, "source": "email",
           "jd_source": "naukri-email", "company": company, "title": head[0], "app_method": "direct",
           "_kind": "new", "notes": "Recruiter invite (Nvite) from Naukri email."}
    f, _ = _fields(head[1:])
    job.update(f)
    jd_start = next((k for k, l in enumerate(text_lines) if "job description" in l.lower()), None)
    body = []
    if jd_start is not None:
        for l in text_lines[jd_start + 1:]:
            if FOOTER.match(l):
                break
            body.append(l)
    job["jd"] = "\n".join(head + [""] + body)[:20000]
    return job


def parse_email(subject, html, received_iso, msg_id=""):
    """Returns a list of job dicts; each has _kind in new|early|applied|applied_neo."""
    soup = BeautifulSoup(html, "html.parser")
    text_lines = [l.strip() for l in soup.get_text("\n").splitlines() if l.strip()]
    s = subject.lower()
    out = {}
    refs = []
    for a in soup.find_all("a", href=True):
        r = _job_ref(a)
        if r:
            refs.append((a, r))

    if s.startswith("neo early alert") or (refs and all(r[2] == "early" for _, r in refs)):
        for _, r in refs[:1]:
            out[r[0]] = _neo_early(text_lines, r[0], received_iso)
        return list(out.values())
    if "applied by your ai agent" in s or any(r[2] == "applied_neo" for _, r in refs):
        for _, r in refs:
            if r[2] == "applied_neo":
                out[r[0]] = _neo_applied(text_lines, r[0], received_iso)
        return list(out.values())
    if subject.startswith("✉️") or "invited to apply" in " ".join(text_lines[:8]).lower():
        apply = next((a["href"] for a in soup.find_all("a", href=True)
                      if a.get_text(" ", strip=True).lower() == "apply now"), "")
        apply = _real_url({"href": apply}) if apply else ""
        j = _recruiter_invite(text_lines, apply, msg_id or subject, received_iso)
        return [j] if j else []

    for a, r in refs:  # alerts, suggestions, "You applied for N jobs"
        jid = r[0]
        cand = _anchor_job(a, r, received_iso, subject)
        prev = out.get(jid)
        if prev is None or len(cand.get("jd", "")) > len(prev.get("jd", "")) or r[2] == "applied":
            if prev and prev["_kind"] == "applied":
                cand["_kind"] = "applied"
            out[jid] = cand
    return list(out.values())


# Kept for the smoke test / older callers.
def parse_alert_html(html, received_iso, subject="Job alert"):
    return [j for j in parse_email(subject, html, received_iso) if j["_kind"] != "applied"]


def _text(msg):
    html, plain = None, None
    for part in msg.walk():
        ct = part.get_content_type()
        if ct == "text/html" and html is None:
            html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        elif ct == "text/plain" and plain is None:
            plain = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
    if html is None and plain:
        html = "<pre>" + re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', plain) + "</pre>"
    return html or ""


def ingest_one(con, j, subject, stats):
    kind = j.pop("_kind", "new")
    if kind in ("applied", "applied_neo"):
        who = "Naukri Neo AI agent" if kind == "applied_neo" else "you on Naukri"
        jobs.mark_applied_external(con, j, f"Applied by {who} – email: {subject[:120]}", stats)
    else:
        jobs.add_job(con, j, stats)


def fetch(con, user, app_password, days=8, stats=None):
    """Returns number of emails processed. Raises on login failure (reported by the caller)."""
    stats = stats if stats is not None else {}
    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=60)
    try:
        imap.login(user, app_password)
        imap.select('"[Gmail]/All Mail"', readonly=True)
        since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = imap.search(None, f'(FROM "naukri.com" SINCE {since})')
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        processed = 0
        for num in ids:
            typ, hdr = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
            mid = email.message_from_bytes(hdr[0][1]).get("Message-ID", "").strip() or f"num-{num.decode()}"
            if con.execute("SELECT 1 FROM processed_emails WHERE message_id=?", (mid,)).fetchone():
                continue
            typ, raw = imap.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(raw[0][1])
            subject = str(make_header(decode_header(msg.get("Subject", "")))).replace("\n", " ").strip()
            try:
                received = email.utils.parsedate_to_datetime(msg.get("Date")).astimezone(dt.timezone.utc)
            except Exception:
                received = dt.datetime.now(dt.timezone.utc)
            found = parse_email(subject, _text(msg), received.replace(microsecond=0).isoformat(), mid)
            for j in found:
                ingest_one(con, j, subject, stats)
            stats["email_jobs_seen"] = stats.get("email_jobs_seen", 0) + len(found)
            con.execute("INSERT INTO processed_emails VALUES(?,?,?,?)",
                        (mid, received.isoformat(), subject[:200], len(found)))
            con.commit()
            processed += 1
        return processed
    finally:
        try:
            imap.logout()
        except Exception:
            pass
