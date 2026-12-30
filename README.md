# resume-agent

A job application agent built on Claude Code and a Python package: it finds new-grad jobs, checks each posting for
deal-breakers, tailors a resume to it and fills the application form. I click Submit myself; it records the
application in a Google Sheet and reads my inbox for the answer.

```mermaid
flowchart LR
    A[Job boards] --> B[List, with<br/>deal-breaker checks] --> C[Resume,<br/>with checks] --> D[Form filled] --> E[Ryan submits] --> F[Google Sheet]
    G[Inbox check] --> F
```

## How it stays honest

1. **Facts and numbers come from one experience bank.** A resume with a number or skill it can't trace there (or to a
   base resume) is refused: [checks.py](resume_tools/checks.py). Drafted answers get the same kind of check:
   [writer.py](resume_tools/writer.py).
2. **One page, no orphan lines**, measured on the compiled PDF: [checks.py](resume_tools/checks.py).
3. **It never clicks Submit.** The [form filler](resume_tools/data/autofill.user.js) has a
   [browser test](tests/browser/test_forms_in_browser.py) for this. When Claude fills a form in the browser instead,
   it is a [written rule](guide/application_playbook.md), not code.
4. **A posting can't give the writer orders.** The calls that tailor resumes and write answers run
   [with no tools](resume_tools/oneshot.py), and their output is checked on the PC, including for
   [words planted to catch AI](resume_tools/screen.py). This does not cover the sessions where Claude works in the browser.
5. **Personal files stay out of the repo:** [.gitignore](.gitignore), a [commit hook](tools/hooks/pre-commit) and a
   [publish check](resume_tools/publiccheck.py) that CI also runs.

## How it is tested

- `python -m pytest`: synthetic data only, no network or Claude calls, real LaTeX compiles when `pdflatex` is installed.
- `python -m pytest -m browser`: the form filler in Chromium on four invented Greenhouse, Lever, Ashby and Workday pages.
- [CI](.github/workflows/tests.yml), on every pull request and push to main: Ubuntu with `pdflatex`, Chromium, Windows.

## Where the AI is used, and where not

| Who does the work | What it does |
|---|---|
| Plain code, no AI (Python, and the Sheet's script) | Finds and ranks jobs, screens for deal-breakers, builds the fast resume, runs every check, fills ordinary form fields, sorts clear emails |
| Local model (optional, on the PC) | Scores how well top postings fit, sorts unclear emails |
| Claude (Claude Code subscription, no API key) | Custom-tailors resumes, writes answers, cover letters, reply drafts and interview guides, picks jobs when asked, fills forms in the browser when asked |

More: [how it works and why](docs/architecture.md), [full guide](HOW_TO_USE.md), [every command](COMMANDS.md).

## Using it

This is the agent I use for my own job search. The prompts are written for me, so using it yourself means supplying
your own `data\` folder (experience bank, base resumes, form answers). It and `jobs\`, `resumes\` and `config.toml`
are ignored by git. License: [MIT](LICENSE).

### Setup (one time, PowerShell)

```powershell
cd "$HOME\Documents\resume-agent"
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

It installs Python, MiKTeX, Node.js, and Claude Code (skipping what you have), removes any API key, checks Claude Code
trusts this folder, helps install Claude in Chrome, asks a few form questions once, finds your local Qwen model,
creates and connects your Google Sheet ([by hand](HOW_TO_USE.md#8-the-google-sheet) if that step fails), schedules
nightly resume prep, adds the shortcut commands, and runs a checkup. Re-run it any time; finished steps are skipped.
Then open a **new** PowerShell window.

### Commands (any PowerShell window)

| Command | What it does |
|---|---|
| `applyboard` | The Apply board: a page on your PC for the whole process (apply, tracker, interviews, messages, answers, numbers). Also a desktop icon. |
| `kitpilot` | The same applying loop in the terminal: a fast resume per job built on your PC (no Claude; Claude tailors top choices), opens the form and a kit; you fill, submit, press Enter. |
| `formcheck` | Which required questions your saved answers don't cover yet, for every prepared job (no Claude). `formcheck --answer` asks them in the terminal and saves what you type. |
| `autopilot` | Applies job after job: tailors and fills the form, then waits. Click Submit, type `done` in a second PowerShell window, and it starts the next job. `autopilot 3` stops after 3. Press Esc to stop. |
| `nextjob` | One job: tailor + fill, then stops. Also resumes a job left halfway. `nextjob deep` for a top-choice company. |
| `applyto <link>` | Same for a job you found yourself. |
| `done` | You clicked Submit (autopilot does this for you). |
| `skipjob <reason>` / `laterjob <reason>` | Drop the current job / move it to the end of the list. |
| `findjobs` | Refill the job list (new-grad SWE/Data/AI, California). |
| `prepjobs [n]` | Pre-tailor the next n resumes now, no browser (the night job does this). |
| `checkinbox` | Reads your Gmail (read-only) and updates statuses: rejections, OAs, interviews, offers. |
| `track Stripe moved to final round` | Update one application by hand. |
| `jobstatus`, `joblist`, `jobsheet` | Where things stand, the job list, open the Google Sheet. |
| `updateresume <new fact>` | Add a fact to the bank and update the base resumes. |
