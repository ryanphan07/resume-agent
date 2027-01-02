# Resume Agent: Commands

Shortcuts work in any PowerShell window (setup.ps1 adds them). `python -m resume_tools ...` commands run from the
resume-agent folder: `cd "$HOME\Documents\resume-agent"` first.

Claude column: **none** = runs on your PC (or in Google's cloud) and uses no Claude usage; **small** = one short
call; **yes** = more usage.

## Automatic (nothing to run)

| When | What happens | Claude |
|---|---|---|
| Nightly (PC on, logged in; 2 AM unless you moved the task) | Refills the job list if low; for every queued job: reads the posting, skips deal-breakers, builds the fast resume; writes form answers and cover letters when the form needs them; custom-tailors up to `night_custom` (10) jobs | none, small, and yes |
| Nightly, first | Sweeps company job boards and career sites for new roles (once a day) | none |
| Hourly (PC can be off; was daily before v9.0) | The Sheet's script reads job emails forwarded to the Sheet's Google account and updates statuses; it also copies job links from LinkedIn / Handshake / Berkeley alert emails into the Sheet's Job Alerts tab | none |
| Every hour (PC on) | Strong matches posted in the last day jump to the front of the job list, get their fast resume, and ping your phone; top-choice postings under `priority_days` (3) old jump the line too; company boards are swept every 3 hours and YC startup boards are found weekly; recruiter emails that need an answer get a reply draft in `jobs\replies` | none (small per reply draft) |
| Every hour (PC can be off) | The Sheet's script checks Gmail; an email about a screen, interview, OA, or offer goes to the Replies tab and pings your phone | none |
| Nightly, after tailoring | Interview brief for every application that just reached an interview stage (Technical / Final rounds include web research on the company); refreshes your writing style after 5 edited answers | small per brief |
| As you apply | When you edit a drafted answer in the form before submitting, the final text is saved so drafts learn your voice | none |
| Gmail (both inboxes) | A filter stars application emails from ATS senders (Greenhouse, Lever, Ashby, Workday...) and application subjects, marks them important, and leaves them unread | none |

## Daily

| Command | What it does | Claude |
|---|---|---|
| `checkinbox` | Runs the inbox check now and prints status changes; the local model sorts unclear emails; lists what's left for you. `checkinbox --days 30` looks further back | none |
| `autofillinstall` | One time: install the userscript that fills Greenhouse / Lever / Ashby / Workday (beta) forms (needs Tampermonkey in Edge) | none |
| `applyboard` | Opens the Apply board, a page on your PC for everything below: apply, tracker, interviews, messages, answers, numbers, tools. Its desktop icon does the same. `applyboard --no-open` starts it without a browser tab | as each button says |
| `kitpilot` | The same loop in the terminal: for each job, gets the resume ready and opens the form already filled (Greenhouse, Lever, Ashby; Workday after you sign in). You review and click Submit; it records it and opens the next job. Other sites open with `APPLY_KIT.md` for you to fill | none for fast jobs and ordinary fields; small for written answers; yes for custom |
| `kitpilot 5` | Same, stop after 5 applications | |
| `kitpilot fast` | Never use Claude this run (fast resumes only, no written answers) | none |
| `kitpilot custom` / `kitpilot deep` | Custom-tailor every job this run / with Opus at high effort | yes |
| `replies` | Reply drafts for recruiter emails (interview times from your `availability`, OA "finish by" dates, answers from the bank, offer thank-yous). `replies --open` opens them, `replies --done <n>` after you send one, `replies --check` looks now. Answer within 24 hours | small per draft |
| `interviews` | Upcoming interviews and online assessments (added automatically from employer emails) with deadlines, times, and prep-guide status. `interviews --open <n>` opens a guide; `--all` shows past ones | none |
| `interview set <n> --when "Dec 3 2pm"` | Set an interview time (or `--deadline` for an OA) the email didn't state; `interview add <Company> --stage "Technical Interview"` adds one by hand; `interview cancel <n>` | none |
| `debrief <Company>` | Right after a round: a short form (who, what they asked, what was hard). Feeds your question log and the next round's guide, then drafts thank-you notes | small (thank-you) |
| `mock [Company] --type oa\|coding\|project\|behavioral\|system\|recruiter` | `oa`: timed assessment simulation (problem_N.md / solution_N.py, no hints, hidden tests at the end). `project`: deep-dive on your own projects, checked against your experience bank. The rest: live interviewer for that round type. Scored at the end ("done", then /exit) | moderate (Opus, interactive) |
| `practice` | Today's two coding problems; `practice done 1 --mins 25 [--hint\|--failed]`; `practice stats` | none |
| `questions [Company]` | Every question you've been asked, from your debriefs | none |
| `jobweek` | This week at a glance: applications, what moved, follow-ups due | none |
| `interviewprep <Company> [--stage "Online Assessment"]` | A researched prep guide now (normally automatic when the email arrives): the company's process, what people report being asked, the OA format, your answers, a day-by-day plan, a day-of checklist, with sources | moderate (Sonnet for web research, then Opus) |

### Keys at the kitpilot prompt

| Key | Does |
|---|---|
| *(nothing)* | With autofill, submitting on the page is enough: kitpilot sees the confirmation, records it, and opens the next job. It only counts a confirmation from this job's page; if it says it can't match one, press Enter |
| **Enter** | You submitted (for sites autofill doesn't handle): records it, moves to the next job |
| **w** | Writes an answer to the question on your clipboard (copy it from the form first); the answer goes back on your clipboard |
| **v** | Writes a cover letter (PDF to upload + text for paste boxes) |
| **c** | Custom-tailors this job's resume first |
| **a** | Lets Claude fill this form in the browser (uses much more usage) |
| **s** | Skip this job |
| **l** | Later: move it to the end of the list |
| **q** | Stop |

## The job list

| Command | What it does | Claude |
|---|---|---|
| `joblist` | Jobs in line, best first, with scores in brackets | none |
| `jobstatus` | Where everything stands: current job, list size, recent activity | none |
| `python -m resume_tools selfcheck` | What is wrong in your settings, resumes, job list, interview times or userscript, one line each with the fix; nothing when all is well. Takes queued jobs that today's rules drop off the list. The night job runs it | none |
| `formcheck` | Which required questions your saved answers don't cover yet, for every prepared job, the most frequent first. Reads Greenhouse and Lever forms from their public pages. `formcheck --answer` asks you each one and saves your reply; `--all` also reads the next 30 jobs without a resume | none |
| `skipjob <reason>` | Drop the current job | none |
| `laterjob <reason>` | Move the current job to the end of the list | none |
| `python -m resume_tools queue add <link>` | Add a job you found (LinkedIn, Indeed, a company site). Company, title and place come from the posting; `--company` and `--role` win (v9.69) | none |
| `python -m resume_tools queue top <n>` | Move job n to the front | none |
| `python -m resume_tools queue custom <n>` | Mark job n for a custom resume | none |
| `python -m resume_tools queue remove <n>` | Remove job n | none |
| `jobsweep` | Read company job boards, big-company career sites, and VC boards now (`--add` also fills the list; `--only boards`) | none |
| `python -m resume_tools findjobs --auto 10` | Refill from the job lists with the top 10 by score | none |
| `python -m resume_tools findjobs --better 10` | Add up to 10 jobs that would rank among the first 25 (`queue_target`) of a long list; the night run does this | none |
| `findjobs` | Refill with Claude picking the best fits (refills are already automatic; rarely needed) | small |
| `applyto <link>` | Apply to one specific job right now, with Claude in the browser (also overrides an auto-skip) | yes |

## Tracking

| Command | What it does | Claude |
|---|---|---|
| `jobsheet` | Opens the Google Sheet | none |
| `track Stripe final round 2026-12-03` | Updates one application from plain words: company first, then what happened (offer, rejected, OA, screen, technical, final, round 2, a date). If several applications match, it lists their ids and changes nothing | none |
| `python -m resume_tools inbox --list` | Unclear emails waiting for you (no new Gmail check) | none |
| `python -m resume_tools inbox --resolve <n> "<Status>" ["<Company>"]` | Set a status from unclear email n | none |
| `python -m resume_tools inbox --dismiss <n>` | Mark unclear email n as nothing to do | none |
| `done` | Records the current job as applied (kitpilot does this when you press Enter). `done --company X` for another company while a job is open records nothing and tells you what to run. If `applied.csv` is open in Excel, nothing is recorded: close it and run `done` again | none |
| `python -m resume_tools sheet sync` | Sends updates that couldn't reach the Sheet earlier | none |
| `python -m resume_tools sheet pull` | Picks up rows you added in the Sheet by hand | none |

Statuses: Applied, Online Assessment, Recruiter Screen, Technical Interview, Final Round, Offer, Accepted, Rejected,
Withdrawn, No Response.

## Writing and outreach

| Command | What it does | Claude |
|---|---|---|
| `referral <Company>` | LinkedIn connection note, referral ask for an engineer or alum, recruiter message, who to search for. Saved as `referral.md`; you send them | small |
| `contact import Connections.csv` | Imports your LinkedIn connections export (LinkedIn > Settings & Privacy > Data privacy > Get a copy of your data > Connections). `contact matches` lists who you know at companies in your job list and applications | none |
| `contact add "Name" "Company" --how alum --role "SWE"` | Track someone who can refer you (`contact` lists, `contact set <n> asked/replied/referred/declined/no-reply`) | none |
| `outreach <Company> "Name" --title "Engineering Manager, X" --notes "common ground"` | Cold email to a hiring manager or engineer (not a recruiter): subject, under-120-word email asking for a 15-minute chat in a proposed time window, a follow-up for 5-7 days later, a LinkedIn note, and the most likely email addresses. Adds them to `contact` as a manager. The night job's referral drafts include a manager email too | small |
| `writingstyle [file.txt ...]` | Learns your writing style from text you wrote (files go to `data\writing_samples`) plus your edits to drafted answers; every answer, cover letter, and outreach email then follows it. `writingstyle --show` prints it | small |
| `linkedinprofile` | LinkedIn headline, About, entries, and skills that match your resumes (one-time) | small |
| `mockinterview` | Same as `mock` (v9.2) | moderate (Opus, interactive) |
| `followups` | Applications quiet 7-21 days (top choices first) and what to do; everything in interviews | none |
| `thankyou <Company> "notes"` | Thank-you emails after an interview, from your notes | small |
| `negotiate <Company> "offer details"` | Negotiation plan against the posted pay range, call script, email | small (Opus) |
| `python -m resume_tools flow publish --job <id>` | Checks a resume you or a chat edited and replaces its PDF only when it passes (`flow cover <file> --job <id>` for a letter). Works for any prepared job that is not sent yet | none |
| `python -m resume_tools write --clipboard` | Answers the question(s) on your clipboard for the current job | small |
| `python -m resume_tools write --question "..."` | Answers a typed question (repeatable) | small |
| `python -m resume_tools write --cover` | Writes a cover letter for the current job | small |
| `python -m resume_tools answers add "<question>" "<answer>"` | Saves an answer so future kits fill it in | none |

## Review and planning

| Command | When | Claude |
|---|---|---|
| `skillgaps` | Skills your target postings ask for that you lack, and skills you have that resumes leave out | none |
| `jobstats` | Every couple of weeks: response rates by resume type, tier, source, cover letter | none |
| `jobstrategy` | Monthly, after about 30 applications: what's working and what to change. Saved in `jobs\` | small (Opus) |
| `jobusage` | After a batch: Claude usage per stage and per application. `jobusage --days 30` | none |
| `githubreview` | What a recruiter sees on your GitHub: public course projects, pins, missing descriptions / topics / READMEs. `--write` drafts README openings for pinned repos from the bank | none; small with --write |
| `jobpriority` | Runs the top-choice check now (normally part of the hourly check) | none |
| `jobfresh` | Runs the hourly check now (`--no-sweep`, `--no-replies`, `--max 6`) | none |
| `handshake` | Opens your Handshake job searches (full-time, newest first; SWE, data, ML). Scroll and click jobs: the userscript saves every card you see and the full description of every job you click, plus the Berkeley alumni Handshake lists at that employer. They join every refill. `handshake --add 10` adds the best 10 right away; `handshake --status` shows counts. Jobs you browse on Handshake any other time are saved too and handed over the next time kitpilot runs | none |
| `discover` | Finds job boards of hiring YC startups in California now (normally weekly) | none |
| `stories` | Builds `data\story_bank.md`: STAR interview stories from the bank, mapped to common questions (`stories --show`) | small (Opus) |
| `pushsetup` | One time: phone alerts through the free ntfy app | none |
| `python -m resume_tools migrate` | Applies fact fixes you confirmed to your data files (runs automatically at kitpilot start) | none |

## Resumes

| Command | What it does | Claude |
|---|---|---|
| `updateresume "<new fact>"` | Adds a new project, metric, or skill to the bank and updates the base resumes and archetypes | yes |
| `prepjobs` | Runs the night job now. `prepjobs 15` custom-tailors up to 15 | none, then yes |
| `python -m resume_tools fast` | Rebuilds the current job's fast resume | none |
| `python -m resume_tools screen [Company]` | Shows the deal-breaker scan for a job | none |
| `python -m resume_tools check <file.tex>` | Runs every resume check on a .tex file | none |
| `python -m resume_tools bank` | The trimmed bank view Claude reads. `--outline`: its headings with line numbers | none |

## Less common

| Command | What it does | Claude |
|---|---|---|
| `autopilot` | Like kitpilot, but Claude fills each form in the browser (for long forms) | yes, a lot |
| `nextjob` | autopilot for one job | yes |
| `jobagent` | Opens Claude Code with the browser, for anything custom | yes |
| `updatesheet` | Pushes the Sheet's script again. `agentupdate` does it by itself when `google\tracker.gs` changed, so this is for when that failed | none |
| `python -m resume_tools doctor` | Checks the setup (Python packages, LaTeX, Claude Code, Sheet) | none |
| `python -m resume_tools importdata [zip]` | Installs a `resume_update_*.zip` from a Claude chat (newest in Downloads by default). Checks the base and archetype resumes on a test copy first and installs only if none gets worse, backing up what it replaces. A refused or damaged zip leaves data\ unchanged | none |
| `python -m resume_tools publiccheck` | Checks that nothing git tracks has your email, phone, GPA, address, or a token (the repo is public); the commit hook runs it on every commit | none |
| `python -m resume_tools localllm status` | The local model (Qwen4, fallback Qwen3.5-9B): model, server, RAM, which one it would use | none |
| `python -m resume_tools localllm test` | Loads the local model and runs one posting and one email through it | none |
| `python -m resume_tools localllm detect` | Finds llama-server and your models again (after you add or delete one) | none |

## Settings (`config.toml`)

| Setting | Default | Controls |
|---|---|---|
| `custom_companies` | biggest tech companies | always get custom resumes |
| `custom_gap_min` | 3 | fast resume missing this many of your skills → custom |
| `custom_model` / `gap_model` / `review_model` | opus / sonnet / sonnet | models for custom tailoring |
| `night_custom` | 10 | custom resumes per night |
| `night_ahead` | 15 | the night job uses Claude only for this many jobs at the front of the list (0 = all) |
| `autofill` | true | forms fill themselves (Greenhouse, Lever, Ashby, Workday beta) |
| `watch_companies` | none | the hourly check alerts you to their new-grad openings, without adding them to the list |
| `show_resume` | true | the Apply board opens the resume PDF with each form |
| `unsupported_forms` | kit | other sites: `kit` = you fill, `claude` = Claude fills in the browser |
| `auto_skip_dealbreakers` | true | skip 2+ years / MS-PhD / clearance required |
| `check_open` | true | skip postings that have closed |
| `priority_days` | 3 | top-choice postings this new jump the line |
| `fresh_hours`, `fresh_min_score` | 24, 6.0 | a match posted this recently with at least this score jumps the line and pings your phone |
| `sweep_every_hours` | 3 | how often the hourly check sweeps company boards |
| `min_fit` | 5 | lowest local fit (out of 10) for auto-picked and fresh jobs |
| `availability`, `timezone_label` | Mon-Fri 13:00-17:00, PT | interview windows offered in reply drafts |
| `use_handshake` | true | Handshake jobs you looked at feed the job list |
| `oa_language` | Python | language for `mock --type oa` |
| `practice_push` | true | today's two practice problems to your phone each morning |
| `discover_startups` | true | weekly search for hiring YC startups' job boards |
| `auto_interviewprep` | true | prep guides written automatically for every OA and interview (hourly check and night job) |
| `use_alerts` | true | job-alert emails feed the job list |
| `style_rebuild_after` | 5 | edited answers before the writing style refreshes |
| `skip_while_interviewing` | true | no new application at a company where you're mid-interview |
| `use_sweeps`, `sweep_minutes` | true, 8 | include company-board finds in refills; sweep time limit |
| `auto_referral` | true | night job drafts referral messages for big-tech jobs it custom-tailors |
| `reuse_custom`, `reuse_min_overlap` | true, 0.8 | reuse a custom resume for a near-identical posting (no Claude) |
| `board_port` | 8767 | the Apply board's address on this PC |
| `chat_model`, `consult_model`, `board_model` | sonnet, sonnet, sonnet | the model of the board's chats: about one application, the whole search, the board's own code |
| `fact_model` | sonnet | the model that adds one new fact to the bank from the board |
| `gemini_account` | empty | the Google account the board opens Gemini with (a school account has Neon) |
| `daily_goal` | 15 | kitpilot shows today's applications against this (0 = off) |
| `job_sources`, `more_job_sources` | Simplify + vanshb03 lists | where jobs come from |
