"""Dashboard. Nothing is submitted without your approval: you apply yourself on Naukri / the
company site, or (Naukri Direct Apply only) the extension applies for the jobs you approved for auto-apply."""
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import secrets as pysecrets
import subprocess
import sys
from functools import wraps
from urllib.parse import quote

from flask import (Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for)
from werkzeug.security import check_password_hash

from . import (allocate, autoapply, companies, config, db, jobs as jobsmod, matcher, profile as prof, resume_pdf,
               screening, workflow)

app = Flask(__name__)
_sec = config.secrets()
app.secret_key = _sec.get("FLASK_SECRET") or pysecrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=dt.timedelta(days=14), MAX_CONTENT_LENGTH=12 * 1024 * 1024)

STATUSES = workflow.STATES
# Every dashboard tab shows ONLY jobs where Naukri itself showed ✓ Keyskills AND ✓ Work Experience.
# Jobs still to check, ✗ jobs, expired and duplicates are never listed (only the "to check" count is shown).
GREEN = "verify_state='verified' AND nk_keyskills=1 AND nk_experience=1"
VIEWS = {
    "pending": ("Pending approval", GREEN + " AND status='Pending Approval'"),
    "approved": ("Approved – apply now", GREEN + " AND status IN ('Approved','Submitting')"),
    "saved": ("Saved", GREEN + " AND saved=1 AND status NOT IN ('Applied','Rejected','Duplicate Skipped','Expired')"),
    "failed": ("Failed", GREEN + " AND status='Failed'"),
}
FILTERS = {  # dashboard filter -> SQL (values are fixed here, never taken from the request)
    "cat": {c: f"company_norm IN (SELECT name_norm FROM companies WHERE category='{c}')" for c in companies.CATEGORIES},
    "fresh": {"3": "posted_date>=date('now','+330 minutes','-3 day')",
              "7": "posted_date>=date('now','+330 minutes','-7 day')", "15": "posted_date>=date('now','+330 minutes','-15 day')"},
    "match": {"match": "verify_state='verified' AND eligible=1", "nomatch": "verify_state='verified' AND eligible=0",
              "unverified": "COALESCE(verify_state,'unverified')!='verified'"},
    "exp": {"3plus": "1=1"},  # applied in Python (needs range parsing)
}


# ---------------- plumbing ----------------

_BOOTED = False


def _bootstrap(con):
    """Once per process: built-in company list, company links for old jobs, verify state for old ticks, 80-job lists."""
    global _BOOTED
    if _BOOTED:
        return
    companies.seed(con)
    companies.sync_jobs(con)
    con.execute("UPDATE jobs SET verify_state='verified', verified_at=COALESCE(verified_at, updated_at) "
                "WHERE nk_keyskills IS NOT NULL AND nk_experience IS NOT NULL AND COALESCE(verify_state,'')!='verified'")
    allocate.allocate(con)
    con.commit()
    _BOOTED = True


@app.before_request
def _open():
    g.con = db.connect()
    _bootstrap(g.con)
    if request.endpoint in ("login", "static", "capture", "health", "api_capture", "api_capture_list",
                            "api_expired", "api_applied_list", "api_apply_start", "api_apply_answer",
                            "api_apply_result"):  # these check the capture key themselves
        return
    if not session.get("ok"):
        return redirect(url_for("login", next=request.full_path.rstrip("?")))  # keep ?ids=... (review page)
    if request.method == "POST" and request.form.get("_csrf") != session.get("csrf"):
        abort(400, "Form expired – reload the page and try again.")


@app.teardown_request
def _close(exc):
    con = g.pop("con", None)
    if con:
        if exc is None:
            con.commit()
        con.close()


@app.context_processor
def _ctx():
    if "csrf" not in session:
        session["csrf"] = pysecrets.token_hex(16)
    return {"csrf": session["csrf"], "VIEWS": VIEWS, "now_ist": db.ist_now()}


@app.template_filter("dot")
def _dot(v):
    return {1: "g", 0: "x"}.get(v, "u")


@app.template_filter("ist")
def _ist(iso):
    if not iso:
        return ""
    try:
        t = dt.datetime.fromisoformat(iso)
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        return t.astimezone(dt.timezone(dt.timedelta(minutes=330))).strftime("%d %b %Y, %I:%M %p")
    except ValueError:
        return iso


def job_or_404(jid):
    r = g.con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not r:
        abort(404)
    return r


def current_primary():
    return g.con.execute("SELECT * FROM primary_resume WHERE is_current=1").fetchone()


@app.route("/health")
def health():
    return {"ok": True}


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        h = config.secrets().get("DASH_PASSWORD_HASH", "")
        if h and check_password_hash(h, request.form.get("password", "")):
            session.clear()
            session["ok"] = True
            session.permanent = True
            db.log(g.con, "login", None, request.remote_addr)
            nxt = request.args.get("next") or "/"
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")
        flash("Wrong password.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------- dashboard ----------------

def overview():
    c = lambda sql, *a: g.con.execute(sql, a).fetchone()[0]  # noqa: E731
    today = db.ist_now().date().isoformat()
    start_utc = (dt.datetime.fromisoformat(today + "T00:00:00+05:30")).astimezone(dt.timezone.utc).isoformat()
    last = g.con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    stats = json.loads(last["stats_json"]) if last and last["stats_json"] else {}
    return [
        ("Discovered today", c("SELECT COUNT(*) FROM jobs WHERE first_seen>=?", start_utc)),
        ("Past 3 days jobs", c("SELECT COUNT(*) FROM jobs WHERE bucket='3d' AND status!='Duplicate Skipped'")),
        ("Additional past 7 days", c("SELECT COUNT(*) FROM jobs WHERE bucket='7d' AND status!='Duplicate Skipped'")),
        ("Eligible (open)", c("SELECT COUNT(*) FROM jobs WHERE eligible=1 AND status NOT IN (?,?,?)", *db.TERMINAL)),
        ("Pending approval", c("SELECT COUNT(*) FROM jobs WHERE status='Pending Approval'")),
        ("Approved", c("SELECT COUNT(*) FROM jobs WHERE status IN ('Approved','Submitting')")),
        ("Applications submitted", c("SELECT COUNT(*) FROM jobs WHERE status='Applied'")),
        ("Failed", c("SELECT COUNT(*) FROM jobs WHERE status='Failed'")),
        ("Already-applied skipped", stats.get("already_applied_skipped", 0)),
        ("Duplicates skipped", c("SELECT COUNT(*) FROM jobs WHERE status='Duplicate Skipped'")),
        ("Applied this month", c("SELECT COUNT(*) FROM applications WHERE status='Applied' AND substr(submitted_at,1,7)=?",
                                 today[:7])),
    ], last


@app.route("/")
def dashboard():
    counts = {k: g.con.execute(f"SELECT COUNT(*) FROM jobs WHERE {v[1]}").fetchone()[0] for k, v in VIEWS.items()}
    counts["needs_jd"] = g.con.execute(f"SELECT COUNT(*) FROM jobs WHERE {CHECK_QUEUE}", (_retry_cutoff(),)).fetchone()[0]
    default = "sections"
    view = request.args.get("view", default)
    if view not in VIEWS and view != "sections":
        view = default
    f = {k: request.args.get(k, "").strip() for k in ("q", "company", "title", "loc", "cat", "fresh", "match", "exp", "status")}
    where, args = (VIEWS[view][1] if view in VIEWS else "1=0"), []
    if f["q"]:
        where += " AND (company LIKE ? OR title LIKE ? OR location LIKE ? OR naukri_job_id LIKE ?)"
        args += [f"%{f['q']}%"] * 4
    for k, col in (("company", "company"), ("title", "title"), ("loc", "location")):
        if f[k]:
            where += f" AND {col} LIKE ?"
            args.append(f"%{f[k]}%")
    for k in ("cat", "fresh", "match"):
        if f[k] in FILTERS[k]:
            where += " AND " + FILTERS[k][f[k]]
    if f["status"] in STATUSES:
        where += " AND status=?"
        args.append(f["status"])
    order = ("CASE target_group WHEN 'foreign_mnc' THEN 0 WHEN 'indian_mnc' THEN 1 WHEN 'established' THEN 2 ELSE 3 END, "
             "group_rank, CASE bucket WHEN '3d' THEN 0 WHEN '7d' THEN 1 ELSE 2 END, "
             "CASE exp_ok WHEN 1 THEN 0 WHEN 0 THEN 2 ELSE 1 END, match_pct DESC, id DESC")
    rows = g.con.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY {order} LIMIT 500", args).fetchall()
    if f["exp"] == "3plus":
        rows = [r for r in rows if allocate.exp_3plus(r["experience_text"])]
    cats = {r["name_norm"]: r["category"] for r in g.con.execute("SELECT name_norm, category FROM companies")}
    cards, last = overview()
    return render_template("dashboard.html", rows=rows, view=view, q=f["q"], f=f, counts=counts, cards=cards, last=last,
                           primary=current_primary(), searches=naukri_searches(), groups=allocate.group_counts(g.con),
                           sections=[allocate.section_summary(g.con, k) for k in allocate.TARGETS] if view == "sections" else [],
                           cats=cats, CATS=companies.CATEGORIES, STATUSES=STATUSES,
                           unknown_cos=g.con.execute("SELECT COUNT(DISTINCT company_norm) FROM jobs j JOIN companies c "
                                                     "ON c.name_norm=j.company_norm WHERE c.category='unknown' AND "
                                                     "j.status IN ('Discovered','Shortlisted','Saved')").fetchone()[0])


# Your Naukri preferred roles (27 Dec 2026): Data Scientist first, then AI Engineer and its kinds.
SEARCH_KEYWORDS = ["AI Engineer", "Data Scientist", "Machine Learning Engineer", "Agentic AI Engineer",
                   "Generative AI Engineer"]  # one role per search, in this order (27 Dec)
# Naukri "Company type" codes, confirmed on 26-12-2026 by opening each link and reading which filter
# Naukri ticked: 213 = Foreign MNC, 211 = Corporate, 62 = Startup, 63 = Others. Indian MNC: code not
# confirmed yet -> that link has no code; tick "Indian MNC" on the page (the extension records it).
NAUKRI_COMPANY_TYPE = {"Foreign MNC": "213", "Corporate": "211"}
# Order you asked for: Foreign MNC (3 then 7 days) -> Indian MNC (3 then 7) -> no Company type filter.
SEARCH_PLAN = [
    ("foreign_mnc", "Foreign MNC", [3, 7]),
    ("indian_mnc", "Indian MNC", [3, 7]),
    ("other", None, [3, 7]),
]


def type_codes():
    """Known Naukri Company-type codes, plus any the extension learnt from a page where you ticked one type."""
    codes = dict(NAUKRI_COMPANY_TYPE)
    for r in g.con.execute("SELECT key, value FROM settings WHERE key LIKE 'naukri:type_code:%'"):
        codes[r["key"].split(":", 2)[2]] = json.loads(r["value"])
    return codes


def naukri_searches():
    kws = db.get_setting(g.con, "search_keywords:v2") or SEARCH_KEYWORDS
    codes = type_codes()
    plan = []
    for group, naukri_type, ages in SEARCH_PLAN:
        links = []
        for kw in kws:
            slug = re.sub(r"[^a-z0-9]+", "-", kw.lower()).strip("-")
            base = f"https://www.naukri.com/{slug}-jobs?k={quote(kw)}&experience=3"
            if naukri_type in codes:
                base += "&qbusinessSize=" + codes[naukri_type]
            links.append({"kw": kw, "ages": [(a, base + f"&jobAge={a}") for a in ages]})
        plan.append({"group": group, "label": allocate.GROUP_LABEL[group], "naukri_type": naukri_type,
                     "in_link": naukri_type in codes,
                     "target": allocate.section_summary(g.con, group)["target"], "links": links})
    return plan


@app.route("/companies", methods=["GET", "POST"])
def companies_page():
    if request.method == "POST":
        n = 0
        for k, v in request.form.items():
            if k.startswith("cat:") and v in companies.CATEGORIES:
                key = k[4:]
                cur = g.con.execute("SELECT category, source, display FROM companies WHERE name_norm=?", (key,)).fetchone()
                if cur and cur["category"] != v and v != "unknown":
                    g.con.execute("UPDATE companies SET category=?, source='manual', confidence='high', updated_at=? "
                                  "WHERE name_norm=?", (v, db.now(), key))
                    db.log(g.con, "company:classified", None, {"company": cur["display"], "category": v})
                    n += 1
        allocate.allocate(g.con)
        g.con.commit()
        flash(f"{n} company classification(s) saved; the 80-job lists were recalculated.")
        return redirect(url_for("companies_page", show=request.args.get("show", "open")))
    show = request.args.get("show", "open")
    sql = ("SELECT c.*, COUNT(j.id) jobs, SUM(j.status IN ('Discovered','Shortlisted','Saved')) open_jobs "
           "FROM companies c LEFT JOIN jobs j ON j.company_norm=c.name_norm GROUP BY c.name_norm ")
    sql += {"open": "HAVING open_jobs>0 ", "unknown": "HAVING c.category='unknown' AND open_jobs>0 "}.get(show, "")
    sql += "ORDER BY c.category='unknown' DESC, open_jobs DESC, c.display"
    rows = g.con.execute(sql).fetchall()
    return render_template("companies.html", rows=rows, show=show, CATS=companies.CATEGORIES)


@app.route("/allocate", methods=["POST"])
def allocate_now():
    s = allocate.allocate(g.con)
    g.con.commit()
    flash(f"Sections recalculated: {s['total']['companies']} companies / {s['total']['jobs']} ✓✓ jobs shown.")
    return redirect(url_for("dashboard"))


@app.route("/bulk", methods=["POST"])
def bulk():
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    action = request.form.get("action")
    if not ids:
        flash("Select at least one job first.")
        return redirect(request.referrer or "/")
    if action == "approve":
        return redirect(url_for("approve_review", ids=",".join(map(str, ids))))
    done = 0
    for jid in ids:
        r = job_or_404(jid)
        if action == "save":
            g.con.execute("UPDATE jobs SET saved=1 WHERE id=?", (jid,))
            if r["status"] in ("Discovered", "Shortlisted"):
                db.set_status(g.con, jid, "Saved")
            done += 1
        elif action == "unsave":
            g.con.execute("UPDATE jobs SET saved=0 WHERE id=?", (jid,))
            if r["status"] == "Saved":
                db.set_status(g.con, jid, "Shortlisted" if r["eligible"] else "Discovered")
            done += 1
        elif action == "prepare":
            if r["status"] in db.TERMINAL + workflow.APPLIED_LIKE + ("Closed", "Expired"):
                continue
            prepare(jid)
            done += 1
        elif action == "reject":
            if r["status"] not in workflow.APPLIED_LIKE + ("Closed",):
                db.set_status(g.con, jid, "Rejected", "bulk")
                done += 1
    flash(f"{action.title()}: {done} job(s) updated.")
    return redirect(request.referrer or "/")


# ---------------- job detail ----------------

@app.route("/job/<int:jid>")
def job(jid):
    r = job_or_404(jid)
    analysis = json.loads(r["match_json"]) if r["match_json"] else None
    qs = g.con.execute("SELECT * FROM screening WHERE job_id=? ORDER BY ord, id", (jid,)).fetchall()
    res = g.con.execute("SELECT * FROM gen_resumes WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    appl = g.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    events = g.con.execute("SELECT * FROM events WHERE job_id=? ORDER BY id DESC LIMIT 40", (jid,)).fetchall()
    dup = job_or_404(r["duplicate_of"]) if r["duplicate_of"] else None
    from . import interview_prep, jd_intel
    versions = g.con.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY version DESC", (jid,)).fetchall()
    timeline = g.con.execute("SELECT * FROM application_events WHERE job_id=? ORDER BY id", (jid,)).fetchall()
    emails = g.con.execute("SELECT * FROM email_links WHERE job_id=? ORDER BY ts DESC", (jid,)).fetchall()
    return render_template("job.html", j=r, a=analysis, qs=qs, res=res, appl=appl, events=events, dup=dup,
                           blockers=approval_blockers(r), primary=current_primary(),
                           changes=json.loads(res["changes_json"]) if res else [],
                           wa=jd_intel.get(g.con, jid), prep=interview_prep.get(g.con, jid), versions=versions,
                           timeline=timeline, emails=emails, LABELS=workflow.LABELS,
                           APPLIED_LIKE=workflow.APPLIED_LIKE)


@app.route("/job/<int:jid>/edit", methods=["POST"])
def job_edit(jid):
    r = job_or_404(jid)
    f = request.form
    fields = ["company", "title", "location", "experience_text", "salary", "employment_type", "posted_date",
              "key_skills", "jd", "app_method", "company_apply_url", "early_applicant", "notes"]
    upd = {k: f.get(k, "").strip() for k in fields if k in f}
    if "posted_date" in upd and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", upd["posted_date"] or ""):
        upd["posted_date"] = None
    if f.get("jd_source"):
        upd["jd_source"] = f["jd_source"]
    if upd:
        g.con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in upd)}, updated_at=? WHERE id=?",
                      (*upd.values(), db.now(), jid))
        db.log(g.con, "job:edited", jid, list(upd))
        jobsmod.rescore(g.con, jid)
        if r["status"] == "Approved":  # material change after approval -> approve again
            db.set_status(g.con, jid, "Pending Approval", "job details changed after approval")
            flash("Details changed after approval, so this job is back in Pending Approval.")
    return redirect(url_for("job", jid=jid))


def prepare(jid):
    """Make the application ready for review: resume (company-site jobs) + screening answers."""
    r = job_or_404(jid)
    p = prof.load()
    a = jobsmod.rescore(g.con, jid, p)
    if r["app_method"] == "company":
        prim = current_primary()
        resume_pdf.build(g.con, p, dict(r), a, prim["version"] if prim else None)
    db.set_status(g.con, jid, "Pending Approval", "prepared")


@app.route("/job/<int:jid>/prepare", methods=["POST"])
def job_prepare(jid):
    prepare(jid)
    flash("Prepared. Review the resume and answers, then approve.")
    return redirect(url_for("job", jid=jid))


@app.route("/job/<int:jid>/resume", methods=["POST"])
def job_resume(jid):
    r = job_or_404(jid)
    p = prof.load()
    a = jobsmod.rescore(g.con, jid, p)
    prim = current_primary()
    _, _, changes = resume_pdf.build(g.con, p, dict(r), a, prim["version"] if prim else None)
    if r["status"] == "Approved":
        db.set_status(g.con, jid, "Pending Approval", "resume regenerated after approval")
    flash("Customised resume generated (2 identical PDFs).")
    return redirect(url_for("job", jid=jid) + "#resume")


@app.route("/resume-file/<int:rid>/<which>")
def resume_file(rid, which):
    r = g.con.execute("SELECT * FROM gen_resumes WHERE id=?", (rid,)).fetchone()
    if not r or which not in ("a", "b"):
        abort(404)
    path = r["file_a"] if which == "a" else r["file_b"]
    if not os.path.realpath(path).startswith(os.path.realpath(config.GEN_DIR)):
        abort(403)
    return send_file(path, as_attachment=request.args.get("dl") == "1",
                     download_name=os.path.basename(path), mimetype="application/pdf")


@app.route("/job/<int:jid>/questions", methods=["POST"])
def job_questions(jid):
    r = job_or_404(jid)
    p = prof.load()
    text = request.form.get("questions", "")
    qs = [q.strip(" \t-•*0123456789.)") for q in text.splitlines()]
    qs = [q for q in qs if len(q) > 3]
    base = g.con.execute("SELECT COALESCE(MAX(ord),0) FROM screening WHERE job_id=?", (jid,)).fetchone()[0]
    for i, q in enumerate(qs, 1):
        ans, state, note = screening.answer(p, q, dict(r))
        g.con.execute("INSERT INTO screening(job_id,ord,question,answer,state,note) VALUES(?,?,?,?,?,?)",
                      (jid, base + i, q, ans, state, note))
    db.log(g.con, "screening:added", jid, len(qs))
    if r["status"] == "Approved" and qs:
        db.set_status(g.con, jid, "Pending Approval", "new screening questions after approval")
        flash("New questions after approval: please approve again.")
    return redirect(url_for("job", jid=jid) + "#screening")


@app.route("/job/<int:jid>/answers", methods=["POST"])
def job_answers(jid):
    r = job_or_404(jid)
    changed = False
    for row in g.con.execute("SELECT * FROM screening WHERE job_id=?", (jid,)).fetchall():
        if request.form.get(f"del_{row['id']}"):
            g.con.execute("DELETE FROM screening WHERE id=?", (row["id"],))
            changed = True
            continue
        new = request.form.get(f"ans_{row['id']}", row["answer"]).strip()
        confirmed = request.form.get(f"ok_{row['id']}") == "1"
        state = row["state"]
        if new != row["answer"]:
            state = "edited" if new and new != screening.NEEDS else "needs_input"
        elif confirmed and state == "needs_confirm":
            state = "edited"
        if new != row["answer"] or state != row["state"]:
            g.con.execute("UPDATE screening SET answer=?, state=? WHERE id=?", (new, state, row["id"]))
            changed = True
    if changed:
        db.log(g.con, "screening:edited", jid)
        if r["status"] == "Approved":
            db.set_status(g.con, jid, "Pending Approval", "answers changed after approval")
            flash("Answers changed after approval: please approve again.")
        else:
            flash("Answers saved.")
    return redirect(url_for("job", jid=jid) + "#screening")


def approval_blockers(r):
    b = []
    if r["status"] in ("Applied", "Interview", "Offer", "Closed", "Expired", "Rejected", "Duplicate Skipped"):
        b.append(f"Job is {r['status']}.")
    # Rule: a Naukri job can be approved only after Naukri itself confirmed ✓ Keyskills and ✓ Work Experience.
    if "naukri.com/job-listings-" in (r["url"] or ""):
        if r["verify_state"] != "verified":
            b.append("Not verified on Naukri yet – open the job's Naukri page once so the extension reads "
                     "Naukri's Job match score (Keyskills and Work Experience).")
        elif r["nk_keyskills"] != 1 or r["nk_experience"] != 1:
            b.append("Naukri's Job match score shows ✗ " + " and ".join(
                n for n, v in (("Keyskills", r["nk_keyskills"]), ("Work Experience", r["nk_experience"])) if v != 1)
                + " – not eligible.")
    if r["app_method"] == "unknown":
        b.append("Set the application method (Naukri Direct Apply or Company Website).")
    if r["app_method"] == "company" and not g.con.execute("SELECT 1 FROM gen_resumes WHERE job_id=?", (r["id"],)).fetchone():
        b.append("Generate the customised resume first.")
    if r["app_method"] == "direct":
        prim = current_primary()
        if not prim:
            b.append("Upload your Primary Resume on the Resume page.")
        elif not prim["naukri_confirmed_at"]:
            b.append("Confirm on the Resume page that your Naukri profile has the current Primary Resume.")
    n_in = g.con.execute("SELECT COUNT(*) FROM screening WHERE job_id=? AND state='needs_input'", (r["id"],)).fetchone()[0]
    n_cf = g.con.execute("SELECT COUNT(*) FROM screening WHERE job_id=? AND state='needs_confirm'", (r["id"],)).fetchone()[0]
    if n_in:
        b.append(f"{n_in} screening answer(s) NEED YOUR INPUT.")
    if n_cf:
        b.append(f"{n_cf} proposed answer(s) need your confirmation.")
    return b


@app.route("/approve")
def approve_review():
    ids = [int(i) for i in request.args.get("ids", "").split(",") if i.isdigit()]
    items = []
    for jid in ids:
        r = job_or_404(jid)
        qs = g.con.execute("SELECT question,answer FROM screening WHERE job_id=? ORDER BY ord", (jid,)).fetchall()
        res = g.con.execute("SELECT * FROM gen_resumes WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
        items.append({"j": r, "qs": qs, "res": res, "blockers": approval_blockers(r)})
    return render_template("approve.html", items=items, primary=current_primary())


@app.route("/approve", methods=["POST"])
def approve_commit():
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    if request.form.get("confirm") != "yes":
        flash("Tick the confirmation box to approve.")
        return redirect(url_for("approve_review", ids=",".join(map(str, ids))))
    ok = auto = 0
    want_auto = request.form.get("auto") == "1"
    prim = current_primary()
    for jid in ids:
        r = job_or_404(jid)
        if approval_blockers(r):
            continue
        is_auto = 1 if want_auto and r["app_method"] == "direct" and "naukri.com/job-listings-" in (r["url"] or "") else 0
        auto += is_auto
        res = g.con.execute("SELECT * FROM gen_resumes WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
        answers = [dict(x) for x in g.con.execute("SELECT question,answer FROM screening WHERE job_id=? ORDER BY ord", (jid,))]
        resume_ref = (os.path.basename(res["file_a"]) if r["app_method"] == "company" and res
                      else f"Naukri profile resume: {prim['filename']} (v{prim['version']})" if prim else "")
        g.con.execute("INSERT INTO applications(job_id,method,resume_ref,answers_json,approved_at,status,auto_apply) "
                      "VALUES(?,?,?,?,?,?,?)", (jid, r["app_method"], resume_ref,
                                                json.dumps(answers, ensure_ascii=False), db.now(), "Approved", is_auto))
        db.set_status(g.con, jid, "Approved", {"resume": resume_ref, "answers": len(answers), "auto_apply": is_auto})
        ok += 1
    flash(f"Approved {ok} of {len(ids)} selected job(s). Blocked jobs were not approved.")
    if auto:
        flash(f"{auto} Naukri Direct Apply job(s) queued to apply automatically. Click “Start applying” below.")
        return redirect(url_for("autoapply_page"))
    return redirect(url_for("dashboard", view="approved"))


# ---------- auto-apply (owner's request, 27 Dec 2026): see app/autoapply.py for the rules ----------
@app.route("/autoapply")
def autoapply_page():
    q = autoapply.queue(g.con)
    recent = g.con.execute(
        "SELECT j.id, j.title, j.company, j.status, a.status AS a_status, a.confirmation, a.failure_reason, "
        "a.submitted_at, a.approved_at FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.auto_apply=1 "
        "AND j.status NOT IN ('Approved','Submitting') ORDER BY a.id DESC LIMIT 60").fetchall()
    return render_template("autoapply.html", queue=q, recent=recent)


@app.route("/autoapply/go")
def autoapply_go():
    q = autoapply.queue(g.con)
    if not q:
        flash("Nothing waiting to be applied automatically.")
        return redirect(url_for("autoapply_page"))
    return redirect(q[0]["url"] + "#cm-apply")


@app.route("/autoapply/retry/<int:jid>", methods=["POST"])
def autoapply_retry(jid):
    r = job_or_404(jid)
    a = g.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    if r["status"] == "Failed" and a and a["auto_apply"]:
        db.set_status(g.con, jid, "Approved", "auto-apply retry requested by you")
        g.con.execute("UPDATE applications SET status='Approved', failure_reason=NULL WHERE id=?", (a["id"],))
        flash("Back in the auto-apply queue.")
    return redirect(url_for("autoapply_page"))


def _key_ok():
    key = config.secrets().get("CAPTURE_KEY")
    return bool(key) and request.headers.get("X-Capture-Key") == key


def _auto_job(d):
    """(job, application) for an auto-apply request, or (None, reason)."""
    r = _open_job_by_url(str(d.get("url", ""))[:600])
    if not r:
        return None, "This job is not in your dashboard."
    a = g.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
    if r["status"] in workflow.APPLIED_LIKE or r["status"] == "Applied":
        return None, "Already applied – never applied twice."
    if not a or not a["auto_apply"]:
        return None, "You did not approve this job for automatic applying."
    return (r, a), None


def _next_auto():
    q = autoapply.queue(g.con)
    q = [x for x in q if x["status"] == "Approved"]
    return (q[0]["url"] + "#cm-apply" if q else None), len(q)


@app.route("/api/apply/start", methods=["POST"])
def api_apply_start():
    if not _key_ok():
        return {"error": "Wrong or missing capture key."}, 403
    d = request.get_json(force=True, silent=True) or {}
    got, why = _auto_job(d)

    def refuse(reason, r=None, a=None):
        if r is not None and r["status"] in ("Approved", "Submitting"):  # take it out of the queue (Retry brings it back)
            db.set_status(g.con, r["id"], "Failed", "auto-apply refused: " + reason)
            g.con.execute("UPDATE applications SET status='Failed', failure_reason=? WHERE id=?",
                          ("auto-apply refused: " + reason, a["id"]))
        db.log(g.con, "autoapply:refused", r["id"] if r is not None else None, reason)
        g.con.commit()
        nxt, left = _next_auto()
        return {"ok": False, "reason": reason, "next_url": nxt, "remaining": left}

    if not got:
        return refuse(why)
    r, a = got
    if r["status"] not in ("Approved", "Submitting"):
        return refuse(f"Job is {r['status']}, not approved for applying.")
    if r["app_method"] != "direct":
        return refuse("Not a Naukri Direct Apply job.", r, a)
    b = [x for x in approval_blockers(r) if not x.startswith("Job is ")]
    if b:
        return refuse(" ".join(b), r, a)
    if r["status"] != "Submitting":
        db.set_status(g.con, r["id"], "Submitting", "auto-apply: extension clicks Naukri's Apply in your Chrome")
    g.con.execute("UPDATE applications SET status='Submitting' WHERE id=?", (a["id"],))
    return {"ok": True, "job_id": r["id"], "title": r["title"], "company": r["company"]}


@app.route("/api/apply/answer", methods=["POST"])
def api_apply_answer():
    if not _key_ok():
        return {"error": "Wrong or missing capture key."}, 403
    d = request.get_json(force=True, silent=True) or {}
    got, why = _auto_job(d)
    if not got:
        return {"stop": True, "reason": why}
    r, _a = got
    if r["status"] != "Submitting":
        return {"stop": True, "reason": "Job is not being applied to right now."}
    question = re.sub(r"\s+", " ", str(d.get("question", ""))).strip()[:600]
    options = [re.sub(r"\s+", " ", str(o)).strip()[:200] for o in (d.get("options") or [])][:40]
    ans, note = autoapply.answer_for(g.con, prof.load(), r["id"], question)
    idx = None
    if ans is not None and options:
        idx = autoapply.match_option(ans, options)
        if idx is None:
            note = f"Your approved answer “{ans}” fits none of Naukri's choices ({' / '.join(options)})."
            ans = None
    have = {autoapply.qnorm(x["question"]): x for x in
            g.con.execute("SELECT * FROM screening WHERE job_id=?", (r["id"],)).fetchall()}
    if autoapply.qnorm(question) not in have:
        o = g.con.execute("SELECT COALESCE(MAX(ord),0)+1 FROM screening WHERE job_id=?", (r["id"],)).fetchone()[0]
        g.con.execute("INSERT INTO screening(job_id,ord,question,answer,state,note) VALUES(?,?,?,?,?,?)",
                      (r["id"], o, question, (options[idx] if idx is not None else ans) if ans is not None else screening.NEEDS,
                       "auto" if ans is not None else "needs_input",
                       ("Asked by Naukri during auto-apply. " + (note or "")
                        + (f" Naukri's choices: {' / '.join(options)}" if options and ans is None else ""))[:900]))
    db.log(g.con, "autoapply:question", r["id"], {"q": question, "options": options, "answered": ans is not None})
    if ans is None:
        return {"stop": True, "reason": note or "No approved answer."}
    return {"answer": autoapply.text_to_type(ans), "option": idx}


@app.route("/api/apply/result", methods=["POST"])
def api_apply_result():
    if not _key_ok():
        return {"error": "Wrong or missing capture key."}, 403
    d = request.get_json(force=True, silent=True) or {}
    outcome = str(d.get("outcome", ""))
    detail = re.sub(r"\s+", " ", str(d.get("detail", ""))).strip()[:500]
    r = _open_job_by_url(str(d.get("url", ""))[:600])
    a = g.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1",
                      (r["id"],)).fetchone() if r else None
    msg = ""
    if outcome == "applied" and r and (r["status"] != "Submitting" or len(detail) < 5):
        outcome, detail = "stopped", "no confirmation from Naukri, so NOT recorded as applied"
    if not r or not a or not a["auto_apply"]:
        outcome, msg = "stopped", "Job not approved for automatic applying."
    elif outcome == "already_applied":
        if r["status"] != "Applied":
            jobsmod.mark_applied_external(g.con, dict(r), "Naukri already showed Applied for this job "
                                          + db.ist_now().strftime("%d-%m-%Y %H:%M IST"))
            g.con.execute("UPDATE applications SET status='Closed', failure_reason='already applied on Naukri' "
                          "WHERE id=?", (a["id"],))
        msg = "Naukri already shows Applied: recorded, not applied again."
    elif outcome == "applied":
        conf = f"Naukri: {detail} (auto-apply, {db.ist_now().strftime('%d-%m-%Y %H:%M IST')})"
        answers = [dict(x) for x in g.con.execute("SELECT question,answer FROM screening WHERE job_id=? ORDER BY ord",
                                                  (r["id"],))]
        g.con.execute("UPDATE applications SET status='Applied', submitted_at=?, confirmation=?, answers_json=? "
                      "WHERE id=?", (db.now(), conf, json.dumps(answers, ensure_ascii=False), a["id"]))
        db.set_status(g.con, r["id"], "Applied", conf)
        msg = "Applied ✓ (Naukri confirmed)."
    elif outcome == "needs_input" and r["status"] == "Submitting":
        db.set_status(g.con, r["id"], "Pending Approval", "Naukri asked a question without an approved answer: " + detail)
        g.con.execute("UPDATE applications SET status='Needs input', failure_reason=? WHERE id=?",
                      ("Needs your answer: " + detail, a["id"]))
        msg = "Stopped on a question you must answer – back in Pending Approval, not applied."
    elif outcome == "company_site" and r["status"] == "Submitting":
        g.con.execute("UPDATE jobs SET app_method='company' WHERE id=?", (r["id"],))
        db.set_status(g.con, r["id"], "Pending Approval", "Naukri shows Apply on company site, not Direct Apply")
        g.con.execute("UPDATE applications SET status='Closed', failure_reason='company site, not Direct Apply' "
                      "WHERE id=?", (a["id"],))
        msg = "This job applies on the company site – not applied; back in Pending Approval."
    else:
        outcome = "stopped"
        if r["status"] == "Submitting":
            db.set_status(g.con, r["id"], "Failed", "auto-apply stopped: " + (detail or "unknown"))
            g.con.execute("UPDATE applications SET status='Failed', failure_reason=? WHERE id=?",
                          ("auto-apply stopped: " + (detail or "unknown"), a["id"]))
        msg = "Stopped: " + (detail or "unknown") + " – NOT applied. The run is paused."
    db.log(g.con, "autoapply:" + outcome, r["id"] if r else None,
           {"detail": detail, "diag": str(d.get("diag", ""))[:20000]})
    allocate.allocate(g.con)
    g.con.commit()
    nxt, left = _next_auto() if outcome in autoapply.CONTINUE else (None, len(autoapply.queue(g.con)))
    return {"outcome": outcome, "message": msg, "next_url": nxt, "remaining": left}


@app.route("/job/<int:jid>/apply", methods=["POST"])
def job_apply(jid):
    r = job_or_404(jid)
    if r["status"] not in ("Approved", "Submitting", "Failed"):
        flash("Approve this application first.")
        return redirect(url_for("job", jid=jid))
    if r["status"] != "Submitting":
        db.set_status(g.con, jid, "Submitting", "user opened the application page")
    target = r["company_apply_url"] if r["app_method"] == "company" and r["company_apply_url"] else r["url"]
    return redirect(target or url_for("job", jid=jid))


@app.route("/job/<int:jid>/result", methods=["POST"])
def job_result(jid):
    r = job_or_404(jid)
    outcome = request.form.get("outcome")
    appl = g.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    if outcome == "applied":
        conf = request.form.get("confirmation", "").strip()
        if r["status"] not in ("Approved", "Submitting", "Failed") or not appl:
            flash("Only an approved application can be marked Applied.")
        elif len(conf) < 5:
            flash("Describe the confirmation you saw (e.g. 'Naukri: Applied successfully' or the email subject).")
        else:
            g.con.execute("UPDATE applications SET status='Applied', submitted_at=?, confirmation=?, reference_no=? "
                          "WHERE id=?", (db.now(), conf, request.form.get("reference", "").strip(), appl["id"]))
            db.set_status(g.con, jid, "Applied", conf)
    elif outcome == "failed":
        reason = request.form.get("reason", "").strip() or "not given"
        if appl:
            g.con.execute("UPDATE applications SET status='Failed', failure_reason=? WHERE id=?", (reason, appl["id"]))
        db.set_status(g.con, jid, "Failed", reason)
    elif outcome == "reject":
        if r["status"] != "Applied":
            db.set_status(g.con, jid, "Rejected", request.form.get("reason", ""))
    elif outcome in ("save", "unsave"):
        g.con.execute("UPDATE jobs SET saved=? WHERE id=?", (1 if outcome == "save" else 0, jid))
        if outcome == "save" and r["status"] in ("Discovered", "Shortlisted"):
            db.set_status(g.con, jid, "Saved")
        if outcome == "unsave" and r["status"] == "Saved":
            db.set_status(g.con, jid, "Shortlisted" if r["eligible"] else "Discovered")
    elif outcome == "reopen" and r["status"] in ("Rejected", "Failed"):
        db.set_status(g.con, jid, "Discovered", "reopened")
        jobsmod.rescore(g.con, jid)
    return redirect(url_for("job", jid=jid))


# ---------------- adding jobs ----------------

@app.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        f = request.form
        job = {k: f.get(k, "").strip() for k in ("url", "company", "title", "location", "experience_text", "salary",
                                                 "employment_type", "posted_date", "key_skills", "jd", "app_method",
                                                 "company_apply_url", "early_applicant", "jd_source")}
        job["posted_date"] = job["posted_date"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", job["posted_date"]) else None
        job["source"] = f.get("source", "manual")
        if f.get("capture_id"):  # keep Naukri's own match ticks read from the captured page
            cap = db.get_setting(g.con, "capture:" + f["capture_id"], {}) or {}
            job.update({k: cap[k] for k in jobsmod.NAUKRI_TICKS if k in cap})
        if not job["title"] or not (job["url"] or job["company"]):
            flash("Title and URL (or company) are required.")
            return render_template("add.html", job=job)
        jid, outcome = jobsmod.add_job(g.con, job)
        jobsmod.rescore(g.con, jid)
        msg = {"new": "Job added and scored.", "updated": "Already known – details updated.",
               "already_applied": "You have ALREADY APPLIED to this job. It will not be applied again.",
               "rejected_before": "You rejected this job earlier.", "known": "This job is already in the dashboard.",
               "duplicate": "Looks like a re-post of a job you already have – marked Duplicate Skipped."}[outcome]
        flash(msg)
        if f.get("capture_id"):
            g.con.execute("DELETE FROM settings WHERE key=?", ("capture:" + f["capture_id"],))
        return redirect(url_for("job", jid=jid))
    job = {}
    candidates = []
    cid = request.args.get("capture")
    if cid:
        job = db.get_setting(g.con, "capture:" + cid, {}) or {}
        job["capture_id"] = cid
        if job.get("jd_source") == "company-site":
            # A company careers page: offer to attach its JD to the Naukri job it belongs to.
            host = (jobsmod.urlsplit(job.get("url", "")).netloc or "").lower().replace("www.", "")
            candidates = g.con.execute(
                "SELECT id, title, company, status, company_apply_url FROM jobs WHERE app_method='company' "
                "AND status NOT IN ('Applied','Rejected','Duplicate Skipped') ORDER BY "
                "CASE WHEN lower(company_apply_url) LIKE ? THEN 0 ELSE 1 END, updated_at DESC LIMIT 25",
                (f"%{host}%",)).fetchall() if host else []
    return render_template("add.html", job=job, candidates=candidates)


@app.route("/job/<int:jid>/attach", methods=["POST"])
def job_attach(jid):
    """Use the JD captured from the company's own careers page for this job (Module 9)."""
    r = job_or_404(jid)
    cap = db.get_setting(g.con, "capture:" + request.form.get("capture_id", ""), None)
    if not cap or not cap.get("jd"):
        flash("That capture has expired – click the bookmark on the company page again.")
        return redirect(url_for("job", jid=jid))
    g.con.execute("UPDATE jobs SET jd=?, jd_source='company-site', company_apply_url=?, app_method='company', "
                  "updated_at=? WHERE id=?", (cap["jd"], cap.get("url") or r["company_apply_url"], db.now(), jid))
    g.con.execute("DELETE FROM settings WHERE key=?", ("capture:" + request.form["capture_id"],))
    db.log(g.con, "jd:company-site", jid, cap.get("url"))
    jobsmod.rescore(g.con, jid)
    if r["status"] == "Approved":
        db.set_status(g.con, jid, "Pending Approval", "JD replaced by company-site JD after approval")
    flash("Company-site JD attached. Regenerate the customised resume so it uses this JD.")
    return redirect(url_for("job", jid=jid) + "#resume")


# Verification queue for the "Next job →" button. A job leaves the queue as soon as it is read once:
# verified (both decisive ticks read) or unreadable (retried at most 3 times, not sooner than 2 hours).
# So the same job is never opened twice in a row, and one bad page never blocks the queue.
CHECK_QUEUE = ("status IN ('Discovered','Shortlisted','Saved') AND url LIKE 'https://www.naukri.com/job-listings-%' "
               "AND (COALESCE(verify_state,'unverified')='unverified' OR (verify_state='unreadable' "
               "AND COALESCE(verify_attempts,0)<3 AND COALESCE(last_attempt_at,'')<?)) "
               "AND target_group IS NOT NULL "  # only Foreign / Indian MNC candidates (company type known)
               "AND COALESCE(company_norm,'') NOT IN (SELECT company_norm FROM jobs WHERE target_group IS NOT NULL "
               "AND company_norm IS NOT NULL AND " + GREEN + ")")  # company already has a ✓✓ job: one per company
CHECK_ORDER = ("CASE target_group WHEN 'foreign_mnc' THEN 0 WHEN 'indian_mnc' THEN 1 ELSE 2 END, group_rank, CASE bucket WHEN '3d' THEN 0 ELSE 1 END, "
               "CASE verify_state WHEN 'unreadable' THEN 1 ELSE 0 END, posted_date DESC, id")


def _retry_cutoff():
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).replace(microsecond=0).isoformat()


def next_to_check(exclude_id=None):
    args = (_retry_cutoff(), exclude_id or -1)
    r = g.con.execute(f"SELECT id, url, title, company FROM jobs WHERE {CHECK_QUEUE} AND id!=? ORDER BY {CHECK_ORDER} LIMIT 1",
                      args).fetchone()
    n = g.con.execute(f"SELECT COUNT(*) FROM jobs WHERE {CHECK_QUEUE} AND id!=?", args).fetchone()[0]
    if r:
        db.set_setting(g.con, "check:last_next", r["id"])
    return r, n


@app.route("/check/start")
def check_start():
    """Opens the first job that still needs Naukri's ticks; the Chrome extension takes it from there."""
    r, n = next_to_check()
    if not r:
        flash("Nothing left to check on Naukri – all recent jobs have Naukri's ticks.")
        return redirect(url_for("dashboard"))
    db.log(g.con, "check:start", r["id"], f"{n} in queue")
    return redirect(r["url"])


def _open_job_by_url(url):
    nid = jobsmod.naukri_id(url or "")
    return g.con.execute("SELECT * FROM jobs WHERE naukri_job_id=?", (nid,)).fetchone() if nid else None


@app.route("/api/expired", methods=["POST"])
def api_expired():
    """Naukri sent you to '...-jobs?expJD=true' (job expired). Mark the job you were sent to as Expired so
    Next job moves on instead of reopening it."""
    key = config.secrets().get("CAPTURE_KEY")
    if not key or request.headers.get("X-Capture-Key") != key:
        return {"error": "Wrong or missing capture key."}, 403
    d = request.get_json(force=True, silent=True) or {}
    r = _open_job_by_url(str(d.get("job_url", ""))[:600])
    if not r:
        last = db.get_setting(g.con, "check:last_next")
        r = g.con.execute("SELECT * FROM jobs WHERE id=?", (last,)).fetchone() if last else None
    marked = None
    if r and r["status"] in ("Discovered", "Shortlisted", "Saved"):
        db.set_status(g.con, r["id"], "Expired", "Naukri shows 'job you are looking for is expired' " + str(d.get("page_url", ""))[:300])
        allocate.allocate(g.con)
        marked = f'{r["title"]} – {r["company"]}'
    g.con.commit()
    nxt, remaining = next_to_check(r["id"] if r else None)
    g.con.commit()
    return {"expired": marked, "next_url": nxt["url"] if nxt else None, "remaining": remaining}


@app.route("/api/applied_list", methods=["POST"])
def api_applied_list():
    """Your Naukri 'Applied jobs' page, read in YOUR browser: every listed job already in the dashboard is
    recorded as Applied, so it never comes up for checking or applying again. Nothing new is added."""
    key = config.secrets().get("CAPTURE_KEY")
    if not key or request.headers.get("X-Capture-Key") != key:
        return {"error": "Wrong or missing capture key."}, 403
    d = request.get_json(force=True, silent=True) or {}
    ev = "Listed on your Naukri 'Applied jobs' page (" + db.ist_now().strftime("%d-%m-%Y %H:%M IST") + ")"
    hit = set()
    for u in (d.get("links") or [])[:500]:
        r = _open_job_by_url(str(u)[:600])
        if r and r["status"] != "Applied":
            hit.add(r["id"])
    lines = [re.sub(r"\s+", " ", x).strip().lower() for x in str(d.get("text", ""))[:200000].splitlines()]
    lines = [x for x in lines if x]
    open_rows = g.con.execute("SELECT * FROM jobs WHERE status NOT IN ('Applied','Duplicate Skipped')").fetchall()
    for r in open_rows:
        title, co = (r["title"] or "").strip().lower(), companies.normalize(r["company"] or "")
        if not title or not co:
            continue
        for i, x in enumerate(lines):
            if x == title and any(co and co in companies.normalize(y) for y in lines[i + 1:i + 4]):
                hit.add(r["id"])
                break
    for jid in hit:
        r = g.con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        jobsmod.mark_applied_external(g.con, dict(r), ev)
    if hit:
        allocate.allocate(g.con)
    db.log(g.con, "check:applied-page", None, {"recorded": len(hit), "links": len(d.get("links") or [])})
    g.con.commit()
    nxt, remaining = next_to_check()
    g.con.commit()
    return {"recorded": len(hit), "next_url": nxt["url"] if nxt else None, "remaining": remaining}


@app.route("/api/capture", methods=["POST"])
def api_capture():
    """Called by the Chrome extension when YOU open a Naukri job page. Saves the JD and Naukri's own
    job-match ticks, re-scores, and returns the result plus the next job to check."""
    key = config.secrets().get("CAPTURE_KEY")
    if not key or request.headers.get("X-Capture-Key") != key:
        return {"error": "Wrong or missing capture key – open the extension's Options and paste the key from Settings."}, 403
    d = request.get_json(force=True, silent=True) or {}
    url = str(d.get("url", ""))[:600]
    if "naukri.com/job-listings-" not in url:
        return {"error": "Not a Naukri job page."}, 400
    job = jobsmod.parse_capture(url, str(d.get("h1", ""))[:300], str(d.get("text", ""))[:60000],
                                str(d.get("score", ""))[:8000], str(d.get("ticks", ""))[:6000])
    ah = str(d.get("apply_href", ""))[:1000]
    if ah.startswith("http") and "naukri.com" not in ah:
        job["company_apply_url"] = ah
    if not job.get("title"):
        return {"error": "Could not read the job title on this page."}, 400
    if job.get("_type_tag") and job.get("company"):   # company-type chip on the job page
        companies.upsert(g.con, job["company"], job["_type_tag"], "naukri-tag", "high")
    applied_on_page = bool(d.get("applied")) or bool(job.get("_applied"))
    tick_log = {"ticks": str(d.get("ticks", ""))[:3000]}
    if d.get("diag"):
        tick_log["diag"] = str(d.get("diag"))[:6000]
    jid, outcome = jobsmod.add_job(g.con, job)
    a = jobsmod.rescore(g.con, jid)
    if applied_on_page:
        # Naukri shows "Applied" for this job (you or Naukri's Neo agent applied): never list or apply again.
        jobsmod.mark_applied_external(g.con, dict(job, url=url),
                                      "Naukri job page shows 'Applied' (seen in your browser " +
                                      db.ist_now().strftime("%d-%m-%Y %H:%M IST") + ")")
        outcome = "already_applied"
    r = job_or_404(jid)
    # Record this reading attempt. Both decisive ticks read -> verified; otherwise NOT VERIFIED (unreadable),
    # which is never shown as "does not match" and leaves the queue so "Next job" moves on.
    verified = r["nk_keyskills"] is not None and r["nk_experience"] is not None
    prev = g.con.execute("SELECT url FROM jobs WHERE id!=? AND last_attempt_at IS NOT NULL "
                         "ORDER BY last_attempt_at DESC LIMIT 1", (jid,)).fetchone()  # the job checked just before
    g.con.execute("UPDATE jobs SET verify_attempts=COALESCE(verify_attempts,0)+1, last_attempt_at=?, "
                  "verify_state=CASE WHEN ? THEN 'verified' ELSE 'unreadable' END WHERE id=?",
                  (db.now(), 1 if verified else 0, jid))
    if verified and r["eligible"] and r["status"] == "Discovered" and r["bucket"] in ("3d", "7d"):
        db.set_status(g.con, jid, "Shortlisted", "eligible by Naukri job match score")
    if verified and not r["eligible"] and r["status"] == "Shortlisted":
        db.set_status(g.con, jid, "Discovered", "not eligible by Naukri job match score")
    allocate.allocate(g.con)
    r = job_or_404(jid)
    if outcome == "already_applied":
        verdict = "already_applied"
    elif not verified:
        verdict = "not_verified"
    else:
        verdict = "match" if r["eligible"] else "no_match"
    db.log(g.con, "check:captured", jid, dict(tick_log, outcome=outcome, verdict=verdict,
                                              keyskills=r["nk_keyskills"], exp=r["nk_experience"]))
    g.con.commit()
    nxt, remaining = next_to_check(jid)
    return {
        "id": jid, "title": r["title"], "company": r["company"], "status": r["status"], "outcome": outcome,
        "verdict": verdict, "verify_state": r["verify_state"],
        "company_category": companies.CATEGORIES.get(companies.category_of(g.con, r["company"])),
        "target_group": allocate.GROUP_LABEL.get(r["target_group"]),
        "eligible": bool(r["eligible"]), "match_pct": r["match_pct"], "app_method": r["app_method"],
        "naukri": {"Early Applicant": r["nk_early"], "Keyskills": r["nk_keyskills"], "Location": r["nk_location"],
                   "Work Experience": r["nk_experience"]},
        "resume_skills": a["skills"].get("resume_ok", a["skills"]["ok"]),
        "job_url": request.host_url.rstrip("/") + url_for("job", jid=jid),
        "next_url": nxt["url"] if nxt else None, "next_title": f'{nxt["title"]} – {nxt["company"]}' if nxt else None,
        "remaining": remaining, "prev_url": prev["url"] if prev else None,
    }


@app.route("/api/capture_list", methods=["POST"])
def api_capture_list():
    """Called by the Chrome extension on a Naukri search-results page that YOU opened. Saves each job card
    as a lead. If you ticked exactly one Naukri "Company type" filter (Foreign MNC / Indian MNC / Startup /
    Corporate), the companies on that page are classified with it (source: naukri-filter)."""
    key = config.secrets().get("CAPTURE_KEY")
    if not key or request.headers.get("X-Capture-Key") != key:
        return {"error": "Wrong or missing capture key – open the extension's Options and paste the key from Settings."}, 403
    d = request.get_json(force=True, silent=True) or {}
    page = str(d.get("page_url", ""))[:1000]
    m = re.search(r"[?&]jobAge=(\d+)", page)
    freshness = int(m.group(1)) if m else None
    types = [t for t in (d.get("company_types") or []) if isinstance(t, str)][:6]
    cats = {companies.naukri_type_to_cat(t) for t in types} - {None}
    page_cat = cats.pop() if len(cats) == 1 else None     # two ticked filters -> cannot tell which card is which
    mcode = re.search(r"[?&]qbusinessSize=(\d+)(?:&|$)", page)
    if page_cat and len(types) == 1 and mcode:  # learn Naukri's code for this Company type (e.g. Indian MNC)
        db.set_setting(g.con, "naukri:type_code:" + types[0].strip(), mcode.group(1))
    stats = {"new": 0, "known": 0, "already_applied": 0, "exp_mismatch": 0, "below_3_years": 0, "too_old": 0,
             "company_type_filter": types, "classified_as": companies.CATEGORIES.get(page_cat) if page_cat else None,
             "freshness_filter_days": freshness}
    for c in (d.get("cards") or [])[:120]:
        url = str(c.get("url", ""))[:600].split("?")[0]
        if not re.match(r"https://www\.naukri\.com/job-listings-.*\d{9,}$", url):
            continue
        job = jobsmod.parse_search_card(url, str(c.get("title", ""))[:300], str(c.get("text", ""))[:3000])
        if not job["title"]:
            continue
        job["search_freshness"] = freshness
        if d.get("suggestions"):
            job["source"] = "suggested"
        if page_cat:
            job["search_company_type"] = page_cat
            if job.get("company"):
                companies.upsert(g.con, job["company"], page_cat, "naukri-filter", "high")
        if job.get("_type_tag") and job.get("company"):   # the card itself shows "Foreign MNC" etc.
            companies.upsert(g.con, job["company"], job["_type_tag"], "naukri-tag", "high")
            stats["tagged"] = stats.get("tagged", 0) + 1
        jid, outcome = jobsmod.add_job(g.con, job)
        if outcome in ("already_applied", "rejected_before"):
            stats["already_applied"] += 1
            continue
        stats["new" if outcome == "new" else "known"] += 1
        jobsmod.rescore(g.con, jid)
        r = job_or_404(jid)
        if r["exp_ok"] == 0:
            stats["exp_mismatch"] += 1
        elif not allocate.exp_3plus(r["experience_text"]):
            stats["below_3_years"] += 1
        elif r["bucket"] not in ("3d", "7d"):
            stats["too_old"] += 1
    companies.sync_jobs(g.con)
    stats["allocation"] = allocate.allocate(g.con)
    db.log(g.con, "check:search-page", None, dict(stats, page=page))
    g.con.commit()
    nxt, remaining = next_to_check()
    return dict(stats, next_url=nxt["url"] if nxt else None, remaining=remaining)


@app.route("/capture", methods=["POST"])
def capture():
    """Receives a Naukri job page that YOU opened in your own browser (bookmarklet). Needs the capture key."""
    key = config.secrets().get("CAPTURE_KEY")
    if not key or request.form.get("k") != key:
        abort(403)
    url = request.form.get("url", "")[:600]
    job = jobsmod.parse_capture(url, request.form.get("h1", "")[:300], request.form.get("text", "")[:60000],
                                request.form.get("score", "")[:8000], request.form.get("ticks", "")[:6000])
    apply_href = request.form.get("apply_href", "")[:1000]
    if apply_href.startswith("http"):  # where Naukri's "Apply on company site" button leads
        job["company_apply_url"] = apply_href
        job["app_method"] = "company"
    if "naukri.com" not in url:
        job.update({"jd_source": "company-site", "source": "capture", "company_apply_url": url, "app_method": "company"})
    cid = pysecrets.token_hex(8)
    db.set_setting(g.con, "capture:" + cid, job)
    g.con.commit()
    return redirect(url_for("add", capture=cid))


# ---------------- primary resume ----------------

def _pdf_text(path):
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, timeout=60)
    return out.stdout.decode("utf-8", "replace")


def text_hash(text):
    t = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(t.encode()).hexdigest()


@app.route("/resume", methods=["GET", "POST"])
def resume():
    diff = None
    if request.method == "POST" and request.form.get("op") == "naukri_ok":
        prim = current_primary()
        if prim:
            g.con.execute("UPDATE primary_resume SET naukri_confirmed_at=? WHERE id=?", (db.now(), prim["id"]))
            db.log(g.con, "resume:naukri-confirmed", None, prim["filename"])
            flash("Recorded: your Naukri profile has this Primary Resume.")
        return redirect(url_for("resume"))
    if request.method == "POST" and request.form.get("op") == "accept_change":
        prim = current_primary()
        if prim:
            g.con.execute("UPDATE primary_resume SET content_status='verified' WHERE id=?", (prim["id"],))
            db.log(g.con, "resume:change-accepted", None, prim["filename"])
            flash("Accepted. Update the verified profile in Settings if any facts changed.")
        return redirect(url_for("resume"))
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename.lower().endswith(".pdf"):
            flash("Upload a PDF.")
            return redirect(url_for("resume"))
        raw = f.read()
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(f.filename))
        dest = config.PRIMARY_DIR / f"{db.ist_now():%Y%m%d-%H%M%S}_{name}"
        dest.write_bytes(raw)  # every upload kept; the master is never overwritten
        text = _pdf_text(dest)
        th, fh = text_hash(text), hashlib.sha256(raw).hexdigest()
        prim = current_primary()
        if prim and prim["text_hash"] == th:
            version, status = prim["version"], prim["content_status"]
            note = "Same content as previous upload (only filename/date changed). Profile kept."
            naukri = prim["naukri_confirmed_at"]
            flash(note)
        else:
            version = (prim["version"] + 1) if prim else 1
            status = "verified" if not prim else "changed-needs-review"
            note = "First Primary Resume." if not prim else "CONTENT CHANGED – review the differences below."
            naukri = None
            flash(note)
            if prim:
                old = _pdf_text(prim["stored_path"]).splitlines()
                diff = "\n".join(difflib.unified_diff(old, text.splitlines(), "previous", "new", lineterm="", n=0))[:15000]
                db.set_setting(g.con, "last_resume_diff", diff)
        g.con.execute("UPDATE primary_resume SET is_current=0")
        g.con.execute("INSERT INTO primary_resume(filename,uploaded_at,text_hash,file_hash,stored_path,version,"
                      "is_current,content_status,naukri_confirmed_at,note) VALUES(?,?,?,?,?,?,1,?,?,?)",
                      (name, db.now(), th, fh, str(dest), version, status, naukri, note))
        db.log(g.con, "resume:uploaded", None, {"file": name, "version": version, "status": status})
        return redirect(url_for("resume"))
    rows = g.con.execute("SELECT * FROM primary_resume ORDER BY id DESC LIMIT 60").fetchall()
    prim = current_primary()
    if prim and prim["content_status"] == "changed-needs-review":
        diff = db.get_setting(g.con, "last_resume_diff")
    return render_template("resume.html", rows=rows, prim=prim, diff=diff)


@app.route("/primary-file/<int:rid>")
def primary_file(rid):
    r = g.con.execute("SELECT * FROM primary_resume WHERE id=?", (rid,)).fetchone()
    if not r:
        abort(404)
    return send_file(r["stored_path"], download_name=r["filename"], mimetype="application/pdf")


# ---------------- history / reports / settings ----------------

@app.route("/history")
def history():
    rows = g.con.execute("SELECT a.*, j.company, j.title, j.naukri_job_id, j.url, j.status AS job_status "
                         "FROM applications a JOIN jobs j ON j.id=a.job_id ORDER BY a.id DESC LIMIT 1000").fetchall()
    return render_template("history.html", rows=rows)


@app.route("/reports")
def reports():
    runs = g.con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 60").fetchall()
    return render_template("reports.html", runs=runs)


@app.route("/run-now", methods=["POST"])
def run_now():
    subprocess.Popen([sys.executable, "-m", "app.cycle", "--no-email"], cwd=str(config.BASE / "code"),
                     stdout=open(config.LOG_DIR / "manual-run.log", "ab"), stderr=subprocess.STDOUT,
                     start_new_session=True)
    flash("Daily cycle started in the background. Refresh in a minute.")
    return redirect(url_for("reports"))


@app.route("/settings", methods=["GET", "POST"])
def settings():
    p = prof.load()
    if request.method == "POST":
        locs = [x.strip() for x in request.form.get("locations", "").split(",") if x.strip()]
        p["preferences"]["locations"] = locs or p["preferences"]["locations"]
        p["preferences"]["remote_ok"] = request.form.get("remote_ok") == "1"
        extra = [x.strip() for x in request.form.get("extra_skills", "").split(",") if x.strip()]
        if extra != p.get("extra_verified_skills", []) and request.form.get("confirm_skills") != "1":
            flash("Tick the box confirming the extra skills are genuinely yours.")
            return redirect(url_for("settings"))
        p["extra_verified_skills"] = extra
        prof.save(p)
        db.log(g.con, "settings:saved", None, {"locations": locs, "extra": extra})
        for r in g.con.execute("SELECT id FROM jobs WHERE status NOT IN (?,?,?)", db.TERMINAL).fetchall():
            jobsmod.rescore(g.con, r["id"], p)
        flash("Saved and all open jobs re-scored.")
        return redirect(url_for("settings"))
    sec = config.secrets()
    host = request.host_url.rstrip("/")
    return render_template("settings.html", p=p, gmail=bool(sec.get("GMAIL_USER") and sec.get("GMAIL_APP_PASSWORD")),
                           gmail_user=sec.get("GMAIL_USER", ""), capture_key=sec.get("CAPTURE_KEY", ""), host=host,
                           from_lexicon=sorted(matcher.lexicon.SKILLS))


@app.route("/audit")
def audit():
    rows = g.con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 300").fetchall()
    return render_template("audit.html", rows=rows)


@app.errorhandler(db.WorkflowError)
def _workflow_error(e):
    """A state change broke a workflow rule (e.g. Applied without confirmation): undo and explain."""
    con = g.get("con")
    if con:
        con.rollback()
    flash("Not changed: " + str(e))
    return redirect(request.referrer or "/")


# ---------------- AI Career Agent: Control center ----------------
@app.route("/agent", methods=["GET", "POST"])
def agent_center():
    from . import agent, ai
    if request.method == "POST":
        f = request.form
        act = f.get("action")
        if act == "switches":
            db.set_setting(g.con, "ai:enabled", f.get("ai_enabled") == "1")
            db.set_setting(g.con, "agent:paused", f.get("paused") == "1")
            db.set_setting(g.con, "email:responses", f.get("email_responses") == "1")
            cap = f.get("daily_cap", "")
            if cap.isdigit():
                db.set_setting(g.con, "ai:daily_cap", max(0, min(500, int(cap))))
            db.log(g.con, "agent:switches", None, {k: f.get(k) for k in ("ai_enabled", "paused", "email_responses", "daily_cap")})
            flash("Saved.")
        elif act == "run":
            res = agent.safe_run(g.con, "manual")
            flash("Agent run: " + ("paused" if res.get("paused") else
                                   f"{res.get('analysed', 0)} analysed, {res.get('prep', 0)} interview preps, "
                                   f"{res.get('emails', 0)} e-mails linked" + (f", {len(res['errors'])} error(s)" if res.get("errors") else "")))
        elif act in ("accept", "dismiss") and f.get("task", "").isdigit():
            flash(agent.resolve(g.con, int(f["task"]), act == "accept"))
        return redirect(url_for("agent_center"))
    st = ai.status(g.con)
    runs = g.con.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 10").fetchall()
    need = g.con.execute("SELECT t.*, j.title, j.company FROM agent_tasks t LEFT JOIN jobs j ON j.id=t.job_id "
                         "WHERE t.state='needs_user' ORDER BY t.id DESC").fetchall()
    tasks = g.con.execute("SELECT t.*, j.title, j.company FROM agent_tasks t LEFT JOIN jobs j ON j.id=t.job_id "
                          "WHERE t.state!='needs_user' ORDER BY t.id DESC LIMIT 40").fetchall()
    usage = g.con.execute("SELECT COUNT(*) n, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o "
                          "FROM ai_cache").fetchone()
    pipeline = [(s, g.con.execute("SELECT COUNT(*) FROM jobs WHERE status=? AND " + GREEN, (s,)).fetchone()[0])
                for s in workflow.PIPELINE if s not in ("Discovered",)]
    skills = g.con.execute("SELECT * FROM skill_evidence ORDER BY level, months DESC, skill").fetchall()
    return render_template("agent.html", st=st, runs=runs, need=need, tasks=tasks, usage=usage, pipeline=pipeline,
                           skills=skills, paused=db.get_setting(g.con, "agent:paused", False),
                           email_on=db.get_setting(g.con, "email:responses", False), LABELS=workflow.LABELS)


@app.route("/job/<int:jid>/agent", methods=["POST"])
def job_agent(jid):
    """Per-job agent actions: (re)analyse with the weighted score, build interview prep, move to Interview/Offer/Closed."""
    from . import interview_prep, jd_intel
    r = job_or_404(jid)
    act = request.form.get("action")
    p = prof.load()
    if act == "analyse":
        an = jd_intel.analyse(g.con, p, r)
        flash(f"Weighted match {an['score']}/100" + (" (AI-assisted)" if an["ai_used"] else " (rule-based)") + ".")
    elif act == "prep":
        c = interview_prep.build(g.con, p, r)
        flash(f"Interview prep ready: {len(c['talking_points'])} talking points"
              + (f", {len(c['questions'])} likely questions." if c["ai_used"] else "."))
    elif act in ("Interview", "Offer", "Closed"):
        note = request.form.get("note", "").strip()
        if len(note) < 3:
            flash("Write what you received (e.g. 'Interview call from HR on 2 Jan').")
        else:
            db.set_status(g.con, jid, act, note)
            flash(f"Moved to {act}.")
    return redirect(url_for("job", jid=jid))
