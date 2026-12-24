# resume-agent

**Full guide: [HOW_TO_USE.md](HOW_TO_USE.md)** (workflow, every command, updating files, the Sheet, troubleshooting).

Ryan's job application agent. Claude Code (your Pro plan, no API key) tailors a resume for each job, writes a cover
letter when the form takes one, and fills the application in Chrome up to the Submit button. You click Submit; the
agent records it in your Google Sheet and moves on. Everything it claims comes from `data\experience_bank.md`, and
every resume is compiled and checked (one page, ATS-readable, no orphan lines, every skill and number backed by the
bank) before it's used.

## About this repo

A personal project: the agent I use for my own new-grad job search. It runs on Claude Code and a small Python
package (`resume_tools`), with LaTeX for resumes, Claude in Chrome for forms, and a Google Sheet plus Apps Script
(`google/`) for tracking. It never clicks Submit and never invents a fact: every claim is checked against an
experience bank.

My personal files (experience bank, resumes, form answers, applications, config) are not in this repo. They live
in `data\`, `jobs\`, `resumes\`, and `config.toml`, which git ignores, and a commit hook blocks contact details,
GPA, and tokens. The prompts are written for me, so using it yourself means supplying your own `data\` folder.

License: [MIT](LICENSE).

## Setup (one time, PowerShell)

```powershell
cd "$HOME\Documents\resume-agent"
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

It installs Python, MiKTeX, Node.js, and Claude Code (skipping what you have), removes any API key, checks Claude Code
trusts this folder, helps install Claude in Chrome, asks a few form questions once, finds your local Qwen model,
creates and connects your Google Sheet, schedules nightly resume prep, adds the shortcut commands, and runs a checkup.
Re-run it any time; finished steps are skipped. Then open a **new** PowerShell window.

## Daily use (any PowerShell window)

Most jobs get a fast-tier resume built on your PC from 7 pre-checked archetypes (no Claude usage); top-choice
jobs get Claude tailoring on top. See HOW_TO_USE.md for details.


| Command | What it does |
|---|---|
| `kitpilot` | The main command: a fast resume per job built on your PC (no Claude; Claude tailors top choices), opens the form and a kit; you fill, submit, press Enter. |
| `kitpilot` | The main command: a fast resume per job built on your PC (no Claude; Claude tailors top choices), opens the form and a kit; you fill, submit, press Enter. |
| `formcheck` | Which required questions your saved answers don't cover yet, for every prepared job (no Claude). `formcheck --answer` asks them in the terminal and saves what you type. |
| `autopilot` | Applies job after job: tailors and fills the form, then waits. Click Submit, type `done` in a second PowerShell window, and it starts the next job. `autopilot 3` stops after 3. Press Esc to stop. |
| `nextjob` | One job: tailor + fill, then stops. Also resumes a job left halfway. `nextjob deep` for a top-choice company. |
| `applyto <link>` | Same for a job you found yourself. |
| `done` | You clicked Submit (autopilot does this for you). |
| `skipjob <reason>` / `laterjob <reason>` | Drop the current job / move it to the end of the list. |
| `findjobs` | Refill the job list (new-grad SWE/Data/AI, California). |
| `prepjobs [n]` | Pre-tailor the next n resumes now, no browser (nightly does this at 2 AM). |
| `checkinbox` | Reads your Gmail (read-only) and updates statuses: rejections, OAs, interviews, offers. |
| `track Stripe moved to final round` | Update one application by hand. |
| `jobstatus`, `joblist`, `jobsheet` | Where things stand, the job list, open the Google Sheet. |
| `updateresume <new fact>` | Add a fact to the bank and update the base resumes. |

What you still do yourself: click Submit, sign in or create accounts on job sites, solve CAPTCHAs, and answer a form
question the first time it appears (the answer is saved and reused).

**Autopilot rules:** it skips jobs that need a PhD/MS, 2+ years of experience, or a clearance, and jobs blocked by
`data\company_rules.md`; other flags (in-office, relocation) are listed in each handoff. Each application's tailored
resume, cover letter, posting, and notes (keyword table, changes, gaps, talking points, form answers) are in
`resumes\<Company>\`.

**Local model:** your Qwen model (llama-server) is used by `findjobs`, to read the top postings and score fit
and requirements before Claude picks, and by `checkinbox`, to sort emails the Sheet couldn't. All resume, cover letter, and form work stays on Claude. Optional; set up by
`setup.ps1` or `python -m resume_tools localllm detect`.

## If something stops halfway

Nothing is lost. Each job's progress is saved after every step, so `nextjob` (or `autopilot`) continues where it
stopped: closed terminal, crash, usage limit, or you walked away. `jobstatus` shows the step.

## Updating your resume

**New facts** (a new metric, project, job, or a TODO you can now answer): run
`updateresume "Snowflake Portal had about 40 users across 3 teams"`. Claude adds it to `data\experience_bank.md` and
updates whichever base resumes it belongs on, checking each one.

**Replacing a base resume yourself** (for example, a new version from Overleaf): yes, just overwrite the file in
`data\`, keeping the same name (`ryan_resume_SWE.tex`, `ryan_resume_data.tex`, `ryan_resume_AI.tex`). Then run
`updateresume "I replaced the SWE base"`, which checks it (one page, no orphan lines, every skill and number backed by
your bank) and offers to add any new facts to the bank. Two notes:
- Anything on a base counts as "true" for the checker, so also put new facts in the bank; that's what lets tailored
  resumes reuse and reword them.
- Layout or macro changes are fine: tailored resumes copy their preamble from whatever base is in `data\`.

Your form answers live in `data\application_answers.md`, and company limits (the Databricks 30-day rule, the
TikTok/ByteDance cap) in `data\company_rules.md`. Edit either any time.

## Your Google Sheet

Setup creates it for you. **By hand** (if the automatic step failed): open https://sheets.new > Extensions >
Apps Script > replace the code with `google\tracker.gs` > Save > Deploy > New deployment > type Web app, Execute as
Me, Who has access Anyone > Deploy > Authorize (Advanced > Go to ... > Allow) > copy the Web app URL, then run
`python -m resume_tools sheet connect <URL>`.

Tabs: **Applications** (one row per application; set Status and Interview Round from the dropdowns, and add the next
step, notes, and contacts; "Last Update" fills itself in), **Job Queue** (read-only mirror of your job list), and
**Dashboard** (totals, response rate, overdue follow-ups). Rows go red-text when a follow-up is overdue (7 days
after applying with no response). The agent only adds rows and fills its own columns; your edits are never
overwritten. Rows you add by hand are picked up, so the agent won't apply there twice.

## Using your Pro plan well

- Claude Code shares limits with claude.ai chat. A full application (tailoring, review, and form filling with
  screenshots) is one of the heavier things you can do, so expect a handful per 5-hour window.
- Nightly prep moves the tailoring into hours you're asleep, so daytime usage goes to form filling.
- `autopilot 3` (a fixed number) keeps each session short; start a fresh one after. `nextjob quick` skips the
  reviewer. `/model sonnet` uses less than Opus.

## Troubleshooting

- `python -m resume_tools doctor` names the fix for most problems.
- "Browser extension is not connected": in Claude, type `/chrome` and choose Reconnect; make sure the extension is
  signed in to the same Claude account.
- A posting won't load: `applyto` it anyway; Claude reads the page in Chrome instead.
- Claude asks permission for every step: you didn't accept the folder trust prompt. Run `claude` in the folder once.
- Autopilot didn't notice your Submit (some sites show no confirmation page): type `done` yourself (in kitpilot,
  press Enter).
- Nightly prep: see `jobs\prep.log`. Turn it off with `Unregister-ScheduledTask "resume-agent nightly prep"`.
- A true skill gets flagged: add its exact wording to the bank, or remove it from `forbidden_terms` in `config.toml`.

## What's where

```
data\        YOUR files: experience_bank.md, 3 base resumes, application_answers.md, company_rules.md,
             cover_letter_template.tex, transcript, archive\ (your old tracker)
resumes\     one folder per application (made by the agent)
jobs\        queue.csv (job list), applied.csv, history.jsonl, current.json (managed by the agent)
guide\       how Claude tailors and fills forms: job_procedure.md, resume_playbook.md (with sources),
             application_playbook.md
google\      tracker.gs + appsscript.json (the Google Sheet script; setup deploys it with clasp)
.claude\     the slash commands, the recruiter-reviewer, permissions, and the safety hook
config.toml  folders, job-search settings, forbidden terms
tests\       pytest suite on synthetic data (CI runs it on Ubuntu with pdflatex, on Windows, and in Chromium)
HOW_TO_USE.md  the full user guide
```

## Tests

`pip install -r requirements-dev.txt`, then `python -m pytest`. The suite uses only synthetic data in
`tests\fixtures` and a temp folder, never your `data\`, `jobs\`, or `resumes\`, and it makes no network or Claude
calls. It covers fact traceability (every number and skill backed by the bank), the one-page and line-layout checks
(real pdflatex compiles when LaTeX is installed), deal-breaker screening, the ATS posting parsers against recorded
API responses, the per-job state machine through the CLI, token-usage accounting, and the publish check. GitHub
Actions runs it on every pull request and on every push to main.

`tests\browser\` runs the userscript itself in Chromium on four invented application pages (Greenhouse, Lever,
Ashby, Workday), against the real local server: what gets filled, what must stay empty or keep your own answer, and
that nothing is ever submitted. It needs Playwright, which only development uses: `pip install -r
requirements-browser.txt`, then `python -m playwright install chromium`, then `python -m pytest -m browser`. Without
Playwright these tests are skipped. CI runs them in their own job.
