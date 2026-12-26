# Development status: AI Career Agent upgrade

Branch: `upgrade/career-agent`. Production stays on `main` until a stage is tested and deployed.

Rules that hold in every stage:
- Strict ✓✓ rule (Naukri ✓ Keyskills AND ✓ Work Experience).
- 30 Foreign MNC plus 20 Indian MNC companies.
- No fabricated facts, and the primary resume is never changed.
- No application is submitted without approval, and nothing is marked Applied without confirmation.
- No CAPTCHA, OTP or authentication bypass.
- Additive migrations only, with a backup before every deploy.

| Stage | Status | Notes |
|---|---|---|
| 1 Audit and architecture | done | docs/ARCHITECTURE.md |
| 2 AI provider layer | pending | |
| 3 Schema (tasks/runs/analysis/evidence/versions/events/prep) | pending | |
| 4 JD intelligence and weighted score | pending | |
| 5 Workflow states and approval gate | pending | |
| 6 Resume QA and versions | pending | |
| 7 Screening (AUTO / NEEDS CONFIRMATION / NEEDS USER INPUT) | pending | |
| 8 Orchestrator | pending | |
| 9 Email linking and interview prep | pending | |
| 10 Control center | pending | |
| 11 Tests, security, deploy | pending | |
