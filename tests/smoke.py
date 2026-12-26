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
<tr><td><a href="https://www.naukri.com/job-listings-generative-ai-engineer-acme-analytics-pune-2-to-5-years-261226001111?src=alert">Generative AI Engineer</a>
<div>Acme Analytics</div><div>2-5 Yrs</div><div>Pune, Mumbai</div>
<div>Python, LangChain, LangGraph, RAG, LLM, FastAPI, Docker, Vector Databases</div><div>1 day ago</div>
<a href="https://www.naukri.com/job-listings-generative-ai-engineer-acme-analytics-pune-2-to-5-years-261226001111">Apply</a></td></tr>
<tr><td><a href="https://click.naukri.com/r?u=https%3A%2F%2Fwww.naukri.com%2Fjob-listings-java-backend-developer-zeta-bengaluru-4-to-8-years-261226002222">Java Backend Developer</a>
<div>Zeta Systems</div><div>4-8 Yrs</div><div>Bengaluru</div><div>Java, Spring Boot, Microservices, Kafka, AWS</div><div>2 days ago</div></td></tr>
<tr><td><a href="https://www.naukri.com/job-listings-ml-engineer-orbit-hyderabad-1-to-4-years-261226003333">ML Engineer</a>
<div>Orbit AI Labs</div><div>1-4 Yrs</div><div>Hyderabad</div><div>Machine Learning, PyTorch, Computer Vision, OpenCV, SQL, MLflow</div><div>Today</div><div>Early Applicant</div></td></tr>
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
assert g1["eligible"] == 1 and java["eligible"] == 0 and ml["eligible"] == 1 and ml["loc_ok"] == 0
assert ml["early_applicant"] == "yes"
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
print(cycle.run(send_email=False))
print("SMOKE OK")
