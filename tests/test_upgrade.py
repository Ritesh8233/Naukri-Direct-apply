"""Regression tests for the 80-a-day upgrade (three company groups, verification states, Next-job queue).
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


# ---------------- PART 2/3: the three groups ----------------
print("Groups:")
reset()
ids = [mk(f"Foreign{i}", "foreign_mnc", i % 4) for i in range(35)]
s = allocate.allocate(con)
assert s["foreign_mnc"]["placed"] == 30, s
ok("1. 30 Foreign MNC jobs found -> 30 placed (35 available)")
assert len(group("established")) == 5 and not set(group("foreign_mnc")) & set(group("established"))
ok("8. a job is in only one group (5 extra Foreign MNC jobs go to Established, not twice)")

reset()
for i in range(15):
    mk(f"Foreign{i}", "foreign_mnc", 1)
mk("OldForeign", "foreign_mnc", 5)   # older than 3 days -> not in group 1
s = allocate.allocate(con)
assert s["foreign_mnc"]["placed"] == 15 and s["total"]["placed"] == 16, s
ok("2. only 15 Foreign MNC jobs -> 15 shown, not padded to 30 (5-day-old one goes to Established)")

reset()
for i in range(32):
    mk(f"Indian{i}", "indian_mnc", 1 if i < 30 else 3)
s = allocate.allocate(con)
assert s["indian_mnc"]["placed"] == 30 and s["indian_mnc"]["freshness_days"] == 1, s
assert all(jobs.age_days(con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone()) <= 1 for j in group("indian_mnc"))
ok("3. 30 Indian MNC jobs within 1 day -> 30, no older ones used")

reset()
for i in range(5):
    mk(f"IndA{i}", "indian_mnc", 1)
for i in range(20):
    mk(f"IndB{i}", "indian_mnc", 2 + i % 2)
for i in range(5):
    mk(f"IndC{i}", "indian_mnc", 6)
s = allocate.allocate(con)
assert s["indian_mnc"]["placed"] == 25 and s["indian_mnc"]["freshness_days"] == 3, s
ok("4. Indian MNC widened to 3 days (5 + 20 = 25); 7-day jobs NOT used because 25 >= 10")

reset()
for i in range(3):
    mk(f"IndA{i}", "indian_mnc", 0)
for i in range(3):
    mk(f"IndB{i}", "indian_mnc", 3)
for i in range(10):
    mk(f"IndC{i}", "indian_mnc", 6)
s = allocate.allocate(con)
assert s["indian_mnc"]["placed"] == 16 and s["indian_mnc"]["freshness_days"] == 7, s
first = [jobs.age_days(con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone()) for j in group("indian_mnc")]
assert first == sorted(first), first
ok("5. fewer than 10 within 3 days -> widened to 7 days, newest first")

reset()
for i in range(25):
    mk(f"Est{i}", "est_indian" if i % 2 else "est_foreign", i % 7)
s = allocate.allocate(con)
assert s["established"]["placed"] == 20, s
ages = [jobs.age_days(con.execute("SELECT * FROM jobs WHERE id=?", (j,)).fetchone()) for j in group("established")]
assert ages == sorted(ages) and max(ages) <= 7
ok("6. Established companies -> 20, 3-day jobs before 7-day jobs")

reset()
st = mk("TinyStartup", "startup", 1)
est = mk("BigCorp", "established", 1)
allocate.allocate(con)
assert st not in group("established") and est in group("established")
ok("7. startups excluded; Naukri 'Corporate' accepted as established")

reset()
lo = mk("Foreign1", "foreign_mnc", 1, exp="0-2 Yrs")
hi = mk("Foreign2", "foreign_mnc", 1, exp="3-8 Yrs")
mid = mk("Foreign3", "foreign_mnc", 1, exp="2-7 Yrs")
senior = mk("Foreign4", "foreign_mnc", 1, exp="8-12 Yrs")
allocate.allocate(con)
g1 = group("foreign_mnc")
assert lo not in g1 and senior not in g1
ok("9. experience below 3 years excluded (0-2 Yrs; also 8-12 Yrs which is above your 3.4 yrs)")
assert hi in g1 and mid in g1
ok("10. 3+ years accepted (3-8 Yrs, 2-7 Yrs)")

reset()
unk = mk("Mystery Pvt Ltd", None, 1)
allocate.allocate(con)
assert companies.category_of(con, "Mystery Pvt Ltd") == "unknown" and unk not in sum((group(g) for g in allocate.TARGETS), [])
ok("11. unknown company is not placed and not guessed as MNC")

reset()
a = mk("Foreign1", "foreign_mnc", 1)
r_ = mk("Foreign2", "foreign_mnc", 1)
dup = mk("Foreign1", "foreign_mnc", 1, title=con.execute("SELECT title FROM jobs WHERE id=?", (a,)).fetchone()[0])
jobs.mark_applied_external(con, dict(con.execute("SELECT * FROM jobs WHERE id=?", (a,)).fetchone()), "test")
db.set_status(con, r_, "Rejected", "test")
allocate.allocate(con)
placed = sum((group(g) for g in allocate.TARGETS), [])
assert a not in placed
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
ok("14/15 (server). ✓/✗ from the extension honoured; confirmed mismatch leaves the 80 list")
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

# 19. dashboard counts = database
c = web.app.test_client()
with c.session_transaction() as s_:
    s_["ok"], s_["csrf"] = True, "t"
html = c.get("/").data.decode()
gc = allocate.group_counts(con)
db_total = con.execute("SELECT COUNT(*) FROM jobs WHERE target_group IS NOT NULL").fetchone()[0]
assert gc["total"]["discovered"] == db_total and "TOTAL DAILY JOB TARGET: 80" in html
assert f"{gc['foreign_mnc']['discovered']} <small" in html
for v in ("all80", "g_foreign", "g_indian", "g_est", "needs_jd", "shortlisted", "applied", "rejected"):
    assert c.get(f"/?view={v}&cat=foreign_mnc&fresh=3&match=unverified&exp=3plus").status_code == 200
assert c.get("/companies?show=all").status_code == 200
key = companies.normalize("NewCo1 Labs")
c.post("/companies?show=all", data={"_csrf": "t", f"cat:{key}": "startup"})
assert companies.category_of(con, "NewCo1 Labs") == "startup"
ok("19. dashboard counts match the database; all tabs/filters render; manual classification saved")

print(f"UPGRADE TESTS OK ({len(PASSED)} checks)")
