"""End-to-end smoke test in a throwaway JOBHUNT_HOME.  Usage:
   JOBHUNT_HOME=/tmp/jh-test PROFILE_SRC=/opt/job-hunt/data/profile.json python3 -m tests.smoke"""
import os
import shutil
import pathlib

HOME = pathlib.Path(os.environ["JOBHUNT_HOME"])
assert "test" in str(HOME), "refusing to run outside a test home"
shutil.rmtree(HOME, ignore_errors=True)
(HOME / "data").mkdir(parents=True)
(HOME / "secrets").mkdir()
shutil.copy(os.environ["PROFILE_SRC"], HOME / "data" / "profile.json")
from werkzeug.security import generate_password_hash  # noqa: E402
(HOME / "secrets" / "config.env").write_text(
    f"FLASK_SECRET=x\nCAPTURE_KEY=ck\nDASH_PASSWORD_HASH={generate_password_hash('pw')}\n")

from app import db, ingest_email, jobs, profile as prof, screening, cycle  # noqa: E402

ALERT = """<html><body><table>
<tr><td><a href="https://www.naukri.com/job-listings-generative-ai-engineer-acme-analytics-pune-2-to-5-years-261226001111?src=alert"><div>Generative AI Engineer</div>
<div>Acme Analytics</div><div>2-5 Yrs</div><div>Pune, Mumbai</div>
<div>Python, LangChain, LangGraph, RAG, LLM, FastAPI, Docker, Vector Databases</div><div>1 day ago</div></a>
<a href="https://www.naukri.com/job-listings-generative-ai-engineer-acme-analytics-pune-2-to-5-years-261226001111">Apply</a></td></tr>
<tr><td><a href="https://click.naukri.com/r?u=https%3A%2F%2Fwww.naukri.com%2Fjob-listings-java-backend-developer-zeta-bengaluru-4-to-8-years-261226002222"><div>Java Backend Developer</div>
<div>Zeta Systems</div><div>4-8 Yrs</div><div>Bengaluru</div><div>Java, Spring Boot, Microservices, Kafka, AWS</div><div>2 days ago</div></a></td></tr>
<tr><td><a href="https://www.naukri.com/job-listings-ml-engineer-orbit-hyderabad-1-to-4-years-261226003333"><div>ML Engineer</div>
<div>Orbit AI Labs</div><div>1-4 Yrs</div><div>Hyderabad</div><div>Machine Learning, PyTorch, Computer Vision, OpenCV, SQL, MLflow</div><div>Today</div><div>Early Applicant</div></a></td></tr>
</table></body></html>"""

con = db.connect()
stats = {}
found = ingest_email.parse_alert_html(ALERT, db.now())
print("parsed:", [(j["naukri_job_id"], j["title"], j.get("company"), j.get("experience_text"), j.get("location")) for j in found])
assert len(found) == 3, found
for j in found:
    jobs.add_job(con, j, stats)
# same email again -> nothing new
for j in ingest_email.parse_alert_html(ALERT, db.now()):
    jobs.add_job(con, j, stats)
# a re-post of job 1 with a new id -> duplicate
dup = dict(found[0]); dup["naukri_job_id"] = "261226009999"; dup["url"] = dup["url"].replace("001111", "009999")
_, outcome = jobs.add_job(con, dup, stats)
assert outcome == "duplicate", outcome
con.commit()

rows = {r["naukri_job_id"]: r for r in con.execute("SELECT * FROM jobs")}
g1, java, ml = rows["261226001111"], rows["261226002222"], rows["261226003333"]
print("genai:", g1["skills_ok"], g1["exp_ok"], g1["loc_ok"], g1["eligible"], g1["match_pct"])
print("java :", java["skills_ok"], java["exp_ok"], java["eligible"], java["match_pct"])
print("ml   :", ml["skills_ok"], ml["exp_ok"], ml["loc_ok"], ml["eligible"], ml["early_applicant"], ml["match_pct"])
# Rule: a Naukri job is never eligible (and shows no high %) until Naukri's own Keyskills tick is read.
assert g1["eligible"] == 0 and g1["skills_ok"] is None and g1["match_pct"] <= 40 and ml["eligible"] == 0
assert java["eligible"] == 0 and ml["loc_ok"] == 0 and ml["early_applicant"] == "yes"
# ...then the user opens them on Naukri; Naukri shows Keyskills ✓ + Work Experience ✓ -> eligible
for jid_ in (g1["id"], ml["id"], java["id"]):
    ok = 0 if jid_ == java["id"] else 1
    con.execute("UPDATE jobs SET nk_keyskills=?, nk_experience=?, nk_score_html='<div>Job match score</div>' WHERE id=?",
                (ok, ok, jid_))
    jobs.rescore(con, jid_)
con.commit()
rows = {r["naukri_job_id"]: r for r in con.execute("SELECT * FROM jobs")}
g1, java, ml = rows["261226001111"], rows["261226002222"], rows["261226003333"]
assert g1["eligible"] == 1 and java["eligible"] == 0 and ml["eligible"] == 1 and java["match_pct"] <= 40
print("after Naukri ticks: genai", g1["match_pct"], "ml", ml["match_pct"], "java", java["match_pct"])
print("stats:", stats)

p = prof.load()
for q in ["How many years of experience do you have in Python?",
          "How many years of Agentic AI experience do you have?",
          "How many years of experience do you have in Generative AI?",
          "How many years of Java experience?",
          "What is your total work experience?",
          "Do you know LangGraph?", "Have you worked with Kafka?",
          "What is your current CTC?", "Expected CTC?", "What is your notice period?",
          "Are you willing to relocate to Bengaluru?", "Last working day?",
          "Do you have 3 years experience in SQL?"]:
    print(f"  Q: {q}\n     -> {screening.answer(p, q)}")

# app as reviewed by a user, through the real web app
os.environ.setdefault("X", "1")
from app import web  # noqa: E402
c = web.app.test_client()
assert c.get("/").status_code == 302
r = c.post("/login", data={"password": "pw"}); assert r.status_code == 302
with c.session_transaction() as s:
    tok = s.get("csrf")
html = c.get("/").data.decode()
with c.session_transaction() as s:
    tok = s["csrf"]
for path in ["/", "/?view=all", "/?view=duplicates", "/add", "/resume", "/history", "/reports", "/settings", "/audit",
             f"/job/{g1['id']}", f"/job/{java['id']}"]:
    assert c.get(path).status_code == 200, path
# company-site job: prepare -> resume generated
c.post(f"/job/{g1['id']}/edit", data={"_csrf": tok, "app_method": "company", "company": g1["company"], "title": g1["title"],
                                     "location": g1["location"], "experience_text": g1["experience_text"],
                                     "key_skills": g1["key_skills"], "jd": g1["jd"]})
r = c.post(f"/job/{g1['id']}/prepare", data={"_csrf": tok}); assert r.status_code == 302
con2 = db.connect()
res = con2.execute("SELECT * FROM gen_resumes WHERE job_id=?", (g1["id"],)).fetchone()
print("resume A:", res["file_a"]); print("resume B:", res["file_b"])
assert pathlib.Path(res["file_a"]).read_bytes() == pathlib.Path(res["file_b"]).read_bytes()
# answers with NEEDS INPUT block approval
c.post(f"/job/{g1['id']}/questions", data={"_csrf": tok, "questions": "Expected CTC?\nAre you willing to relocate?"})
c.post("/approve", data={"_csrf": tok, "ids": [str(g1["id"])], "confirm": "yes"})
st = con2.execute("SELECT status FROM jobs WHERE id=?", (g1["id"],)).fetchone()[0]
assert st == "Pending Approval", st
q2 = con2.execute("SELECT id FROM screening WHERE job_id=? AND state='needs_input'", (g1["id"],)).fetchone()[0]
c.post(f"/job/{g1['id']}/answers", data={"_csrf": tok, f"ans_{q2}": "Yes, within Maharashtra"})
c.post("/approve", data={"_csrf": tok, "ids": [str(g1["id"])], "confirm": "yes"})
assert con2.execute("SELECT status FROM jobs WHERE id=?", (g1["id"],)).fetchone()[0] == "Approved"
# cannot mark applied without confirmation text
c.post(f"/job/{g1['id']}/result", data={"_csrf": tok, "outcome": "applied", "confirmation": ""})
assert con2.execute("SELECT status FROM jobs WHERE id=?", (g1["id"],)).fetchone()[0] == "Approved"
c.post(f"/job/{g1['id']}/result", data={"_csrf": tok, "outcome": "applied", "confirmation": "Application received email"})
assert con2.execute("SELECT status FROM jobs WHERE id=?", (g1["id"],)).fetchone()[0] == "Applied"
# the same job arriving again must be skipped
st2 = {}
_, outcome = jobs.add_job(con2, found[0], st2); assert outcome == "already_applied", outcome
con2.commit()
# capture endpoint needs the key
assert c.post("/capture", data={"k": "bad"}).status_code == 403
r = c.post("/capture", data={"k": "ck", "url": "https://www.naukri.com/job-listings-ai-engineer-foo-pune-3-to-6-years-261226004444",
                              "h1": "AI Engineer", "text": "AI Engineer\nFoo Labs\n3-6 Yrs\nPune\nApply on company site\nJob description\nBuild RAG with LangChain, Python, FastAPI, Docker.\nKey Skills\nPython\nRAG\nLangChain\nAbout company\nx"})
assert r.status_code == 302 and "capture=" in r.headers["Location"], r.headers
page = c.get(r.headers["Location"]).data.decode()
assert "Foo Labs" in page and "company" in page

# ---- real Naukri email formats (links wrapped in the tr.naukri.com tracker) ----
from urllib.parse import quote  # noqa: E402
def tr(u):
    return "https://tr.naukri.com/t?data=%7B%7D&redirect=" + quote(u, safe="")
NEO_EARLY = f"""<html><body><p>Neo</p><p>Your AI job agent</p><p>Early apply ends at 6 AM</p><p>Gen AI Engineer</p>
<p>Involead</p><p>Pune</p><p>3-6 Yrs</p><a href="{tr('https://www.naukri.com/job-apply-agent?navBarVisibility=false&notifType=new_job&jobId=261226007338&cta=apply_now')}">Apply now</a></body></html>"""
NEO_DONE = f"""<html><body><p>Neo successfully applied</p><p>Your application for</p><p>Principal Data Scientist</p><p>at</p>
<p>Benovymed Healthcare Private Limited</p><p>, Delhi / NCR has been submitted.</p>
<a href="{tr('https://www.naukri.com/job-apply-agent?notifType=auto_applied_job&jobId=231226925588&cta=tuple')}">Track application</a></body></html>"""
APPLIED = f"""<html><body><p>Your applications were sent, Good luck!</p>
<a href="{tr('https://www.naukri.com/job-listings-231226019789?xp=1&utm_source=appliedJD')}"><div>Applied AI Backend Engineer</div><div>Acronotics</div></a>
<p>Similar jobs for you</p>
<a href="{tr('https://www.naukri.com/job-listings-gen-ai-engineer-indium-software-hyderabad-bengaluru-3-to-7-years-241226010623?xp=3&utm_source=suggestedJD')}"><div>Gen AI Engineer</div><div>Indium Software</div><div>3.6</div><div>Hybrid - Hyderabad, Bengaluru</div></a></body></html>"""
NVITE = f"""<html><body><p>Ritesh, you're invited to apply to this job</p><p>Posted by Arting Digital</p><p>Sr. Associate Ai Ml Developer</p>
<p>Indore</p><p>2 - 7 years</p><p>6.0 lacs - 9.5 lacs</p><p>In office</p><p>Pytorch, Opencv, Computer Vision, yolo, Object Detection, Machine Learning</p>
<a href="{tr('http://my.naukri.com/AL/ResdexRMJMail/alid/x/redirectParam/applyBroadcastMail?f=261226803983&mid=261226803983')}">Apply now</a>
<p>Job description</p><p>Strong hands-on experience in Python and Machine Learning.</p><p>Expertise in Computer Vision and OpenCV.</p>
<p>Industry type</p><p>IT Services</p></body></html>"""
e1 = ingest_email.parse_email("Neo Early Alert: Involead is Hiring for Gen Ai Engineer.", NEO_EARLY, db.now())
e2 = ingest_email.parse_email("Your daily update: Jobs found & applied by your AI agent.", NEO_DONE, db.now())
e3 = ingest_email.parse_email("You applied for 3 jobs on 24 Dec", APPLIED, db.now())
e4 = ingest_email.parse_email("✉️ Job | Sr. Associate Ai Ml Developer in Indore", NVITE, db.now(), "<m1>")
for name, e in (("neo-early", e1), ("neo-applied", e2), ("applied", e3), ("nvite", e4)):
    print(name, [(j["_kind"], j["naukri_job_id"], j.get("title"), j.get("company"), j.get("location"), j.get("experience_text"),
                  j.get("early_applicant")) for j in e])
assert e1[0]["_kind"] == "early" and e1[0]["naukri_job_id"] == "261226007338" and e1[0]["early_applicant"] == "yes"
assert e1[0]["title"] == "Gen AI Engineer" and e1[0]["company"] == "Involead"
assert e2[0]["_kind"] == "applied_neo" and e2[0]["company"].startswith("Benovymed")
kinds = {j["naukri_job_id"]: j["_kind"] for j in e3}
assert kinds == {"231226019789": "applied", "241226010623": "new"}, kinds
assert e4[0]["naukri_job_id"].startswith("nvite-261226803983-") and e4[0]["company"] == "Arting Digital" and "OpenCV" in e4[0]["jd"] and e4[0]["experience_text"]
st = {}
for sub, e in (("neo", e1), ("neo done", e2), ("You applied", e3), ("nvite", e4)):
    for j in e:
        ingest_email.ingest_one(con2, dict(j), sub, st)
con2.commit()
print("ingest stats:", st)
assert st.get("applied_recorded") == 2
r = con2.execute("SELECT status, posted_date FROM jobs WHERE naukri_job_id='231226019789'").fetchone()
assert r["status"] == "Applied" and r["posted_date"] == "2026-12-23", dict(r)
# an "applied" job later arriving in an alert must be skipped
_, outcome = jobs.add_job(con2, {"naukri_job_id": "231226019789", "title": "Applied AI Backend Engineer",
                                  "url": "https://www.naukri.com/job-listings-231226019789"}, {})
assert outcome == "already_applied", outcome

# ---- Naukri's own job match score captured from the page ----
TICKS = '{"Early Applicant":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"},"Keyskills":{"cls":"ni-icon-cross","color":"rgb(110, 110, 110)"},"Location":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"},"Work Experience":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"}}'
sc = jobs.parse_match_score("<div>Job match score</div>", TICKS)
assert (sc["nk_early"], sc["nk_keyskills"], sc["nk_location"], sc["nk_experience"]) == (1, 0, 1, 1), sc
r = c.post("/capture", data={"k": "ck", "url": "https://www.naukri.com/job-listings-ai-ml-engineer-raincloudsglobal-pune-2-to-7-years-241226014076",
                              "h1": "AI/ML Engineer", "score": "<div>Job match score</div>", "ticks": TICKS,
                              "text": "AI/ML Engineer\nRainclouds Global Solutions\n2 - 7 years\nNot Disclosed\nPune\nPosted: 2 days ago\nApply\nJob match score\nEarly Applicant\nKeyskills\nLocation\nWork Experience\nJob description\nBuild RAG systems, agents, tool calling, Python backend, SQL, LLM features, FastAPI, Docker.\nKey Skills\nRAG\nLLM\nPython\nSQL\nAbout company\nx"})
loc = r.headers["Location"]; cid = loc.split("capture=")[1]
page = c.get(loc).data.decode()
assert "Rainclouds" in page
with c.session_transaction() as s:
    tok = s["csrf"]
r = c.post("/add", data={"_csrf": tok, "capture_id": cid, "source": "capture", "url": "https://www.naukri.com/job-listings-ai-ml-engineer-raincloudsglobal-pune-2-to-7-years-241226014076",
                         "title": "AI/ML Engineer", "company": "Rainclouds Global Solutions", "location": "Pune", "experience_text": "2 - 7 years",
                         "jd": "Build RAG systems, agents, tool calling, Python backend, SQL, LLM features, FastAPI, Docker.", "key_skills": "RAG, LLM, Python, SQL",
                         "app_method": "direct", "early_applicant": "unknown", "jd_source": "naukri-page", "posted_date": ""})
row = con2.execute("SELECT * FROM jobs WHERE naukri_job_id='241226014076'").fetchone()
print("rainclouds:", row["nk_keyskills"], row["nk_experience"], row["skills_ok"], row["exp_ok"], row["eligible"], row["early_applicant"])
assert row["nk_keyskills"] == 0 and row["skills_ok"] == 0 and row["eligible"] == 0 and row["early_applicant"] == "yes"
assert c.get(f"/job/{row['id']}").status_code == 200 and "Naukri" in c.get(f"/job/{row['id']}").data.decode()
assert c.get("/settings").status_code == 200

# ---- "Apply on company site" job, then the company's own careers page (Module 9) ----
Q_URL = "https://www.naukri.com/job-listings-data-scientist-quest-global-engineering-services-private-limited-mumbai-3-to-5-years-211226503499"
r = c.post("/capture", data={"k": "ck", "url": Q_URL, "h1": "Data Scientist", "apply_href": "https://careers.quest-global.com/job/12345",
                              "text": "Data Scientist\nQuest Global\n3.4\n3.9K Reviews\n3 - 5 years\nNot Disclosed\nMumbai\nPosted: 5 days ago\nApply on company site\n"
                                      "Job description\nStrong SQL skills, Databricks, Python, machine learning, AI assistants like Claude.\nKey Skills\nSQL\nPython\nDatabricks\nAbout company\nx"})
cid = r.headers["Location"].split("capture=")[1]
page = c.get(r.headers["Location"]).data.decode()
assert "careers.quest-global.com" in page and 'value="company" selected' in page, "company method/link not prefilled"
with c.session_transaction() as s:
    tok = s["csrf"]
c.post("/add", data={"_csrf": tok, "capture_id": cid, "source": "capture", "url": Q_URL, "title": "Data Scientist", "company": "Quest Global",
                     "location": "Mumbai", "experience_text": "3 - 5 years", "key_skills": "SQL, Python, Databricks", "app_method": "company",
                     "company_apply_url": "https://careers.quest-global.com/job/12345", "early_applicant": "unknown",
                     "jd": "Strong SQL skills, Databricks, Python, machine learning.", "jd_source": "naukri-page", "posted_date": ""})
q = con2.execute("SELECT * FROM jobs WHERE naukri_job_id='211226503499'").fetchone()
assert q["app_method"] == "company" and q["company_apply_url"].startswith("https://careers.quest-global.com")
r = c.post("/capture", data={"k": "ck", "url": "https://careers.quest-global.com/job/12345", "h1": "Data Scientist",
                              "text": "Data Scientist\nJob description\nWe need SQL, PySpark, Databricks, Python, MLflow, Docker and LLM experience.\nAbout company\nx"})
page = c.get(r.headers["Location"]).data.decode()
assert "Attach this JD" in page and "Quest Global" in page
cid = r.headers["Location"].split("capture=")[1]
c.post(f"/job/{q['id']}/attach", data={"_csrf": tok, "capture_id": cid})
q = con2.execute("SELECT * FROM jobs WHERE id=?", (q["id"],)).fetchone()
assert q["jd_source"] == "company-site" and "PySpark" in q["jd"], dict(q)
print("company-site JD attached:", q["jd"][:60])

# ---- Chrome extension endpoint ----
assert c.post("/api/capture", json={"url": "https://www.naukri.com/job-listings-x-261226001111"}).status_code == 403
api = web.app.test_client()  # no login session, key only (like the extension)
INNEFU = "https://www.naukri.com/job-listings-ai-ml-data-engineer-innefu-labs-new-delhi-3-to-8-years-231226500911"
TK = '{"Early Applicant":{"cls":"ni-icon-cross","color":"rgb(120, 120, 120)"},"Keyskills":{"cls":"ni-icon-cross","color":"rgb(120, 120, 120)"},"Location":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"},"Work Experience":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"}}'
r = api.post("/api/capture", headers={"X-Capture-Key": "ck"}, json={
    "url": INNEFU, "h1": "AI/ML & Data Engineer", "ticks": TK, "score": "<div>Job match score</div>", "apply_href": "",
    "text": "AI/ML & Data Engineer\nInnefu Labs\n3.7\n114 Reviews\n3 - 8 years\nNot Disclosed\nNew Delhi\nPosted: 3 days ago\nApply on company site\n"
            "Job description\nDeploy models through APIs, monitor data quality and model drift. Regression, tree-based models, Python, SQL.\nKey Skills\nPython\nSQL\nMachine Learning\nAbout company\nx"})
res = r.get_json()
print("api_capture:", r.status_code, {k: res.get(k) for k in ("title", "company", "eligible", "naukri", "app_method", "next_url", "remaining")})
assert r.status_code == 200 and res["naukri"]["Keyskills"] == 0 and res["naukri"]["Work Experience"] == 1 and res["eligible"] is False
assert res["app_method"] == "company" and res["company"] == "Innefu Labs"
TK_OK = TK.replace('"Keyskills":{"cls":"ni-icon-cross","color":"rgb(120, 120, 120)"}', '"Keyskills":{"cls":"ni-icon-check","color":"rgb(26, 160, 83)"}')
r = api.post("/api/capture", headers={"X-Capture-Key": "ck"}, json={"url": INNEFU, "h1": "AI/ML & Data Engineer", "ticks": TK_OK,
                                                                   "score": "<div>Job match score</div>", "text": "AI/ML & Data Engineer\nInnefu Labs\n3 - 8 years\nNew Delhi\nJob description\nPython SQL ML"})
res = r.get_json()
assert res["eligible"] is True and res["status"] in ("Shortlisted", "Pending Approval", "Saved"), res
print("re-check with Keyskills ✓ ->", res["status"])
assert c.get("/check/start").status_code == 302

# ---- job page showing Naukri's green "Applied" (user screenshot, Talent Join) -> recorded Applied, never listed ----
TJ = "https://www.naukri.com/job-listings-ai-engineer-talent-join-bengaluru-0-to-5-years-231226030918"

for applied_flag in (False, True):  # text fallback (bookmarklet) and the extension's DOM flag
    url = TJ if not applied_flag else TJ.replace("231226030918", "231226020110")
    r = api.post("/api/capture", headers={"X-Capture-Key": "ck"}, json={
        "url": url, "h1": "AI Engineer", "ticks": TK_OK, "score": "<div>Job match score</div>", "applied": applied_flag,
        "text": "AI Engineer\nTalent Join\n4.0\n8 Reviews\n0 - 5 years\n9-15 Lacs P.A.\nRemote\nHiring office located in Bengaluru\n"
                "Send me jobs like this\nPosted: 2 days ago\nOpenings: 1\nApplicants: 100+\n" + ("Apply" if applied_flag else "Applied") +
                "\nJob highlights\n3+ years in AI/ML with Voice AI, LLMs, Python\nJob description\nPython LLM RAG\nKey Skills\nPython\nLLM\nAbout company\nx"})
    res = r.get_json()
    assert res["outcome"] == "already_applied" and res["status"] == "Applied" and res["eligible"] in (True, False), res
    row = con2.execute("SELECT status FROM jobs WHERE url LIKE ?", ("%" + url[-12:],)).fetchone()
    assert row["status"] == "Applied"
    assert url not in c.get("/?view=shortlisted").data.decode() and url not in c.get("/?view=saved").data.decode()
print("Applied on Naukri page -> recorded Applied, hidden from lists")

# ---- search-results page cards (Freshness 3 days) ----
cards = [
    {"url": "https://www.naukri.com/job-listings-genai-engineer-acme-pune-3-to-6-years-241226111111?src=srp", "title": "GenAI Engineer",
     "text": "GenAI Engineer\nAcme AI\n3.9\n120 Reviews\n3-6 Yrs\nNot disclosed\nPune\nBuild LLM apps\nPython\nLLM\n2 Days Ago\nSave"},
    {"url": "https://www.naukri.com/job-listings-lead-ml-engineer-big-co-mumbai-8-to-12-years-241226222222", "title": "Lead ML Engineer",
     "text": "Lead ML Engineer\nBig Co\n8-12 Yrs\nMumbai\n1 Day Ago"},
    {"url": TJ, "title": "AI Engineer", "text": "AI Engineer\nTalent Join\n0-5 Yrs\nRemote\n2 Days Ago"},
]
from app import companies as _co  # noqa: E402
_co.upsert(con2, "Acme AI", "foreign_mnc", "manual"); con2.commit()
r = api.post("/api/capture_list", headers={"X-Capture-Key": "ck"}, json={"page_url": "https://www.naukri.com/ai-engineer-jobs?jobAge=3", "cards": cards})
res = r.get_json()
print("capture_list:", res)
assert res["new"] == 2 and res["already_applied"] == 1 and res["exp_mismatch"] == 1, res
g1 = con2.execute("SELECT * FROM jobs WHERE naukri_job_id='241226111111'").fetchone()
assert g1["company"] == "Acme AI" and g1["location"] == "Pune" and g1["exp_ok"] == 1 and g1["skills_ok"] is None and g1["status"] == "Discovered"
assert "GenAI Engineer" not in c.get("/").data.decode(), "unverified job must not be listed"
assert con2.execute("SELECT target_group FROM jobs WHERE naukri_job_id='241226111111'").fetchone()[0] == "foreign_mnc"
assert "jobAge=3" in c.get("/").data.decode()

print(cycle.run(send_email=False))
print("SMOKE OK")
