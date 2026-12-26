# Naukri AI Career Manager: architecture and audit (Stage 1)

Branch: `upgrade/career-agent`, cut from `main` at 4d5256c.
This upgrade builds on the working app. It does not rewrite it.

## 1. What exists today

| Area | Module | What it does |
|---|---|---|
| Storage | `app/db.py` | SQLite (WAL) tables: jobs, screening, gen_resumes, applications, primary_resume, processed_emails, events, runs, settings and companies. New columns are added with additive `ALTER TABLE ADD COLUMN` only. |
| Config / secrets | `app/config.py` | `secrets/config.env` (chmod 600) is read as KEY=VALUE. A missing key turns its feature off. |
| Profile | `app/profile.py`, `data/profile.json` | Holds the approved facts: experience, projects, verified and partial skills, CTC, notice period and so on. It also gives evidence for each skill, so skill durations are never invented. |
| Discovery | `app/ingest_email.py`, the extension's search-page reader, `app/jobs.py` | Jobs come in from Naukri alert emails (Gmail app password) and from Naukri search pages the user opens in their own Chrome. Nothing scrapes Naukri without the user, and nothing logs in to it. |
| Verification | `extension/content.js` and `/api/capture` | On a job page that the user opens, the extension reads Naukri's own Job match score (✓/✗ for Keyskills and Work Experience). The page is covered unless both are ✓. The extension also detects expired jobs and imports the Applied jobs page. |
| Selection | `app/allocate.py` | The strict rule: show a job only when it is verified with ✓ Keyskills AND ✓ Work Experience, the role is on the list, and the experience band fits 3.4 years. Section A takes 30 Foreign MNC companies and Section B 20 Indian MNC companies. Freshness widens 3, 7, then 15 days. The app never pads and reports any shortfall. |
| Matching | `app/matcher.py` | A keyword estimate: skills 50, experience 20, responsibilities 20, qualifications 10. |
| Screening | `app/screening.py` | Gives deterministic answers from approved facts, each marked auto, needs_confirm or needs_input. |
| Resume | `app/resume_pdf.py` | Reorders the primary resume content only (wording unchanged) and builds the PDFs with wkhtmltopdf. Names: `Ritesh_Surevanshi_DD_MM_YYYY.pdf` and `Company_Ritesh_Surevanshi_DD_MM_YYYY.pdf`. |
| Daily cycle | `app/cycle.py` via `job-hunt-daily.timer` | Ingests Gmail, rescores, allocates, shortlists, emails the report and backs up the DB. |
| Web | `app/web.py` (33 routes) and templates | Login (password hash), CSRF, the dashboard with sections A and B, approve, resume, settings, companies, history and audit pages. |
| Deploy | `deploy/` | install.sh and systemd units. Gunicorn runs with 1 worker and 4 threads on 127.0.0.1:9401 (MemoryMax 300M, CPUQuota 30%). |

## 2. Missing compared with the Master Project prompt

1. **AI provider layer.** There is none. Add it with caching, an on/off switch, and no personal or contact data sent.
2. **Orchestrator.** There is no task queue or run history per agent step. Add `agent_tasks` and `agent_runs`.
3. **Stored JD intelligence.** The analysis is computed on the fly and only its result is stored as `match_json`. Add a `job_analysis` table with the weighted score from the prompt: mandatory skills 30, experience 20, tech 20, responsibilities 10, projects 10, education 5, domain 5.
4. **Skill evidence table.** Evidence exists only inside profile.json. Add a `skill_evidence` table and show it in the UI.
5. **Resume QA and version history.** Add a fact check of every customised resume against the primary resume, plus a `resume_versions` table.
6. **Application workflow states.** Today they are free-form. Add a fixed state machine, an `application_events` table, and an approval gate.
7. **Email response linking.** Recruiter invites are parsed but not tied back to a job's state. Interview prep does not exist.
8. **Automation control center.** Add one page with the switches, the task queue, recent runs, the AI status and a pause control.

## 3. Bugs and risks found

- `cycle.py` still carries `TARGET = 80` from the old layout. The report should follow the 30 + 20 allocation. *(fix in a later stage)*
- `matcher.analyse` weights differ from the prompt's weights. Keep the old score (it feeds `match_pct`) and add the new weighted score next to it, so nothing that uses the old score breaks.
- The anthropic SDK is not installed on the server. The AI layer must import it lazily and switch itself off when it is missing.
- Section B (Indian MNC) is 0/20 because Naukri's Indian MNC filter code is unknown. The user has to run one search with only that filter ticked. This is not a code bug.

## 4. Upgrade plan (stages)

| Stage | Deliverable |
|---|---|
| 1 | This report and `DEVELOPMENT_STATUS.md` |
| 2 | `app/ai.py`: Claude provider, `ai_cache` table, on/off switch, redaction |
| 3 | Additive schema: `agent_tasks`, `agent_runs`, `job_analysis`, `skill_evidence`, `resume_versions`, `application_events`, `interview_prep` |
| 4 | `app/jd_intel.py`: weighted analysis that is rule-based first, with an optional AI extraction to enrich it |
| 5 | `app/workflow.py`: state machine and approval gate (Applied only with confirmation) |
| 6 | Resume QA and version history |
| 7 | Screening answers with 3 states. AI may only rephrase an approved fact, never invent one. |
| 8 | `app/agent.py` orchestrator, run from the daily cycle and from the control center |
| 9 | Email-to-job linking and interview prep |
| 10 | Control center page and dashboard links |
| 11 | Tests, security review, backup, then deploy |

## 5. Database changes

All changes are additive: `CREATE TABLE IF NOT EXISTS` plus `ADD COLUMN`. No drops or renames, and no reset of the production DB. The DB is backed up before every deploy.

## 6. AI requirements

- Provider: the Anthropic Messages API through the official `anthropic` Python SDK.
- Model: `claude-opus-5-5`. Effort is set per task (low for rephrasing, medium for JD extraction, high for interview prep). It can be changed in settings.
- The key is `ANTHROPIC_API_KEY` in `secrets/config.env`. It is never in git. When it is absent, every AI path falls back to the rule-based result.
- Sent to the API: JD text and the approved resume facts (skills, role titles, bullets).
- Never sent: name, email, phone, CTC, passwords, cookies or tokens. A redaction pass strips emails and phone numbers from any text before sending.
- Responses are cached in `ai_cache` by a hash of the task, model and prompt, so the same JD is never paid for twice.
- Structured JSON comes back through `output_config.format` (json_schema).

## 7. Deployment

The flow stays the same: tar → `/opt/job-hunt/code` → `chown root:root` → restart `job-hunt-web`. Before that, back up the DB with sqlite3 `.backup` and keep a tgz of the code. Run the tests on the server (`tests.test_upgrade`, `tests.smoke`, `tests/ticks_test.js`). To turn AI on, the user runs `pip install anthropic` once on the server and adds the key.
