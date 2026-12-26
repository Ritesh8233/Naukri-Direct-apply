# Development status: AI Career Agent upgrade

Branch: `upgrade/career-agent`, merged into `main` with `--no-ff` once it passes the tests.

Rules that hold in every stage:
- Strict ✓✓ rule (Naukri ✓ Keyskills AND ✓ Work Experience).
- 30 Foreign MNC + 20 Indian MNC companies.
- No fabricated facts. The Primary Resume is never changed.
- Nothing is submitted without approval. Nothing is marked Applied without the confirmation that was seen.
- No CAPTCHA, OTP or authentication bypass.
- Additive migrations only, with a backup before every deploy.

| Stage | Status | Where |
|---|---|---|
| 1 Audit and architecture | done | `docs/ARCHITECTURE.md` |
| 2 AI provider layer | done | `app/ai.py`: Claude `claude-opus-5-5`, effort set per task, json_schema output, `ai_cache`, daily cap, redaction, server-side refusal fallback. Off until a key is added. |
| 3 Schema | done | `app/db.py` AGENT_SCHEMA: `ai_cache`, `agent_runs`, `agent_tasks`, `job_analysis`, `skill_evidence`, `resume_versions`, `application_events`, `email_links`, `interview_prep` |
| 4 JD intelligence | done | `app/jd_intel.py`: weights 30/20/20/10/10/5/5, rule-based with optional AI extraction from the JD text only. The score is advice only and never overrides ✓✓. |
| 5 Workflow and approval gate | done | `app/workflow.py`, enforced in `db.set_status`. Adds the Interview, Offer and Closed states and a timeline per job. |
| 6 Resume QA and versions | done | `app/resume_qa.py`: a PDF is built only when the QA passes, and each build is saved as a version. |
| 7 Screening states | done | The labels AUTO / NEEDS CONFIRMATION / NEEDS USER INPUT. Answers still come only from approved facts. |
| 8 Orchestrator | done | `app/agent.py`, run from the daily cycle and by "Run agent now". It never approves, applies or changes a job's state. |
| 9 E-mail linking and interview prep | done | `app/email_responses.py` (opt-in, reads subjects only, each match needs your confirmation) and `app/interview_prep.py` (quotes only real resume lines) |
| 10 Control center | done | `/agent`: AI status and switches, daily cap, pause, tasks that need you, runs, pipeline, skill evidence |
| 11 Tests, security, deploy | done | `tests/test_agent.py` passes 10 checks. The old suites still pass: test_upgrade 27, smoke, ticks. CSRF and login cover every new route. |

## To switch AI on (one-time, on the server)
1. `pip install --break-system-packages --target /opt/job-hunt/pylib anthropic` (done on 27 Dec 2026, anthropic 2.25.0; kept separate from the Debian system packages)
2. Add `ANTHROPIC_API_KEY=...` to `/opt/job-hunt/secrets/config.env` (chmod 600).
3. Restart `job-hunt-web`. The Control center then shows "On".

## Known open items
- Section B (Indian MNC) stays at 0/20 until you run one Naukri search with only the "Indian MNC" company-type filter ticked, so its filter code is learnt.
