"""Daily cycle (systemd timer, 09:30 IST): ingest -> dedupe -> match -> shortlist (3d, then 7d up to 50)
-> report (stored + emailed by ~10:00 IST) -> backup.   Usage: python3 -m app.cycle [--no-email]"""
import json
import smtplib
import sqlite3
import sys
import traceback
from email.mime.text import MIMEText

from . import agent, allocate, companies, config, db, ingest_email, jobs, profile as prof

TARGET = 80  # eligible jobs kept on "Eligible jobs" (same daily total as the three groups)


def run(send_email=True):
    con = db.connect()
    started = db.now()
    stats, errors = {}, []
    sec = config.secrets()
    user, pw = sec.get("GMAIL_USER"), sec.get("GMAIL_APP_PASSWORD")

    # 1. Discovery
    if user and pw:
        for attempt in (1, 2, 3):
            try:
                stats["emails_processed"] = ingest_email.fetch(con, user, pw, days=8, stats=stats)
                break
            except Exception as e:  # noqa: BLE001 - recorded, retried, reported
                if attempt == 3:
                    errors.append(f"Gmail fetch failed after 3 tries: {type(e).__name__}: {e}")
                else:
                    import time
                    time.sleep(20 * attempt)
    else:
        errors.append("Gmail not connected yet (GMAIL_USER / GMAIL_APP_PASSWORD missing): no alert emails read.")
    con.commit()

    # 2. Re-score every open job (profile or date may have changed)
    p = prof.load()
    rows = con.execute("SELECT id FROM jobs WHERE status NOT IN (?,?,?)", db.TERMINAL).fetchall()
    for r in rows:
        jobs.rescore(con, r["id"], p)
    con.commit()

    # 2b. Companies + the strict sections (30 Foreign MNC + 20 Indian MNC companies, Naukri ✓✓ only)
    companies.seed(con)
    companies.sync_jobs(con)
    stats["allocation"] = allocate.allocate(con)
    con.commit()
    # 2c. Agent: skill evidence, weighted JD analysis, interview prep, opt-in e-mail linking (never applies)
    stats["agent"] = agent.safe_run(con, "daily")

    # 3. Shortlist: Past 3 Days first; Past 7 Days only to top up to 50. Never relax the criteria.
    open_q = "SELECT id FROM jobs WHERE eligible=1 AND bucket=? AND status IN ('Discovered','Shortlisted') " \
             "ORDER BY match_pct DESC, id"
    three = [r["id"] for r in con.execute(open_q, ("3d",))]
    seven = [r["id"] for r in con.execute(open_q, ("7d",))] if len(three) < TARGET else []
    pick = (three + seven)[:TARGET]
    con.execute("UPDATE jobs SET status='Discovered' WHERE status='Shortlisted' AND id NOT IN (%s)"
                % (",".join("?" * len(pick)) or "NULL"), pick)
    for jid in pick:
        con.execute("UPDATE jobs SET status='Shortlisted' WHERE id=? AND status='Discovered'", (jid,))
    con.commit()

    # 4. Report
    rep = build_report(con, stats, errors, len([i for i in pick if i in three]), len([i for i in pick if i in seven]))
    con.execute("INSERT INTO runs(started,finished,stats_json,report_text,errors) VALUES(?,?,?,?,?)",
                (started, db.now(), json.dumps(stats), rep, "\n".join(errors)))
    db.log(con, "cycle:done", None, stats)
    con.commit()

    if send_email and user and pw:
        try:
            msg = MIMEText(rep, "plain", "utf-8")
            msg["Subject"] = f"Job Hunt daily report – {db.ist_now():%d %b %Y}"
            msg["From"] = user
            msg["To"] = sec.get("REPORT_TO", user)
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
                s.login(user, pw)
                s.send_message(msg)
        except Exception as e:  # noqa: BLE001
            errors.append(f"Report email failed: {e}")
            con.execute("UPDATE runs SET errors=? WHERE id=(SELECT MAX(id) FROM runs)", ("\n".join(errors),))
            con.commit()

    backup(con)
    con.close()
    print(rep)
    return rep


def build_report(con, stats, errors, n3, n7):
    def c(sql, *a):
        return con.execute(sql, a).fetchone()[0]
    today = db.ist_now().date().isoformat()
    lines = [f"JOB HUNT – DAILY REPORT  {db.ist_now():%d %b %Y, %I:%M %p} IST", "=" * 52,
             f"1. New jobs discovered this run:        {stats.get('new', 0)}",
             f"   Jobs seen in alert emails:            {stats.get('email_jobs_seen', 0)}",
             f"2. Past 3 Days eligible (shortlisted):  {n3}",
             f"3. Past 7 Days additional (top-up):     {n7}",
             f"4. Eligible jobs (open, all dates):      {c('SELECT COUNT(*) FROM jobs WHERE eligible=1 AND status NOT IN (?,?,?)', *db.TERMINAL)}",
             f"5. Not eligible / not confirmed (open):  {c('SELECT COUNT(*) FROM jobs WHERE eligible=0 AND status=?', 'Discovered')}",
             f"6. Duplicate postings skipped:          {stats.get('duplicates_skipped', 0)}",
             f"7. Already-applied jobs skipped:        {stats.get('already_applied_skipped', 0)}",
             f"   Previously rejected jobs skipped:    {stats.get('rejected_skipped', 0)}",
             f"   Applied jobs recorded from Naukri emails (by you or Naukri Neo): {stats.get('applied_recorded', 0)}",
             f"8. Saved jobs:                          {c('SELECT COUNT(*) FROM jobs WHERE saved=1 AND status NOT IN (?,?,?)', *db.TERMINAL)}",
             f"9. Pending approval:                    {c('SELECT COUNT(*) FROM jobs WHERE status=?', 'Pending Approval')}",
             f"   Approved, not yet submitted:         {c('SELECT COUNT(*) FROM jobs WHERE status IN (?,?)', 'Approved', 'Submitting')}",
             f"10. Applications confirmed submitted:   {c('SELECT COUNT(*) FROM applications WHERE status=? AND substr(submitted_at,1,10)>=?', 'Applied', today)} today, "
             f"{c('SELECT COUNT(*) FROM applications WHERE status=? AND substr(submitted_at,1,7)=?', 'Applied', today[:7])} this month",
             f"11. Failed applications (open):         {c('SELECT COUNT(*) FROM jobs WHERE status=?', 'Failed')}",
             "12. Technical issues:"]
    lines += [f"   - {e}" for e in errors] or ["   - none"]
    top = con.execute("SELECT company,title,location,match_pct,bucket FROM jobs WHERE status='Shortlisted' "
                      "ORDER BY match_pct DESC LIMIT 10").fetchall()
    gc = allocate.group_counts(con)
    lines += ["", "Dashboard (only jobs with Naukri ✓ Keyskills AND ✓ Work Experience):"]
    for k in ("foreign_mnc", "indian_mnc"):
        x = gc[k]
        lines.append(f"   {x['label']:<12} {x['companies']:>3} of {x['target']} companies · {x['jobs']:>3} ✓✓ jobs "
                     f"(posted within {x['window_days']} days) · {x['to_verify']} waiting for the Naukri check"
                     + (f" · SHORT by {x['shortfall']}" if x["shortfall"] else ""))
    unk = c("SELECT COUNT(DISTINCT j.company_norm) FROM jobs j JOIN companies k ON k.name_norm=j.company_norm "
            "WHERE k.category='unknown' AND j.status IN ('Discovered','Shortlisted','Saved')")
    if unk:
        lines.append(f"   {unk} compan(ies) still need a type (Dashboard → Companies) before their jobs can be placed.")
    if top:
        lines += ["", "Top eligible (verified on Naukri):"]
        lines += [f"   {r['match_pct']:>3}%  {r['title']} – {r['company']} ({r['location'] or '?'}) [{r['bucket']}]" for r in top]
    lines += ["", "Nothing is submitted without your approval. Open the dashboard to review."]
    return "\n".join(lines)


def backup(con, keep=14):
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.BACKUP_DIR / f"jobhunt-{db.ist_now():%Y%m%d-%H%M}.db"
    b = sqlite3.connect(dest)
    con.backup(b)
    b.close()
    olds = sorted(config.BACKUP_DIR.glob("jobhunt-*.db"))[:-keep]
    for o in olds:
        o.unlink()


if __name__ == "__main__":
    try:
        run(send_email="--no-email" not in sys.argv)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
