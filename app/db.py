"""SQLite persistence: jobs, screening answers, resumes, applications, audit log, runs."""
import datetime as dt
import json
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    naukri_job_id TEXT UNIQUE,
    url TEXT,
    url_norm TEXT UNIQUE,
    company TEXT DEFAULT '',
    title TEXT DEFAULT '',
    location TEXT DEFAULT '',
    experience_text TEXT DEFAULT '',
    salary TEXT DEFAULT '',
    employment_type TEXT DEFAULT '',
    posted_date TEXT,              -- YYYY-MM-DD when known
    first_seen TEXT NOT NULL,      -- ISO UTC
    source TEXT DEFAULT 'manual',  -- email | capture | manual
    jd TEXT DEFAULT '',
    jd_source TEXT DEFAULT '',     -- naukri-email | naukri-page | company-site | manual
    key_skills TEXT DEFAULT '',
    app_method TEXT DEFAULT 'unknown',  -- direct | company | unknown
    company_apply_url TEXT DEFAULT '',
    early_applicant TEXT DEFAULT 'unknown',  -- yes | no | unknown
    fingerprint TEXT,
    duplicate_of INTEGER,
    status TEXT NOT NULL DEFAULT 'Discovered',
    saved INTEGER DEFAULT 0,
    match_json TEXT,
    match_pct INTEGER,
    skills_ok INTEGER,
    exp_ok INTEGER,
    loc_ok INTEGER,
    eligible INTEGER DEFAULT 0,
    bucket TEXT,                   -- 3d | 7d | old
    notes TEXT DEFAULT '',
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_fp ON jobs(fingerprint);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS screening (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    ord INTEGER DEFAULT 0,
    question TEXT NOT NULL,
    answer TEXT DEFAULT '',
    state TEXT DEFAULT 'auto',     -- auto | needs_input | needs_confirm | edited
    note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS gen_resumes (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    file_a TEXT NOT NULL,          -- upload copy
    file_b TEXT NOT NULL,          -- user download copy
    primary_version INTEGER,
    changes_json TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    method TEXT,
    resume_ref TEXT,
    answers_json TEXT,
    approved_at TEXT,
    submitted_at TEXT,
    confirmation TEXT,
    reference_no TEXT,
    status TEXT,
    failure_reason TEXT
);

CREATE TABLE IF NOT EXISTS primary_resume (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    version INTEGER NOT NULL,      -- bumps only when CONTENT changes
    is_current INTEGER DEFAULT 0,
    content_status TEXT,           -- verified | changed-needs-review
    naukri_confirmed_at TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS processed_emails (
    message_id TEXT PRIMARY KEY,
    received TEXT,
    subject TEXT,
    jobs_found INTEGER
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    job_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started TEXT,
    finished TEXT,
    stats_json TEXT,
    report_text TEXT,
    errors TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

TERMINAL = ("Applied", "Rejected", "Duplicate Skipped")


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def ist_now():
    return dt.datetime.now(dt.timezone(dt.timedelta(minutes=config.IST_OFFSET_MIN)))


def connect():
    config.ensure_dirs()
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
    for col, typ in (("nk_keyskills", "INTEGER"), ("nk_experience", "INTEGER"), ("nk_location", "INTEGER"),
                     ("nk_early", "INTEGER"), ("nk_score_html", "TEXT"),
                     # 80-a-day upgrade (additive only; existing rows keep their data)
                     ("company_norm", "TEXT"),            # normalised company name -> companies table
                     ("verify_state", "TEXT DEFAULT 'unverified'"),  # unverified | verified | unreadable
                     ("verified_at", "TEXT"),
                     ("verify_attempts", "INTEGER DEFAULT 0"),
                     ("last_attempt_at", "TEXT"),
                     ("posted_text", "TEXT"),             # Naukri's own "Posted: 2 days ago" text
                     ("search_freshness", "INTEGER"),     # jobAge of the Naukri search the card came from
                     ("search_company_type", "TEXT"),     # Company type filter ticked on that search page
                     ("target_group", "TEXT"),            # foreign_mnc | indian_mnc | established | NULL
                     ("group_rank", "INTEGER")):
        if col.split()[0] not in have:  # Naukri's own job-match ticks: 1 = ✓, 0 = ✗, NULL = not captured
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
    have_a = {r[1] for r in con.execute("PRAGMA table_info(applications)")}
    if "auto_apply" not in have_a:  # 1 = you asked the extension to apply automatically on Naukri (additive)
        con.execute("ALTER TABLE applications ADD COLUMN auto_apply INTEGER DEFAULT 0")
    con.executescript(COMPANY_SCHEMA)
    con.executescript(AGENT_SCHEMA)
    return con


COMPANY_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    name_norm TEXT PRIMARY KEY,
    display TEXT,
    category TEXT NOT NULL DEFAULT 'unknown', -- foreign_mnc | indian_mnc | est_indian | est_foreign | established | startup | unknown
    confidence TEXT DEFAULT 'low',            -- high | medium | low
    source TEXT DEFAULT 'auto',               -- manual | naukri-filter | seed | auto
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_group ON jobs(target_group);
CREATE INDEX IF NOT EXISTS ix_jobs_cnorm ON jobs(company_norm);
"""


# AI Career Agent upgrade: new tables only (additive; nothing existing is altered or dropped).
AGENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY,          -- sha256(task|model|effort|system|prompt|schema)
    task TEXT, model TEXT, created_at TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
    response_json TEXT
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY,
    started TEXT, finished TEXT,
    trigger TEXT,                  -- daily | manual
    stats_json TEXT, errors TEXT
);
CREATE TABLE IF NOT EXISTS agent_tasks (
    id INTEGER PRIMARY KEY,
    run_id INTEGER,
    kind TEXT NOT NULL,            -- analyse | screening | resume | interview_prep | link_email
    job_id INTEGER,
    state TEXT NOT NULL DEFAULT 'queued',  -- queued | done | failed | skipped | needs_user
    result TEXT, error TEXT,
    attempts INTEGER DEFAULT 0,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_tasks_state ON agent_tasks(state);
CREATE TABLE IF NOT EXISTS job_analysis (
    job_id INTEGER PRIMARY KEY,
    score INTEGER,                 -- weighted 0-100 (30/20/20/10/10/5/5)
    breakdown_json TEXT,
    ai_used INTEGER DEFAULT 0,
    jd_hash TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS skill_evidence (
    skill TEXT PRIMARY KEY,
    level TEXT,                    -- verified | partial
    months INTEGER,
    sources_json TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY,
    job_id INTEGER,
    gen_resume_id INTEGER,
    version INTEGER,
    file_a TEXT, file_b TEXT,
    primary_version INTEGER,
    qa_state TEXT,                 -- pass | fail
    qa_json TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    from_state TEXT, to_state TEXT,
    note TEXT,
    ts TEXT
);
CREATE INDEX IF NOT EXISTS ix_appev_job ON application_events(job_id);
CREATE TABLE IF NOT EXISTS email_links (
    message_id TEXT,
    job_id INTEGER,
    kind TEXT,                     -- interview | rejection | assessment | recruiter
    subject TEXT,
    ts TEXT,
    PRIMARY KEY (message_id, job_id)
);
CREATE TABLE IF NOT EXISTS interview_prep (
    job_id INTEGER PRIMARY KEY,
    content_json TEXT,
    ai_used INTEGER DEFAULT 0,
    created_at TEXT
);
"""


def log(con, action, job_id=None, detail=None):
    if detail is not None and not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False)
    con.execute("INSERT INTO events(ts, job_id, action, detail) VALUES(?,?,?,?)",
                (now(), job_id, action, detail))


def get_setting(con, key, default=None):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except ValueError:
        return r["value"]


def set_setting(con, key, value):
    con.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))


class WorkflowError(ValueError):
    pass


def set_status(con, job_id, status, detail=None):
    """Single choke point for every job state change. Rules from workflow.py are enforced here."""
    from . import workflow
    r = con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
    old = r["status"] if r else None
    problem = workflow.check(old, status, detail)
    if problem:
        raise WorkflowError(problem)
    con.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=?", (status, now(), job_id))
    log(con, "status:" + status, job_id, detail)
    if old != status:
        note = detail if isinstance(detail, str) or detail is None else json.dumps(detail, ensure_ascii=False)
        con.execute("INSERT INTO application_events(job_id,from_state,to_state,note,ts) VALUES(?,?,?,?,?)",
                    (job_id, old, status, (note or "")[:500], now()))
