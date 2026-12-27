"""Regression tests for the strict dashboard (two MNC sections, only Naukri ✓✓ jobs, verification states, Next-job queue).
   JOBHUNT_HOME=/tmp/jh-test-up PROFILE_SRC=/opt/job-hunt/data/profile.json python3 -m tests.test_upgrade"""
import datetime as dt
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

from app import allocate, companies, db, jobs  # noqa: E402

con = db.connect()
con.isolation_level = None  # autocommit: the web app under test uses its own connection
TODAY = db.ist_now().date()
_n = [100000]
PASSED = []


def ok(name):
    PASSED.append(name)
    print("  ✓", name)


def reset():
    for t in ("applications", "screening", "gen_resumes", "jobs", "companies"):
        con.execute(f"DELETE FROM {t}")
    con.commit()


def mk(company, cat, age, exp="3-8 Yrs", title=None, source="naukri-filter"):
    _n[0] += 1
    d = TODAY - dt.timedelta(days=age)
    nid = f"{d:%d%m%y}{_n[0]:06d}"
    if cat:
        companies.upsert(con, company, cat, source, "high")
    job = {"url": f"https://www.naukri.com/job-listings-ai-engineer-x-{nid}", "title": title or f"AI Engineer {_n[0]}",
           "company": company, "experience_text": exp, "location": "Pune", "posted_date": d.isoformat(),
           "posted_text": f"{age} days ago", "source": "search"}
    jid, outcome = jobs.add_job(con, job)
    jobs.rescore(con, jid)
    return jid


def group(g):
    return [r[0] for r in con.execute("SELECT id FROM jobs WHERE target_group=? ORDER BY group_rank", (g,))]


def green(*jids, ks=1, ex=1):
    for j in jids:
        con.execute("UPDATE jobs SET verify_state='verified', nk_keyskills=?, nk_experience=? WHERE id=?", (ks, ex, j))


def shown(g):
    return [r["id"] for r in allocate.section_summary(con, g)["rows"]]


# ---------------- strict two sections ----------------
print("Sections:")
reset()
ids = [mk(f"Foreign{i}", "foreign_mnc", i % 3) for i in range(35)]
allocate.allocate(con)
assert shown("foreign_mnc") == [], "nothing is displayed before Naukri verification"
s = allocate.section_summary(con, "foreign_mnc")
assert s["to_verify"] == 35 and s["shortfall"] == 20
ok("1. unverified jobs are never displayed (35 waiting, shortfall 20 reported)")
green(*ids)
s = allocate.section_summary(con, "foreign_mnc")
assert s["companies"] == 35 and s["shortfall"] == 0 and s["window_days"] == 3
ok("2. ✓✓ jobs displayed; 35 companies within 3 days -> target 20 met, no widening")

reset()
a = mk("ForA", "foreign_mnc", 1); b = mk("ForB", "foreign_mnc", 1); c_ = mk("ForC", "foreign_mnc", 1); d = mk("ForD", "foreign_mnc", 1)
green(a); green(b, ks=0); green(c_, ex=0)
con.execute("UPDATE jobs SET verify_state='unreadable' WHERE id=?", (d,))
allocate.allocate(con)
assert shown("foreign_mnc") == [a]
ok("3. ✗ Keyskills, ✗ Work Exp and unreadable jobs hidden; only ✓✓ shown")

reset()
j3 = [mk(f"F3_{i}", "foreign_mnc", 2) for i in range(5)]
j7 = [mk(f"F7_{i}", "foreign_mnc", 6) for i in range(5)]
j15 = [mk(f"F15_{i}", "foreign_mnc", 12) for i in range(5)]
j20 = mk("F20", "foreign_mnc", 20)
allocate.allocate(con); green(*j3, *j7, *j15, j20)
s = allocate.section_summary(con, "foreign_mnc")
assert s["window_days"] == 7 and s["companies"] == 10 and s["shortfall"] == 10, s
assert not set(j15) & set(shown("foreign_mnc")) and j20 not in shown("foreign_mnc")
ok("4. short of 20 -> widened 3 -> 7 days, never beyond (12- and 20-day jobs not used); shortfall 10 reported")

reset()
ind = [mk(f"Ind{i}", "indian_mnc", 1) for i in range(22)] + [mk("IndOld", "indian_mnc", 6)]
allocate.allocate(con); green(*ind)
s = allocate.section_summary(con, "indian_mnc")
assert s["window_days"] == 3 and s["companies"] == 22 and s["shortfall"] == 0 and ind[-1] not in shown("indian_mnc")
ok("5. Indian MNC target 20 met within 3 days -> 7-day job not used")

reset()
x1 = mk("Same Co", "indian_mnc", 1, title="Data Scientist"); x2 = mk("Same Co", "indian_mnc", 1, title="ML Engineer")
allocate.allocate(con); green(x1, x2)
assert allocate.section_summary(con, "indian_mnc")["companies"] == 1
ok("6. targets count DIFFERENT companies (2 jobs at one company = 1)")

reset()
st = mk("TinyStartup", "startup", 1); est = mk("BigCorp", "established", 1); unk = mk("Mystery Pvt Ltd", None, 1)
allocate.allocate(con)
assert not (set(group("foreign_mnc")) | set(group("indian_mnc"))) & {st, est, unk}
assert {st, est, unk} <= set(group("other")), "non-MNC companies go to the fallback section C"
assert companies.category_of(con, "Mystery Pvt Ltd") == "unknown"
green(st, est, unk)
assert shown("other") == [], "C needs ✓ Early Applicant or ✓ Location as well"
con.execute("UPDATE jobs SET nk_early=1 WHERE id=?", (st,)); con.execute("UPDATE jobs SET nk_location=1 WHERE id=?", (est,))
assert set(shown("other")) == {st, est} and allocate.section_summary(con, "other")["target"] == 40
ok("7. startups / corporates / unknown never in the MNC sections; in C only with ✓✓ + ✓ Early Applicant or ✓ Location")

reset()
E = {e: mk(f"Exp{i}", "foreign_mnc", 1, exp=e) for i, e in enumerate(
    ["3-8 Yrs", "2-7 Yrs", "2-5 Yrs", "3-7 Yrs", "2-4 Yrs", "0-2 Yrs", "0-3 Yrs", "1-3 Yrs", "5-10 Yrs", "6-9 Yrs", "8-12 Yrs"])}
allocate.allocate(con)
g1 = set(group("foreign_mnc"))
assert all(E[e] in g1 for e in ("3-8 Yrs", "2-7 Yrs", "2-5 Yrs", "3-7 Yrs", "2-4 Yrs"))
ok("8. experience 3-8 / 2-7 / 2-5 / 3-7 accepted")
assert not g1 & {E[e] for e in ("0-2 Yrs", "0-3 Yrs", "1-3 Yrs", "5-10 Yrs", "6-9 Yrs", "8-12 Yrs")}
ok("9. experience 0-2, 0-3, 1-3 (below your 3.4 yrs) and 5+ years excluded")

reset()
s1 = mk("ForS1", "foreign_mnc", 1, title="Senior Data Scientist", exp="3-6 Yrs")
s2 = mk("ForS2", "foreign_mnc", 1, title="Lead ML Engineer", exp="4-8 Yrs")
s3 = mk("ForS3", "foreign_mnc", 1, title="AI Architect", exp="")
allocate.allocate(con)
g1 = set(group("foreign_mnc"))
assert s1 in g1 and s2 not in g1 and s3 not in g1
ok("10. senior/lead/architect titles only when experience fits (Senior 3-6 yes, Lead 4-8 no)")

reset()
a = mk("Foreign1", "foreign_mnc", 1)
r_ = mk("Foreign2", "foreign_mnc", 1)
dup = mk("Foreign1", "foreign_mnc", 1, title=con.execute("SELECT title FROM jobs WHERE id=?", (a,)).fetchone()[0])
jobs.mark_applied_external(con, dict(con.execute("SELECT * FROM jobs WHERE id=?", (a,)).fetchone()), "test")
db.set_status(con, r_, "Rejected", "test")
green(a, r_)
allocate.allocate(con)
placed = sum((group(g) for g in allocate.TARGETS), [])
assert a not in placed and a not in shown("foreign_mnc")
ok("12. already applied jobs excluded")
assert r_ not in placed
ok("13. previously rejected jobs excluded")
assert con.execute("SELECT status FROM jobs WHERE id=?", (dup,)).fetchone()[0] == "Duplicate Skipped" and dup not in placed
ok("8b. re-posted duplicate (same company + title) skipped")

# seed + normalisation
reset()
companies.seed(con)
assert companies.category_of(con, "Accenture Solutions Pvt. Ltd.") == "foreign_mnc"
assert companies.category_of(con, "Infosys Limited") == "indian_mnc"
assert companies.normalize("Rainclouds Global Solutio...") == companies.normalize("Rainclouds Global Solutions")
companies.upsert(con, "Accenture", "est_foreign", "manual")
companies.seed(con)
assert companies.category_of(con, "Accenture") == "est_foreign", "seed must never override a manual choice"
ok("companies: suffixes/truncation normalised; manual classification never overwritten")

# ---------------- PART 1: verification + Next job (through the real endpoint) ----------------
print("Verification / Next job:")
reset()
from app import web  # noqa: E402
api = web.app.test_client()
H = {"X-Capture-Key": "ck"}
q = [mk(f"Foreign{i}", "foreign_mnc", 1) for i in range(4)]
allocate.allocate(con)
con.commit()
U = {j: con.execute("SELECT url FROM jobs WHERE id=?", (j,)).fetchone()[0] for j in q}
PAGE = "{t}\nForeign{i}\n3 - 8 years\nPune\nPosted: 1 day ago\nApply\nJob description\nPython LLM\nKey Skills\nPython\nAbout company\nx"
TK = lambda ks, ex: json.dumps({"Keyskills": {"v": ks}, "Work Experience": {"v": ex}, "Location": {"v": 1}, "Early Applicant": {"v": 0}})  # noqa: E731


def capture(jid, ticks, score="<div>Job match score</div>"):
    row = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    r = api.post("/api/capture", headers=H, json={"url": row["url"], "h1": row["title"], "ticks": ticks, "score": score,
                                                  "text": PAGE.format(t=row["title"], i=0)})
    assert r.status_code == 200, r.data
    return r.get_json()


with web.app.test_request_context():
    from flask import g
    g.con = db.connect()
    first, n0 = web.next_to_check()
assert first["id"] == q[0] and n0 == 4
res = capture(q[0], TK(1, 1))
assert res["verdict"] == "match" and res["eligible"] and res["verify_state"] == "verified"
assert res["next_url"] == U[q[1]] and res["remaining"] == 3
ok("17. Next job opens the correct next record (verified job leaves the queue)")
res = capture(q[1], "{}", score="")
assert res["verdict"] == "not_verified" and res["naukri"]["Keyskills"] is None
row = con.execute("SELECT * FROM jobs WHERE id=?", (q[1],)).fetchone()
assert row["verify_state"] == "unreadable" and row["nk_keyskills"] is None and row["status"] != "Rejected"
assert res["next_url"] == U[q[2]] and res["next_url"] != U[q[1]]
ok("16/18. missing match score -> NOT VERIFIED (not 'no match'); queue moves on, same job not reopened")
res = capture(q[2], TK(0, 1))
assert res["verdict"] == "no_match" and not res["eligible"]
assert q[2] not in group("foreign_mnc")
ok("14/15 (server). ✓/✗ from the extension honoured; confirmed mismatch leaves the section")
res = capture(q[0], "{}", score="")
row = con.execute("SELECT * FROM jobs WHERE id=?", (q[0],)).fetchone()
assert row["nk_keyskills"] == 1 and row["verify_state"] == "verified"
ok("stale-data fix: a failed re-read never wipes ticks verified earlier")
with web.app.test_request_context():
    from flask import g
    g.con = db.connect()
    blk = {j: " ".join(web.approval_blockers(g.con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone())) for j in q[:3]}
assert "Not verified on Naukri" not in blk[q[0]] and "✗" not in blk[q[0]], blk[q[0]]
assert "Not verified on Naukri" in blk[q[1]] and "✗ Keyskills" in blk[q[2]], blk
ok("approval blocked until Naukri shows ✓ Keyskills and ✓ Work Experience (not verified / ✗ cannot be approved)")

# search page with Naukri's Company type filter ticked
cards = [{"url": f"https://www.naukri.com/job-listings-ml-engineer-newco-pune-3-to-6-years-{TODAY:%d%m%y}88880{i}",
          "title": f"ML Engineer {i}", "text": f"ML Engineer {i}\nNewCo{i} Labs\n3-6 Yrs\nPune\n1 Day Ago"} for i in range(3)]
r = api.post("/api/capture_list", headers=H, json={"page_url": "https://www.naukri.com/ml-engineer-jobs?k=ml&experience=3&jobAge=3",
                                                   "cards": cards, "company_types": ["Foreign MNC"]}).get_json()
assert r["classified_as"] == "Foreign MNC" and r["freshness_filter_days"] == 3 and r["new"] == 3, r
assert companies.category_of(con, "NewCo1 Labs") == "foreign_mnc"
r = api.post("/api/capture_list", headers=H, json={"page_url": "https://www.naukri.com/x-jobs?jobAge=3", "cards": cards,
                                                   "company_types": ["Foreign MNC", "Startup"]}).get_json()
assert r["classified_as"] is None
ok("Naukri 'Company type' filter recorded only when exactly one type is ticked")
card = [{"url": f"https://www.naukri.com/job-listings-data-scientist-acme-noida-4-to-6-years-{TODAY:%d%m%y}777001",
         "title": "Data Scientist", "text": "Data Scientist\nAcme Analytics Pvt Ltd\n3.5+\nForeign MNC\nService\n4-6 Yrs\n8-13 Lacs P.A.\nNoida, Mumbai\n2 Days Ago"}]
r = api.post("/api/capture_list", headers=H, json={"page_url": "https://www.naukri.com/x-jobs", "cards": card}).get_json()
assert r.get("tagged") == 1 and companies.category_of(con, "Acme Analytics") == "foreign_mnc", r
ok("company type read from Naukri's own 'Foreign MNC' chip on the card (no filter needed)")

# 19. dashboard = database
green(q[0])
allocate.allocate(con)
c = web.app.test_client()
with c.session_transaction() as s_:
    s_["ok"], s_["csrf"] = True, "t"
html = c.get("/").data.decode()
gc = allocate.group_counts(con)
assert "Section A · Foreign MNC" in html and "Section B · Indian MNC" in html
assert f"{gc['foreign_mnc']['companies']} <small" in html and "/ 20 companies" in html and "Other companies" in html
fa = con.execute("SELECT * FROM jobs WHERE id=?", (q[0],)).fetchone()
nm = con.execute("SELECT * FROM jobs WHERE id=?", (q[2],)).fetchone()
assert fa["title"] in html and nm["title"] not in html, "only ✓✓ jobs are displayed"
for v in ("sections", "pending", "approved", "saved", "applied", "failed", "all", "needs_jd"):
    assert c.get(f"/?view={v}&cat=foreign_mnc&fresh=15&match=unverified&exp=3plus").status_code == 200, v
assert c.get("/companies?show=all").status_code == 200
key = companies.normalize("NewCo1 Labs")
c.post("/companies?show=all", data={"_csrf": "t", f"cat:{key}": "startup"})
assert companies.category_of(con, "NewCo1 Labs") == "startup"
for v in ("pending", "approved", "saved", "applied", "failed"):
    assert nm["title"] not in c.get(f"/?view={v}").data.decode(), v
assert "Verification queue" not in html and "Not matching" not in html and "All jobs" not in html
ok("19. dashboard shows Section A/B with company counts; only ✓✓ jobs listed; tabs/filters render; manual classification saved")

# expired job: Naukri redirects to '...-jobs?expJD=true'; Next must move on, never reopen it
reset()
e1, e2 = mk("ForExp1", "foreign_mnc", 1), mk("ForExp2", "foreign_mnc", 1)
other = mk("Mystery Labs", None, 1)           # unknown company type -> fallback section C, checked LAST
allocate.allocate(con); con.commit()
with web.app.test_request_context():
    from flask import g
    g.con = db.connect()
    first, n0 = web.next_to_check()
    g.con.commit()
assert first["id"] == e1 and n0 == 3, (first["id"], n0)
ok("queue: Foreign MNC first, then Indian MNC, unknown-company jobs last (for the fallback section)")
r = api.post("/api/expired", headers=H, json={"job_url": "", "page_url": "https://www.naukri.com/ai-jobs?expJD=true"}).get_json()
assert con.execute("SELECT status FROM jobs WHERE id=?", (e1,)).fetchone()[0] == "Expired", r
assert r["next_url"] == con.execute("SELECT url FROM jobs WHERE id=?", (e2,)).fetchone()[0] and r["remaining"] == 2, r
ok("expired job (redirect, no URL) marked Expired; Next job moves to the next one")
r = api.post("/api/expired", headers=H, json={"job_url": con.execute("SELECT url FROM jobs WHERE id=?", (e2,)).fetchone()[0]}).get_json()
assert con.execute("SELECT status FROM jobs WHERE id=?", (e2,)).fetchone()[0] == "Expired" and r["next_url"] == con.execute("SELECT url FROM jobs WHERE id=?", (other,)).fetchone()[0], r
ok("expired job identified from the Next link the extension remembered")

# Naukri 'Applied jobs' page
reset()
p1, p2, p3 = mk("Protiviti", "foreign_mnc", 1, title="ML Data Scientist"), mk("EY", "foreign_mnc", 1, title="Data Scientist"), mk("SHL", "foreign_mnc", 1)
allocate.allocate(con); con.commit()
u1 = con.execute("SELECT url FROM jobs WHERE id=?", (p1,)).fetchone()[0]
r = api.post("/api/applied_list", headers=H, json={"page_url": "https://www.naukri.com/myapply/historypage", "links": [u1],
              "text": "Applied jobs\nData Scientist\nEY\nNoida\nApplied 2 days ago\nSomething Else\nOther Co"}).get_json()
st = {j: con.execute("SELECT status FROM jobs WHERE id=?", (j,)).fetchone()[0] for j in (p1, p2, p3)}
assert r["recorded"] == 2 and st[p1] == "Applied" and st[p2] == "Applied" and st[p3] != "Applied", (r, st)
ok("Naukri 'Applied jobs' page: listed jobs recorded Applied (by link and by title + company); others untouched")

# role list: off-role titles never checked or shown
for t_ in ("AI / ML Engineer", "Data Scientist II, Community Growth", "Generative AI Engineer", "AI Engineer",
           "Machine Learning Engineer", "Agentic AI Engineer", "Gen AI Developer", "Senior Analyst-Data Science"):
    assert allocate.role_ok(t_), t_
for t_ in ("Pricing Audit Specialist", "Associate Data Engineer", "Python Developer", "Data Analyst",
           "NLP Engineer", "Backend Developer (Java / Python)", "Senior Researcher - Physical AI", "Summer 2027 Intern- Technical Support", "Scientist Materials", "Test Lead",
           "AI Intern", "Mail Room Executive"):
    assert not allocate.role_ok(t_), t_
reset()
off = mk("ForOff", "foreign_mnc", 1, title="Pricing Audit Specialist")
allocate.allocate(con)
assert off not in group("foreign_mnc")
ok("only titles from your role list are checked/shown (Pricing Audit Specialist, Test Lead, interns excluded)")

print(f"UPGRADE TESTS OK ({len(PASSED)} checks)")
