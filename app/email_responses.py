"""Employer replies (opt-in: setting email:responses = true).
Looks at recent Gmail messages whose SUBJECT reads like an application response and that name a
company you applied to. Only the subject, the message id and the job link are stored, never the body.
Nothing changes a job's state by itself: each match becomes a 'needs_user' task that you confirm
in the Control center (no unverified success is ever reported)."""
import datetime as dt
import email
import email.utils
import imaplib
import re
from email.header import decode_header, make_header

from . import db

KINDS = [
    ("offer", r"\boffer letter\b|\bjob offer\b|\boffer of employment\b"),
    ("interview", r"\binterview\b|\bschedul\w+ (a )?(call|discussion)\b|\bnext round\b"),
    ("assessment", r"\bassessment\b|\bcoding (test|challenge)\b|\bhackerrank\b|\btest link\b"),
    ("rejection", r"\bregret\b|\bunfortunately\b|\bnot (been )?(selected|shortlisted)\b|\bother candidates\b"),
]
SUBJECT_HINT = re.compile(r"application|interview|offer|assessment|candidature|regret|shortlist|role|position", re.I)


def classify(subject):
    s = (subject or "").lower()
    for kind, rx in KINDS:
        if re.search(rx, s):
            return kind
    return None


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def match_job(con, subject, sender):
    hay = " " + _norm(subject) + " " + _norm(sender) + " "
    rows = con.execute("SELECT id, company, title FROM jobs WHERE status IN ('Applied','Interview','Offer') "
                       "AND company!=''").fetchall()
    hits = [r for r in rows if len(_norm(r["company"])) >= 3 and f" {_norm(r['company'])} " in hay]
    return hits[0] if len(hits) == 1 else None  # ambiguous company -> no guess


def record(con, message_id, subject, sender):
    kind = classify(subject)
    if not kind:
        return None
    job = match_job(con, subject, sender)
    if not job:
        return None
    if con.execute("SELECT 1 FROM email_links WHERE message_id=? AND job_id=?", (message_id, job["id"])).fetchone():
        return None
    con.execute("INSERT INTO email_links(message_id,job_id,kind,subject,ts) VALUES(?,?,?,?,?)",
                (message_id, job["id"], kind, subject[:200], db.now()))
    con.execute("INSERT INTO agent_tasks(kind,job_id,state,result,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("confirm_" + kind, job["id"], "needs_user",
                 f"E-mail '{subject[:150]}' looks like a {kind} for {job['title']} – {job['company']}. Confirm?",
                 db.now(), db.now()))
    return kind


def scan(con, user, app_password, days=14):
    found = 0
    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=60)
    try:
        imap.login(user, app_password)
        imap.select("INBOX", readonly=True)
        since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = imap.search(None, f"(SINCE {since})")
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        for num in ids[-400:]:
            typ, hdr = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT FROM)])")
            msg = email.message_from_bytes(hdr[0][1])
            subject = str(make_header(decode_header(msg.get("Subject", "")))).replace("\n", " ").strip()
            if not SUBJECT_HINT.search(subject):
                continue
            sender = str(make_header(decode_header(msg.get("From", ""))))
            if "naukri.com" in sender.lower():
                continue
            mid = msg.get("Message-ID", "").strip() or f"num-{num.decode()}"
            if record(con, mid, subject, sender):
                found += 1
        return found
    finally:
        try:
            imap.logout()
        except Exception:
            pass
