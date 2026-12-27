"""Tests for the AI Career Agent upgrade (workflow, AI layer, JD intelligence, resume QA, interview prep,
e-mail linking, orchestrator, control center). No network: the AI layer runs without a key here.
   JOBHUNT_HOME=/tmp/jh-test-agent PROFILE_SRC=/opt/job-hunt/data/profile.json python3 -u -m tests.test_agent"""
import copy
import json
import os
import pathlib
import shutil

HOME = pathlib.Path(os.environ["JOBHUNT_HOME"])
assert "test" in str(HOME), "refusing to run outside a test home"
shutil.rmtree(HOME, ignore_errors=True)
(HOME / "data").mkdir(parents=True)
(HOME / "secrets").mkdir()
shutil.copy(os.environ["PROFILE_SRC"], HOME / "data" / "profile.json")
from werkzeug.security import generate_password_hash  # noqa: E402
(HOME / "secrets" / "config.env").write_text(
    f"FLASK_SECRET=x\nCAPTURE_KEY=ck\nDASH_PASSWORD_HASH={generate_password_hash('pw')}\n")

from app import (agent, ai, db, email_responses, interview_prep, jd_intel, jobs, matcher,  # noqa: E402
                 profile as prof, resume_pdf, resume_qa, workflow)

con = db.connect()
con.isolation_level = None
P = prof.load()
PASSED = []


def ok(name):
    PASSED.append(name)
    print("  ✓", name)


JD = ("We are hiring an AI Engineer. Must have strong experience in Python, Machine Learning, Deep Learning and SQL. "
      "Required: hands-on with LLM, RAG and PyTorch. Nice to have: Docker, AWS. Responsibilities: build and deploy "
      "machine learning models, design data pipelines, collaborate with product teams, write clean Python code, "
      "evaluate model performance, mentor juniors. Bachelor's degree in Computer Science or Engineering. "
      "Contact hr.person@example.com or +91 98765 43210. Healthcare domain experience is a plus.")


def mk(n, status="Discovered", green=True, company=None):
    job = {"url": f"https://www.naukri.com/job-listings-ai-engineer-acme-{900000 + n}", "title": "AI Engineer",
           "company": company or f"Acme{n} Technologies", "experience_text": "2-6 Yrs", "location": "Pune",
           "jd": JD, "key_skills": "Python, Machine Learning, SQL, Deep Learning", "source": "search"}
    jid, _ = jobs.add_job(con, job)
    jobs.rescore(con, jid)
    if green:
        con.execute("UPDATE jobs SET verify_state='verified', nk_keyskills=1, nk_experience=1 WHERE id=?", (jid,))
    if status != "Discovered":
        con.execute("UPDATE jobs SET status=? WHERE id=?", (status, jid))
    return jid


# 1. schema
tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
need = {"ai_cache", "agent_runs", "agent_tasks", "job_analysis", "skill_evidence", "resume_versions",
        "application_events", "email_links", "interview_prep", "jobs", "applications"}
assert need <= tables, need - tables
ok("1 new tables created additively (old tables intact)")

# 2. workflow rules
j1 = mk(1)
try:
    db.set_status(con, j1, "Applied")
    raise AssertionError("Applied without confirmation was allowed")
except db.WorkflowError:
    pass
try:
    db.set_status(con, j1, "Interview", "call")
    raise AssertionError("Interview before Applied was allowed")
except db.WorkflowError:
    pass
try:
    db.set_status(con, j1, "Submitting", "x")
    raise AssertionError("Submitting before approval was allowed")
except db.WorkflowError:
    pass
db.set_status(con, j1, "Applied", "Naukri: Applied successfully")
try:
    db.set_status(con, j1, "Shortlisted")
    raise AssertionError("Applied job went back to a queue")
except db.WorkflowError:
    pass
db.set_status(con, j1, "Interview", "HR call on 2 Jan")
ev = con.execute("SELECT from_state,to_state FROM application_events WHERE job_id=? ORDER BY id", (j1,)).fetchall()
assert [tuple(e) for e in ev] == [("Discovered", "Applied"), ("Applied", "Interview")], [tuple(e) for e in ev]
assert con.execute("SELECT status FROM jobs WHERE id=?", (j1,)).fetchone()[0] == "Interview"
ok("2 workflow: Applied needs confirmation, no Interview before Applied, never back to a queue, timeline kept")

# 3. AI layer: off without key, redaction, cache
st = ai.status(con)
assert not st["enabled"] and "ANTHROPIC_API_KEY" in st["reason"], st
assert ai.call_json(con, "jd_extract", "sys", "prompt", {"type": "object"}) is None
r = ai.redact("mail me at a.b@x.com or +91 98765 43210, see https://x.com/a?token=SECRET")
assert "a.b@x.com" not in r and "98765" not in r and "SECRET" not in r and "https://x.com/a" in r, r
schema = {"type": "object"}
key = ai._cache_key("rephrase", ai.MODEL, ai.EFFORT["rephrase"], "sys", ai.redact("hello"), schema)
con.execute("INSERT INTO ai_cache(key,task,model,created_at,response_json) VALUES(?,?,?,?,?)",
            (key, "rephrase", ai.MODEL, db.now(), json.dumps({"cached": True})))
assert ai.call_json(con, "rephrase", "sys", "hello", schema) == {"cached": True}
ok("3 AI off without key (rule-based fallback), e-mail/phone/token redacted, cache answers repeat calls")

# 4. JD intelligence
j2 = mk(2)
an = jd_intel.analyse(con, P, con.execute("SELECT * FROM jobs WHERE id=?", (j2,)).fetchone())
assert sum(jd_intel.WEIGHTS.values()) == 100
assert set(an["parts"]) == set(jd_intel.WEIGHTS) and 0 <= an["score"] <= 100 and not an["ai_used"], an
assert "Python" in an["parts"]["mandatory"]["skills"], an["parts"]["mandatory"]
assert an["parts"]["domain"]["score"] in (50, 100)
job2 = con.execute("SELECT * FROM jobs WHERE id=?", (j2,)).fetchone()
assert not jd_intel.stale(con, job2) and jd_intel.get(con, j2)["score"] == an["score"]
con.execute("UPDATE jobs SET jd=jd||' Kubernetes.' WHERE id=?", (j2,))
assert jd_intel.stale(con, con.execute("SELECT * FROM jobs WHERE id=?", (j2,)).fetchone())
ok(f"4 weighted JD analysis 30/20/20/10/10/5/5 stored (score {an['score']}), re-run when JD changes")

# 5. resume QA
base = matcher.analyse(P, dict(job2))
t, _ = resume_pdf.tailor(P, base)
stem = P["file_stem"]
qa = resume_qa.check(P, t, (f"{stem}_27_12_2026.pdf", f"Acme_Corp_{stem}_27_12_2026_123456.pdf"))
assert qa["state"] == "pass", qa
bad = copy.deepcopy(t)
bad["experience"][0]["bullets"][0] += " Led a team of 20."
assert resume_qa.check(P, bad)["state"] == "fail"
bad2 = copy.deepcopy(t)
bad2["skills"][0]["items"] = bad2["skills"][0]["items"] + ["Rust"]
assert resume_qa.check(P, bad2)["state"] == "fail"
assert resume_qa.check(P, t, ("resume_final.pdf",))["state"] == "fail"
ok("5 resume QA: re-ordering passes; added words, added skills, wrong file name fail")

if shutil.which("wkhtmltopdf"):
    a, b, _ = resume_pdf.build(con, P, dict(job2), base, 1)
    v = con.execute("SELECT * FROM resume_versions WHERE job_id=?", (j2,)).fetchone()
    assert v and v["qa_state"] == "pass" and v["version"] == 1 and pathlib.Path(v["file_b"]).exists()
    resume_pdf.build(con, P, dict(job2), base, 1)
    assert con.execute("SELECT MAX(version) FROM resume_versions WHERE job_id=?", (j2,)).fetchone()[0] == 2
    ok("5b resume PDF built only after QA pass; version history v1, v2")

# 6. interview prep (rule-based): evidence lines are real resume bullets
prep = interview_prep.build(con, P, con.execute("SELECT * FROM jobs WHERE id=?", (j1,)).fetchone(), use_ai=False)
real = {b for e in P["experience"] for b in e["bullets"]} | {b for pr in P.get("projects", []) for b in pr["bullets"]}
for tp in prep["talking_points"]:
    for e in tp["evidence"]:
        assert e.split(": ", 1)[1] in real, e
assert interview_prep.get(con, j1) and not prep["ai_used"]
ok(f"6 interview prep: {len(prep['talking_points'])} talking points, all quoting real resume lines")

# 7. e-mail linking -> needs your confirmation, then state moves
j3 = mk(3, company="Zentrix Analytics")
db.set_status(con, j3, "Applied", "Naukri: Applied successfully")
assert email_responses.classify("Interview invitation – Data Scientist") == "interview"
assert email_responses.classify("Regarding your application: unfortunately") == "rejection"
assert email_responses.classify("Weekly newsletter") is None
assert email_responses.record(con, "<m1>", "Interview invitation from Zentrix Analytics", "hr@zentrix.com") == "interview"
assert email_responses.record(con, "<m1>", "Interview invitation from Zentrix Analytics", "hr@zentrix.com") is None
assert email_responses.record(con, "<m2>", "Interview invitation from Unknown Co", "hr@unknown.com") is None
assert con.execute("SELECT status FROM jobs WHERE id=?", (j3,)).fetchone()[0] == "Applied"  # nothing automatic
t_ = con.execute("SELECT * FROM agent_tasks WHERE job_id=? AND state='needs_user'", (j3,)).fetchone()
agent.resolve(con, t_["id"], True)
assert con.execute("SELECT status FROM jobs WHERE id=?", (j3,)).fetchone()[0] == "Interview"
ok("7 employer e-mail linked to the one matching applied job; state changes only after you confirm")

# 8. orchestrator
j4 = mk(4)
j5 = mk(5, green=False)
before = dict(con.execute("SELECT id,status FROM jobs").fetchall())
res = agent.run(con, "manual")
after = dict(con.execute("SELECT id,status FROM jobs").fetchall())
assert before == after, "agent changed a job state"
assert jd_intel.get(con, j4) and not jd_intel.get(con, j5), "agent must analyse only ✓✓ jobs"
assert res["skills"] > 10 and con.execute("SELECT COUNT(*) FROM skill_evidence").fetchone()[0] == res["skills"]
assert interview_prep.get(con, j3), "interview prep for jobs in Interview"
assert con.execute("SELECT finished FROM agent_runs WHERE id=?", (res["run_id"],)).fetchone()[0]
db.set_setting(con, "agent:paused", True)
assert agent.run(con, "daily") == {"paused": True}
db.set_setting(con, "agent:paused", False)
ok("8 orchestrator: analyses ✓✓ jobs only, skill evidence synced, prep for interviews, never changes states, pause works")

# 9. web: control center, job page panels, workflow error is a message not a crash
from app import web  # noqa: E402
c = web.app.test_client()
with c.session_transaction() as s_:
    s_["ok"], s_["csrf"] = True, "t"
r = c.get("/agent")
assert r.status_code == 200 and b"Automation control center" in r.data and b"ANTHROPIC_API_KEY" in r.data
r = c.get(f"/job/{j2}")
assert r.status_code == 200 and b"Weighted match" in r.data and b"Resume versions" in r.data or not shutil.which("wkhtmltopdf")
r = c.get(f"/job/{j3}")
assert r.status_code == 200 and b"Interview prep" in r.data and b"Application timeline" in r.data
r = c.post(f"/job/{j4}/agent", data={"_csrf": "t", "action": "Offer", "note": "offer letter"})
assert r.status_code == 302 and con.execute("SELECT status FROM jobs WHERE id=?", (j4,)).fetchone()[0] != "Offer"
r = c.post(f"/job/{j3}/agent", data={"_csrf": "t", "action": "Offer", "note": "offer letter received"})
assert con.execute("SELECT status FROM jobs WHERE id=?", (j3,)).fetchone()[0] == "Offer"
r = c.post("/agent", data={"_csrf": "t", "action": "switches", "ai_enabled": "1", "daily_cap": "25"})
assert r.status_code == 302 and db.get_setting(con, "ai:daily_cap") == 25
r = c.post("/agent", data={"_csrf": "bad", "action": "run"})
assert r.status_code in (400, 403), r.status_code
ok("9 control center + job panels render; Offer blocked before Applied (no crash); CSRF still enforced")

# 10. one job per company on the dashboard: the freshest wins
import datetime as dt  # noqa: E402
from app import allocate, companies  # noqa: E402
companies.upsert(con, "Globex Systems", "foreign_mnc", "naukri-filter", "high")
ids = []
for n, age in ((20, 5), (21, 1), (22, 2)):
    d = db.ist_now().date() - dt.timedelta(days=age)
    jid, _ = jobs.add_job(con, {"url": f"https://www.naukri.com/job-listings-ml-engineer-globex-{d:%d%m%y}{n:06d}",
                                "title": f"ML Engineer {n}", "company": "Globex Systems", "experience_text": "2-6 Yrs",
                                "location": "Pune", "posted_date": d.isoformat(), "posted_text": f"{age} days ago",
                                "source": "search", "jd": JD})
    jobs.rescore(con, jid)
    con.execute("UPDATE jobs SET verify_state='verified', nk_keyskills=1, nk_experience=1 WHERE id=?", (jid,))
    ids.append(jid)
companies.sync_jobs(con)
allocate.allocate(con)
sec = allocate.section_summary(con, "foreign_mnc")
globex = [r["id"] for r in sec["rows"] if r["company"] == "Globex Systems"]
assert globex == [ids[1]], (globex, ids)
assert sec["same_company_hidden"] >= 2
q = c.get("/")
assert q.status_code == 200 and b"1 freshest job each" in q.data
ok("10 dashboard: one job per company (the freshest, 1 day old), 2 older Globex jobs hidden")

# 11. Data Engineer titles are skipped (rule of 27 Dec 2026); other roles unaffected
for t in ("Data Engineer", "Associate Data Engineer", "Senior Big Data Engineer", "ODI Data Engineer",
          "Data Engineer (Microsoft Fabric)"):
    assert not allocate.role_ok(t), t
for t in ("AI Engineer", "Data Scientist", "ML Engineer", "Agentic AI Engineer", "Generative AI Engineer"):
    assert allocate.role_ok(t), t
for t in ("Data Analyst", "Python Developer", "Sr Consultant - AI AND DATA"):
    assert not allocate.role_ok(t), t
ok("11 only your roles (Data Scientist, AI / Agentic / Gen AI / ML Engineer); Data Engineer, Analyst, Python Dev skipped")

# 12. right-hand suggestions: cut-off company names are not kept; no experience on the card -> queued for
#     checking; after the check the job page's experience must fit; one job per company still holds
card = jobs.parse_search_card("https://www.naukri.com/job-listings-full-stack-genai-engineer-learntube-241226023580",
                              "Full Stack GenAI Engineer",
                              "Full Stack GenAI Engineer\nLearnTube.ai (Backed by G...\nMumbai (All Areas)\nPosted 2 days ago")
assert not card.get("company") and card["posted_text"].endswith("2 days ago") and card.get("posted_date"), card
r = c.post("/api/capture_list", headers={"X-Capture-Key": "ck"}, json={
    "page_url": "https://www.naukri.com/job-listings-python-ai-engineer-learntube-241226023579", "suggestions": True,
    "company_types": [], "cards": [{"url": card["url"], "title": card["title"],
                                    "text": "Full Stack GenAI Engineer\nLearnTube.ai (Backed by G...\nMumbai (All Areas)\nPosted 2 days ago"}]})
assert r.status_code == 200, r.data
sj = con.execute("SELECT * FROM jobs WHERE url=?", (card["url"],)).fetchone()
assert sj["source"] == "suggested" and sj["target_group"] is not None, dict(sj)
con.execute("UPDATE jobs SET verify_state='verified', nk_keyskills=1, nk_experience=1, experience_text='0-2 Yrs' WHERE id=?", (sj["id"],))
allocate.allocate(con)
assert con.execute("SELECT target_group FROM jobs WHERE id=?", (sj["id"],)).fetchone()[0] is None
loc = jobs.parse_search_card("https://www.naukri.com/job-listings-ai-ml-engineer-optum-hyderabad-301126004825", "Ai Ml Engineer",
                             "Ai Ml Engineer\nHybrid - Hyderabad, Bengaluru\nPosted 2 days ago")
assert not loc.get("company"), loc
loc2 = jobs.parse_search_card("https://www.naukri.com/job-listings-gen-ai-engineer-x-chennai-301126004826", "Gen AI Engineer",
                              "Gen AI Engineer\nChennai\nPosted 1 day ago")
assert not loc2.get("company"), loc2
jid2, _ = jobs.add_job(con, {"url": card["url"], "title": card["title"], "company": "LearnTube.ai (Backed by Google)",
                             "source": "capture"})
assert con.execute("SELECT company FROM jobs WHERE id=?", (jid2,)).fetchone()[0] == "LearnTube.ai (Backed by Google)"
ok("12 right-hand suggestions saved (cut-off company names dropped); unknown experience is checked first, then must fit")

# 13. auto-apply: only jobs you approved for it; answers only from approved facts / your own answers; a question
#     without one stops the job; Applied only with Naukri's confirmation; never applied twice
from app import autoapply  # noqa: E402
assert autoapply.match_option("3.4", ["0-1 years", "1-3 years", "3-5 years", "5+ years"]) == 2
assert autoapply.match_option("3", ["1-3 Years", "3-5 Years"]) == 1
assert autoapply.match_option("Yes", ["Yes", "No"]) == 0
assert autoapply.match_option("Pune, Maharashtra", ["Mumbai", "Pune", "Delhi"]) == 1
assert autoapply.match_option(P["facts"]["notice_period"], ["Immediate", "15 days", "30 days"]) == 0
assert autoapply.match_option("9,00,000", ["5-8 LPA", "8-12 LPA"]) is None  # different units: never guessed
assert autoapply.text_to_type("9,00,000") == "900000"
if not con.execute("SELECT 1 FROM primary_resume WHERE is_current=1 AND naukri_confirmed_at IS NOT NULL").fetchone():
    con.execute("INSERT INTO primary_resume(filename,uploaded_at,text_hash,file_hash,stored_path,version,is_current,"
                "content_status,naukri_confirmed_at) VALUES('r.pdf',?,'h','h','/x',1,1,'verified',?)", (db.now(), db.now()))
H = {"X-Capture-Key": "ck"}
U = "https://www.naukri.com/job-listings-ai-engineer-acme-auto-pune-271226900001"
ja, _ = jobs.add_job(con, {"url": U, "title": "AI Engineer", "company": "Acme Auto", "source": "capture"})
U2 = "https://www.naukri.com/job-listings-ml-engineer-beta-auto-pune-271226900002"
jb, _ = jobs.add_job(con, {"url": U2, "title": "ML Engineer", "company": "Beta Auto", "source": "capture"})
for j_ in (ja, jb):
    con.execute("UPDATE jobs SET verify_state='verified', nk_keyskills=1, nk_experience=1, app_method='direct', "
                "status='Approved' WHERE id=?", (j_,))
con.execute("INSERT INTO applications(job_id,method,approved_at,status,auto_apply) VALUES(?,?,?,?,1)", (ja, "direct", db.now(), "Approved"))
con.execute("INSERT INTO applications(job_id,method,approved_at,status,auto_apply) VALUES(?,?,?,?,0)", (jb, "direct", db.now(), "Approved"))
st_ = lambda j_: con.execute("SELECT status FROM jobs WHERE id=?", (j_,)).fetchone()[0]  # noqa: E731
assert [x["id"] for x in autoapply.queue(con)] == [ja]
assert c.post("/api/apply/start", headers={"X-Capture-Key": "bad"}, json={"url": U}).status_code == 403
r = c.post("/api/apply/start", headers=H, json={"url": U2}).get_json()
assert r["ok"] is False and "did not approve" in r["reason"] and st_(jb) == "Approved", r
r = c.post("/api/apply/start", headers=H, json={"url": U}).get_json()
assert r["ok"] and st_(ja) == "Submitting", r
r = c.post("/api/apply/answer", headers=H, json={"url": U, "question": "What is your expected CTC?", "options": []}).get_json()
assert r["answer"] == "900000", r
r = c.post("/api/apply/answer", headers=H, json={"url": U, "question": "Total experience?",
                                                 "options": ["0-1 Years", "1-3 Years", "3-5 Years"]}).get_json()
assert r["option"] == 2, r
r = c.post("/api/apply/answer", headers=H, json={"url": U, "question": "Are you willing to relocate to Hyderabad?",
                                                 "options": ["Yes", "No"]}).get_json()
assert r["stop"], r
assert con.execute("SELECT state FROM screening WHERE job_id=? AND question LIKE '%relocate%'", (ja,)).fetchone()[0] == "needs_input"
r = c.post("/api/apply/result", headers=H, json={"url": U, "outcome": "needs_input", "detail": "relocate?"}).get_json()
assert st_(ja) == "Pending Approval" and r["next_url"] is None, r
# you answer it yourself, approve again -> the same question is answered with YOUR answer next time
con.execute("UPDATE screening SET answer='Yes', state='edited' WHERE job_id=? AND question LIKE '%relocate%'", (ja,))
con.execute("UPDATE jobs SET status='Approved' WHERE id=?", (ja,))
con.execute("INSERT INTO applications(job_id,method,approved_at,status,auto_apply) VALUES(?,?,?,?,1)", (ja, "direct", db.now(), "Approved"))
assert c.post("/api/apply/start", headers=H, json={"url": U}).get_json()["ok"]
r = c.post("/api/apply/answer", headers=H, json={"url": U, "question": "Are you willing to relocate to Hyderabad?",
                                                 "options": ["Yes", "No"]}).get_json()
assert r["option"] == 0, r
r = c.post("/api/apply/result", headers=H, json={"url": U, "outcome": "applied", "detail": ""}).get_json()
assert r["outcome"] == "stopped" and st_(ja) == "Failed", r  # no confirmation text -> never recorded as applied
assert c.post(f"/autoapply/retry/{ja}", data={"_csrf": "t"}).status_code == 302 and st_(ja) == "Approved"
assert c.post("/api/apply/start", headers=H, json={"url": U}).get_json()["ok"]
r = c.post("/api/apply/result", headers=H, json={"url": U, "outcome": "applied",
                                                 "detail": "You have successfully applied to AI Engineer"}).get_json()
assert r["outcome"] == "applied" and st_(ja) == "Applied", r
assert "successfully applied" in con.execute("SELECT confirmation FROM applications WHERE job_id=? ORDER BY id DESC",
                                             (ja,)).fetchone()[0]
r = c.post("/api/apply/start", headers=H, json={"url": U}).get_json()
assert r["ok"] is False and "never applied twice" in r["reason"] and st_(ja) == "Applied", r
assert c.get("/autoapply").status_code == 200 and b"successfully applied" in c.get("/autoapply").data
ok("13 auto-apply: approved jobs only, answers only from approved facts / your answers, stops on unknown "
   "questions, Applied only with Naukri's confirmation, never twice")

print(f"AGENT TESTS OK ({len(PASSED)} checks)")
