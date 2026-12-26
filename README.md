# Naukri-Direct-apply — Career Manager

A self-hosted job-search assistant that runs on a Linux VPS. Every day it:

1. reads **Naukri job-alert emails** from your own Gmail (IMAP, app password);
2. removes **duplicates**, **already-applied** and **previously rejected** jobs;
3. scores each job against a **verified profile** built from your Primary Resume:
   Key Skills, Work Experience (both must be green to be *eligible*), Location (informational),
   Early Applicant (informational), and a transparent match %;
4. shortlists up to **50** eligible jobs: Past 3 Days first, then a Past 7 Days top-up;
5. emails a **daily report** (cycle at 09:30 IST).

In the dashboard you review each job, generate a **customised resume** for company-website jobs
(two identical PDFs: upload copy + your copy), get **proposed screening answers** from approved facts,
and **approve**. Then you submit on Naukri / the company site yourself and record the confirmation.

## What it deliberately does not do

- It never logs in to Naukri, scrapes Naukri, or submits applications. Naukri offers no job-seeker API,
  and its terms prohibit bots. You apply in your own browser.
- It never invents skills, years, employers or achievements. A tailored resume only **re-orders** facts
  already on the Primary Resume. A skill-years answer is never higher than the resume evidence;
  anything unsupported shows **NEEDS USER INPUT**.
- It never marks a job Applied without a confirmation you saw.

## Layout

```
app/            Flask dashboard, matcher, screening engine, resume PDF, email ingest, daily cycle
deploy/         systemd units (web on 127.0.0.1:9401, daily timer 09:30 IST) + install.sh
tests/smoke.py  end-to-end test in a throwaway home
```

Runtime data is **not** in this repo: `/opt/job-hunt/data` (SQLite DB, profile.json, resumes, backups)
and `/opt/job-hunt/secrets/config.env` (chmod 600).

## Deploy / update

```sh
# from a machine with ssh access ("hostinger" alias)
tar czf - app deploy tests | ssh hostinger 'tar xzf - -C /opt/job-hunt/code && sh /opt/job-hunt/code/deploy/install.sh'
```

## Secrets (`/opt/job-hunt/secrets/config.env`)

| Key | Purpose |
|---|---|
| `DASH_PASSWORD_HASH` | dashboard login (werkzeug hash) |
| `FLASK_SECRET` | session signing |
| `CAPTURE_KEY` | lets the "Send job" bookmarklet post a page you opened |
| `GMAIL_USER`, `GMAIL_APP_PASSWORD` | read Naukri alerts + send the daily report |

## Test

```sh
cd /opt/job-hunt/code && JOBHUNT_HOME=/tmp/jh-test PROFILE_SRC=/opt/job-hunt/data/profile.json python3 -m tests.smoke
```
