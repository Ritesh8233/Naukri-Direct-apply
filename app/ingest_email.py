"""Reads Naukri job-alert emails from the user's own Gmail (IMAP, app password) and extracts jobs.
This never logs in to, or fetches pages from, naukri.com."""
import datetime as dt
import email
import email.utils
import imaplib
import re
from email.header import decode_header, make_header
from urllib.parse import unquote

from bs4 import BeautifulSoup

from . import db, jobs, matcher

CITY_RE = re.compile(r"(?<![a-z])(" + "|".join(re.escape(c) for c in matcher.CITIES) + r")(?![a-z])", re.I)
EXP_LINE = re.compile(r"\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*(?:yrs?|years?)|\d+\+?\s*(?:yrs?|years?)", re.I)
NOISE = re.compile(r"^(apply|apply now|view job|view( all)? jobs?|view details|see all|save|share|unsubscribe|"
                   r"\d+(\.\d)?|reviews?|\d+ reviews?|new|hot job|easy apply)$", re.I)


def _all_hrefs(a):
    href = a.get("href", "")
    once = unquote(href)
    return href + " " + once + " " + unquote(once)


def parse_alert_html(html, received_iso):
    soup = BeautifulSoup(html, "html.parser")
    by_id = {}
    for a in soup.find_all("a", href=True):
        hrefs = _all_hrefs(a)
        m = jobs.JOB_ID_RE.search(hrefs)
        if not m:
            continue
        jid, slug = m.group(2), m.group(1)
        rec = by_id.setdefault(jid, {"slug": slug, "anchors": []})
        txt = a.get_text(" ", strip=True)
        if txt and not NOISE.match(txt):
            rec["anchors"].append((txt, a))
    out = []
    for jid, rec in by_id.items():
        job = {"naukri_job_id": jid, "url": f"https://www.naukri.com/job-listings-{rec['slug']}-{jid}".replace("--", "-"),
               "source": "email", "jd_source": "naukri-email", "first_seen": received_iso}
        # Title = the longest meaningful link text for this job.
        anchors = sorted(rec["anchors"], key=lambda x: -len(x[0]))
        title_a = anchors[0][1] if anchors else None
        job["title"] = anchors[0][0][:150] if anchors else _title_from_slug(rec["slug"])
        block_lines = _job_block_lines(title_a, jid) if title_a else []
        job.update(_fields_from_lines(block_lines, job["title"]))
        if not job.get("experience_text"):
            m = re.search(r"(\d+)-to-(\d+)-years?", rec["slug"])
            if m:
                job["experience_text"] = f"{m.group(1)}-{m.group(2)} Yrs"
        if not job.get("location"):
            m = CITY_RE.search(rec["slug"].replace("-", " "))
            if m:
                job["location"] = m.group(1).title()
        job["jd"] = "\n".join(block_lines)[:5000]
        out.append(job)
    return out


def _job_block_lines(anchor, jid):
    """Largest ancestor of the title link that contains no OTHER job's link."""
    best = anchor
    node = anchor
    for _ in range(12):
        node = node.parent
        if node is None or node.name in ("body", "html", "[document]"):
            break
        ids = set()
        for a in node.find_all("a", href=True):
            m = jobs.JOB_ID_RE.search(_all_hrefs(a))
            if m:
                ids.add(m.group(2))
        if ids - {jid}:
            break
        best = node
    return [l.strip() for l in best.get_text("\n").splitlines() if l.strip() and not NOISE.match(l.strip())]


def _fields_from_lines(lines, title):
    f = {}
    rest = [l for l in lines if l != title]
    for l in rest:
        if "experience_text" not in f and EXP_LINE.search(l) and len(l) < 40:
            f["experience_text"] = EXP_LINE.search(l).group(0)
        elif "salary" not in f and re.search(r"₹|lpa|lacs|lakhs|not disclosed", l, re.I) and len(l) < 60:
            f["salary"] = l
        elif "location" not in f and CITY_RE.search(l) and len(l) < 80:
            f["location"] = l
        elif "posted" not in f and re.search(r"(\d+\s*days?|today|hours?)\s*ago|posted", l, re.I) and len(l) < 40:
            f["posted"] = l
            f["posted_date"] = jobs._relative_date(l)
    f.pop("posted", None)
    if re.search(r"early applicant", "\n".join(lines), re.I):
        f["early_applicant"] = "yes"
    for l in rest:  # company: first plain line that is not one of the fields above
        if l not in f.values() and not re.fullmatch(r"early applicant", l, re.I) and not EXP_LINE.search(l) and not CITY_RE.fullmatch(l) and 2 < len(l) < 70 \
                and not re.search(r"₹|lpa|ago|posted|skills?:", l, re.I):
            f["company"] = l
            break
    sk = [l for l in rest if ("," in l or "•" in l or "|" in l) and len(l) > 15 and not CITY_RE.search(l)]
    if sk:
        f["key_skills"] = max(sk, key=len)[:600]
    return f


def _title_from_slug(slug):
    s = re.sub(r"-\d+-to-\d+-years?$", "", slug)
    return s.replace("-", " ").title()[:120]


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
            subject = str(make_header(decode_header(msg.get("Subject", ""))))
            try:
                received = email.utils.parsedate_to_datetime(msg.get("Date")).astimezone(dt.timezone.utc)
            except Exception:
                received = dt.datetime.now(dt.timezone.utc)
            found = parse_alert_html(_text(msg), received.replace(microsecond=0).isoformat())
            for j in found:
                jobs.add_job(con, j, stats)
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
