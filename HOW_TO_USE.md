# How to use resume-agent

Ryan's job application agent. Claude Code (your Pro plan, no API key) finds jobs, tailors a resume for each one,
writes a cover letter when the form takes one, and fills the application in Edge up to the Submit button. You click
Submit; the agent records it in your Google Sheet and moves on.

Folder: `%USERPROFILE%\Documents\resume-agent`. All commands below work from any PowerShell window.

---

## The Apply board (v9.75): everything in one page

Open it with the **Apply board** icon on your desktop, or type `applyboard`. It runs in a small window of its own
(keep that open) at http://127.0.0.1:8767, only on this PC.

- **Today**: press **Start applying**. Each form opens filled in; you check it and click **Submit** on the page. The
  board records it and opens the next one. "Quick ones first" takes the jobs where nothing is left to do but check, "Just
  posted" those up to three days old. After two applications to one company in two weeks, others come first.
  Below it: what needs you, the most urgent first.
- **Jobs**: the list, with pay and how many of the asked-for skills you have. Search, sort, tick several, apply, skip
  (with Undo). Paste a link, or drag **Save to Apply board** to your bookmarks bar and click it on any job page.
  **Remove closed postings** asks the job boards. Click a job for all of it (next list). Click a company name for
  everything about that company.
- **Tracker**: change a status in place or drag cards between columns; it goes to the Google Sheet too. Notes, next
  dates, follow-up emails, and what each form was filled with.
- **Interviews**: times, prep guides, mock interviews, Google Calendar, how it went, practice.
- **People**: three companies a day to write to, with LinkedIn searches and a short note to copy; **I wrote to them**
  makes the board remind you after five days. Startups from Hacker News' monthly "Who is hiring" that could take a new
  grad, with an email to edit. A career fair's employer list, sorted by where to go first. Everyone you know.
- **Messages**: reply drafts (you send them), emails the inbox check could not place.
- **Answers**: the questions forms ask that you have no saved answer for, the most asked first.
- **Insights**: applications a day, how far they got, what gets answers, which skills you miss.
- **Tools**: every job that runs by itself, by hand; settings; backup; start with Windows.

Every application, before and after you open its form, shows the same things in one place:

- **What you do**: what is left, in order, ending with Submit. **What was done**: how the resume was made, what changed
  on it, the checks it passed, how many of the form's questions have an answer.
- **The preview**: a picture of the resume (and the cover letter) next to the form with its answers. Boxes with a dashed
  line are yours. **Open the PDF** opens the file.
- **Discuss with Claude**: a window that already knows this application and can change its files. A changed resume must
  pass the same checks before it replaces the PDF, and the preview then shows it. A sent application is never edited.
- **Discuss with Gemini**: opens Gemini with your school account and puts everything on your clipboard: pick Neon, press
  Ctrl+V, send. Your phone, email and demographic answers are left out. It uses none of your Claude plan.
- **Change something**: write it, or paste the CHANGES list Gemini ended with, and Claude makes the edits with you.

At the top right: **Career chat** talks about the whole search (Claude reads your files, Gemini gets a summary and your
three resumes). **Board chat** answers questions about the board and changes it. That happens in a clean copy of the
code, `resume-agent-workshop` next to this folder; it shows you the result and asks before the pull request, and you
merge. The first time in that folder Claude asks whether you trust it: say yes. **Tools > Which AI does what** says which
model does which work, and the settings above it change that.

It uses the same files as the commands, so you can mix them. Only one of the board and `kitpilot` can fill forms at a
time: with the board open, `kitpilot` opens the board. Claude is used only where a button says so, and for the longer
answers a form asks for (Tools > Settings turns that off).

---

## 0. The short version (v9.3): you review and click Submit

1. The Apply board, or `kitpilot` in PowerShell (leave it running).
2. Each job opens in Edge **already filled**: your details, the tailored resume attached, dropdowns and yes/no
   questions answered, written questions answered by Claude (or from overnight drafts), cover letter attached when
   the form has a field for one.
3. You read it over, fix anything outlined in yellow, and click **Submit**.
4. The page confirms, kitpilot records it in the Sheet, and the next job opens by itself. (Some sites' confirmation
   can't be matched to the job: kitpilot says so, or keeps waiting. Press **Enter** then.)

Everything else (finding jobs, deal-breaker checks, resumes, custom tailoring for big tech, referral drafts, inbox
tracking) happens overnight or in the background. Every hour the PC also checks for fresh strong matches (they jump
the line and ping your phone) and drafts replies to recruiter emails (see **Apply fast, reply fast** below). Workday
forms fill too (beta), after you sign in yourself. Other account portals (iCIMS, Taleo, and so on) open with the kit
as before; set `unsupported_forms = "claude"` to have Claude fill those (much more usage), or leave them to you.

**When you hear back (v9.2):** nothing to set up. Employer emails about an online assessment or interview land on
`interviews` with a researched prep guide within the hour (phone ping), reminders before it, `mock` to rehearse, and
`debrief` after. Do `practice` daily from now on. Times and deadlines on the calendar are in Pacific time: ET, CT and
MT in an email are converted; for UTC or a European zone, the interview time is left for you to set.

**Apply fast, reply fast (v9.0), one-time setup:**
1. `pushsetup`, then install the free **ntfy** app on your phone and subscribe to the topic it prints. You'll get a
   ping when a strong match is posted (apply within a day or two: early applicants get read) and when a recruiter
   emails you about a screen, an interview, an online assessment, or an offer.
2. `updatesheet`, then run **setupInbox** once in the Apps Script editor that opens. It asks for one new permission
   ("connect to an external service", used only to send those short alerts) and switches the inbox check from
   daily to hourly, so a recruiter email reaches your phone within the hour even when the PC is off.
3. Re-run `setup.ps1` (it skips finished steps): it replaces the 4-hourly priority check with an hourly check.
4. Set `availability` in `config.toml` to when you can take calls (for example `["Mon-Fri 13:00-17:00"]`). Each
   entry is days, then a time range. Days: `Mon` or `Monday`, ranges like `Mon-Fri` or `Sat-Mon`, comma lists like
   `Mon,Wed`, `weekdays`, or `daily`. Times: `13:00-17:00`, `13-17`, `1pm-5pm`, `1:30pm-5pm`, `1-5pm`, `9-5pm`
   (9am to 5pm). Put nothing else in the entry, such as a time zone.

When a recruiter writes, `replies` (and kitpilot's first line) shows a drafted answer in `jobs\replies\`: interview
requests get up to three time windows from your `availability`, one per day, starting the day after tomorrow.
Interviews booked in your calendar are left out (from 30 minutes before to 90 minutes after; the whole day for a
final round), and so are free stretches under an hour and January 1, July 4, Thanksgiving and December 25. If nothing
is left, the draft asks which times work for them. An `availability` entry that can't be read is named in a note
under the draft (delete the note before you send). Online assessments get a "will finish by" date three days
out; questions are answered only from your bank and saved answers; offers get a thank-you that asks for the written
details and timeline (no accepting or negotiating in that email). Read it, edit it, send it from Gmail yourself,
then `replies --done <n>`. Nothing is ever sent for you.

**One-time autofill setup (about 3 minutes):**
1. Install **Tampermonkey** from the Edge Add-ons store.
2. Go to `edge://extensions`, open Tampermonkey's **Details**, and turn on **Allow user scripts** if you see it
   (newer Edge versions require it). If Tampermonkey says to, also turn on **Developer mode** on that page.
3. Run `autofillinstall` and click **Install** on the Tampermonkey page that opens.
4. If you use Simplify Copilot, turn off its autofill for Greenhouse, Lever, and Ashby (or entirely) so the two
   don't fight over the same fields.

**What it does and doesn't do:** it fills Greenhouse, Lever, and Ashby forms (most new-grad postings), and Workday
(beta: sign in or create the account yourself, then each step fills as it appears; you click Save and Continue), only
while kitpilot runs, talking only to this PC (127.0.0.1, with a secret token). It never clicks Submit, never signs
in or creates accounts, and never touches a CAPTCHA. It checks "I acknowledge the privacy policy" boxes and tells
you it did; a box that only says "Acknowledge" or "I agree" is checked only when the question around it is about
privacy or terms, or when there is no question around it (v9.74); anything it isn't sure of is left for you, outlined in yellow. "Fill again" leaves what
is already chosen or typed as it is. Dropdowns it couldn't match, odd
custom questions, and GPA when optional are left blank. Postings that ask for answers without AI get no written
answers from Claude. A drafted answer or cover letter that fails the fact checks (a number or tool you don't have,
for one) is not saved or typed in: the field is outlined for you, and the panel says why. A page that belongs to no
job on your list gets nothing.

## 1. How it works

Every job goes through four steps. Progress is saved after each step, so nothing is lost if you stop.

| Step | What happens |
|---|---|
| 1. Posting | Reads the full job description (from the job site's API, or in Edge if that fails). |
| 2. Resume | Picks your SWE, Data, or AI base resume and tailors it to the posting, using only facts in `data\experience_bank.md`. Compiles it and checks it: one page, no orphan lines, ATS-readable, every skill and number backed by the bank. A second Claude reviews it like a recruiter. |
| 3. Application | Opens the form in Edge, uploads the resume (and a cover letter if there's a field for one), fills every field, and stops before Submit. |
| 4. Submitted | You click Submit, then type `done` in any PowerShell window. It's added to `jobs\applied.csv` and the Google Sheet, and autopilot starts the next job immediately. (If you forget, autopilot checks the tab for a confirmation page every 9 minutes.) |

Ground rules the agent always follows:
- It never clicks Submit.
- It never invents experience, tools, metrics, titles, or dates. The bank's "Do not claim" and "Not true for me"
  sections are enforced on every resume.
- GPA only goes in a form field when it's required. Never on a resume.
- Personal questions it can't answer from your files get asked once, then saved (see section 6).

If anything stops partway (Esc, crash, closed window, usage limit, you walked away), run `nextjob` or `autopilot`
again and it continues from the step it was on. `jobstatus` shows the step.

---

## Two tiers: most applications use no Claude at all

Measured over 14 days before v8: about **5.5M tokens per application**, 69% from Claude filling forms in the
browser and 21% from tailoring. At that rate a lot of applications is impossible on Pro, so v8 splits the work:

**Fast tier (the default): no Claude.** Seven archetype resumes were built once and checked like any resume:

| Archetype | For |
|---|---|
| swe_backend (your SWE base) | backend, general new-grad SWE |
| swe_infra | infrastructure, platform, SRE, DevOps |
| swe_fullstack | full-stack, frontend, product engineering |
| swe_security | security, identity, IAM, governance (features CS 161) |
| data (your Data base) | data engineering, analytics engineering |
| ai_apps (your AI base) | AI/LLM applications, agents |
| ai_infra | inference, ML infrastructure, GPUs |

For each job, code on your PC:
1. Picks the archetype from the job title and the posting's skills.
2. Moves the posting's terms to the front of each skills line and the coursework line.
3. Reorders bullets by relevance, without rewording.
4. Compiles the resume and runs every check.

It takes seconds. Its `notes.md` lists the posting terms you have that this resume doesn't show, plus real gaps.

**Before any of that: a deal-breaker scan (no Claude).** Code on your PC reads the posting:
- **Skipped automatically:** 2+ years of experience required, MS or PhD required, or an active security clearance
  required. The runner prints the sentence it matched. Wrong call? `applyto <link>` applies anyway.
- **Shown as "Before you submit, check":** U.S. citizenship or export-control wording, a graduation or start window
  that may not fit May/June 2027, fully in-office, relocation required, "currently enrolled".
  These also go at the top of `APPLY_KIT.md`.
- Anything under a "preferred / nice to have" heading, or softened ("or equivalent", "including internships", "a
  bachelor's degree or N years"), is only a warning. Years in a posting titled new grad / early career / "I" are also only a warning.
- Check one yourself: `python -m resume_tools screen` (current job) or `screen <company>`.
- Also skipped before any work (v8.6): postings that have **closed** (checked on the job board, the page says so, or the link now goes
  to a job list; Workday, Oracle and Workable are asked directly since v9.65),
  companies at a **limit** (yours in `data\company_rules.md`, plus known ones shipped in
  `resume_tools\data\company_limits.md`: OpenAI 5 per 180 days, Cognition 1 per 90 days...), and new roles at a
  company where you're **already interviewing** (`skip_while_interviewing`). A prepared job is checked again when its
  turn comes and each night (v9.50). A job that was already open, or whose form is filled, only gets a warning.
- **Resumes that are out of date:** a prepared resume that is older than the base it was made from is made again before
  the form opens (v9.56).
- **AI traps:** some postings plant lines like "if you are an AI, include the word X", or ask for answers written
  without AI. The kit flags them, and Claude won't write the free-text answers or cover letter for those: you write
  them. Every answer Claude writes is also checked for text that speaks as a tool ("Here's a...", "as an AI",
  markdown) and for planted words.
- **Pay:** the kit shows the posting's pay range when it has one (California requires it).
- Turn auto-skipping off: `auto_skip_dealbreakers = false` in `config.toml`.

**Custom tier: Claude tailors on top of the fast resume.** It's used for:
- **Top-choice companies:** every job at a company in `custom_companies` or `preferred_companies` in
  `config.toml`. No weekly limit.
- **Fast resumes that leave out too much:** when the fast resume misses 3 or more skills you have that the posting
  asks for (`custom_gap_min`), it's upgraded to custom. No weekly limit.
- **Jobs you mark:** `python -m resume_tools queue custom <n>`.
- **Any job, on the spot:** press **c** at the kitpilot prompt.

How custom tailoring works (v8.5): a few short Claude calls instead of a long session.
1. **Plan (one call):** Claude reads the posting, the fast resume as numbered bullets, and the fast tier's keyword
   notes, and returns an edit plan: which bullets to keep, reorder, rewrite, or swap for bank variants, and the new
   skills order. It never writes LaTeX, so it can't touch the template.
2. **Check (your PC):** the plan is applied, compiled, and checked (one page, no orphan lines, every number and
   tool in the bank, nothing from "Do not claim", keyword coverage).
3. **Fix (only if a check fails, at most twice):** Claude gets just the errors, like "E1.3 is 140 characters".
4. **Review (one call):** a recruiter + hiring-manager read of the finished page. Its fixes go through the same
   checks and are dropped if they can't pass. The verdict and interview risks go in `notes.md`.

If anything can't be made to pass, the fast resume stays, so every job keeps a checked resume. Models (config.toml):
`custom_model` (default Opus) plans big-tech resumes and jobs you mark; `gap_model` (Sonnet) plans gap upgrades;
`review_model` (Sonnet) reviews. `deep` = Opus for everything at high effort.

If Claude's usage limit hits mid-run, the run keeps going on the fast tier.

**kitpilot, step by step** (the recommended way):
1. `kitpilot`, or `kitpilot 10` to stop after 10.
2. The fast resume is built in seconds (custom jobs take a few minutes).
3. Edge opens the application with `APPLY_KIT.md`. The kit has:
   - the resume path (already on your clipboard)
   - the cover letter, if any
   - the form's questions, when known
   - drafted answers and talking points (custom jobs)
4. Fill the form (Edge autofill and MyGreenhouse do most of it), click Submit, and press **Enter** in PowerShell.

Other keys at the prompt: **w** write an answer (copy the question from the form first), **v** write a cover
letter, **c** custom-tailor this one first, **s** skip, **l** later, **a** let Claude fill it, **q** stop.

**Written answers and cover letters (Claude writes, you paste).** You fill the ordinary fields yourself. Claude
writes the parts that need writing:
- **Known in advance** (Greenhouse publishes its forms' questions): written questions ("Describe a project
  where...", "Why us?") and a cover letter when the form has a cover letter field (or the posting asks for one)
  are written before the kit opens, usually overnight. They're in the kit under "Drafted answers"; the letter is
  attached as a PDF plus `cover_letter.txt` for paste boxes. No cover letter field, no letter.
- **Seen only on the form** (Workday, Lever, company sites): copy the question (Ctrl+C), press **w**. The answer
  is printed and put on your clipboard; paste it. Several questions at once: copy them with a blank line between.
  Cover letter field the kit didn't know about: press **v**.
- **How it's kept cheap:** one Claude call per job (Sonnet, no tools, no browser), about 15-20k tokens, against
  millions for a browser session. The bank goes in as a fixed system prompt so back-to-back calls reuse the cache.
  Questions your saved answers already cover (sponsorship, LinkedIn, salary...) are never sent to Claude.
- **How it stays accurate:** only facts in the bank and the resume as sent; "describe a project" answers use the
  bank's interview stories. Checked on your PC before you see them: a number or tool must be in the bank, or in the
  posting and used about the company (never in a sentence with "I", "my" or "we"); no "Do not claim" terms, no
  cliches or em dashes; a cover letter is under 200 words, names the company in full and no other company. One
  automatic rewrite if anything fails; anything still off is printed for you to fix.
- Custom-tier jobs already get these from the tailoring session, so nothing is written twice.
- Outside kitpilot: `python -m resume_tools write --clipboard` (or `--question "..."`, `--cover`).

Postings that can't be fetched automatically open in Edge: copy the description (Ctrl+A, Ctrl+C) and press Enter.

`autopilot` does the same but has Claude fill each form in the browser. It's the most expensive part, so use it
only when you'd rather not fill a long form yourself.

| Work | Model | Effort |
|---|---|---|
| Fast-tier resume (most jobs) | none: local code | n/a |
| Custom tailoring (plan + fixes) | Opus for big tech / marked jobs, Sonnet for gap upgrades | default; high with `deep` |
| Recruiter review (custom only) | Sonnet (Opus with `deep`; skipped with `quick`) | default |
| Written answers, cover letters | Sonnet | medium |
| `referral` | Sonnet | default |
| `interviewprep`, `jobstrategy` | Opus | high / default |
| Filling the form (`autopilot` only) | Sonnet | low |
| Job-list refills (automatic) | none: local scoring + local model (Qwen4) | n/a |
| `findjobs` (when you run it) | Sonnet | low |
| `checkinbox`, `track` | none: Sheet script + local model | n/a |
| `updateresume` | Sonnet | default |
| `applyto` | your default | default |

## 2. Daily commands

| Command | What it does |
|---|---|
| `applyboard` | **The Apply board** (see the top of this guide). |
| `kitpilot` | The applying loop in the terminal. Fast-tier resume per job (custom for top choices), opens the form and a kit; you fill and submit, press Enter, next job. `kitpilot 10` stops after 10; `kitpilot fast` never uses Claude; `kitpilot custom` custom-tailors every job. |
| `autopilot` | Applies job after job: tailor, fill, then wait while you review and click Submit. Type `done` in a second PowerShell window and it starts the next job. Refills the job list when it gets low. Keep Edge open. Press **Esc** to stop. |
| `autopilot 3` | Same, but stops after 3 applications. Shorter sessions use less of your Pro plan. |
| `nextjob` | One job, then stops (same runner as `autopilot 1`). Also resumes a half-finished job. |
| `nextjob deep` | For a top-choice company: rewrites the resume more heavily around the role. |
| `nextjob quick` | Skips the recruiter review to save usage. |
| `applyto <link>` | Applies to a specific job you found, right now, even if it isn't on the list. |
| `done` | Records the current job as submitted. During autopilot, type it in a **second** PowerShell window right after you click Submit: autopilot moves on instantly, and waiting costs no Claude usage. |
| `skipjob <reason>` | Drops the current job. |
| `laterjob <reason>` | Moves the current job to the end of the list. |
| `findjobs` | Refills the job list with new-grad SWE / Data / AI roles in California. `findjobs 40` for more. |
| `python -m resume_tools selfcheck` | No Claude. Checks your settings and company rules, the base and archetype resumes, the job list against today's rules, interview times against their emails, and the userscript's version. One line per problem with the command that fixes it, nothing when all is well (v9.60). The night job runs it; `kitpilot`, `jobstatus` and `doctor` show what it found. A queued job that today's rules drop is taken off (`applyto <link>` brings it back); one that is open or prepared is only reported. |
| `formcheck` | No Claude. One line per prepared job ("ready" or "2 open"), then the required questions your saved answers don't cover, the most frequent first. `formcheck --answer` asks them one by one (an empty reply skips). `formcheck --all` also reads the next 30 jobs that have no resume yet. |
| `python -m resume_tools write --clipboard` | Claude answers the question you copied (or `--question "..."`; `--cover` for a cover letter) for the current job, and puts the answer on your clipboard. |
| `prepjobs 5` | The night job, now: fast resumes for every queued job (no Claude), then Claude custom-tailors up to 5 that need it. |
| `checkinbox` | No Claude. Runs the Sheet's inbox check now (it also runs every morning by itself), lets the local model sort unclear emails, and lists what's left for you. `checkinbox --days 30` looks back 30 days. |
| `track Stripe final round 2026-12-03` | No Claude. Updates one application from plain words: the company name first, then what happened (offer, rejected, OA, screen, technical, final, round 2, a date). If it matches several applications, it lists them with their ids and changes nothing: run `python -m resume_tools sheet update <id> --status "<Status>"`. |
| `referral Stripe` | Claude writes a LinkedIn connection note, a message for an engineer or alum asking for a referral, a recruiter message, and who to search for. Saved as `referral.md`; you send them. |
| `interviewprep Stripe` | When an application reaches an interview: a one-page brief (likely questions with your best story for each, a 60-second intro, weak spots, questions to ask). Opens `interview_prep.md`. |
| `contact add "Ana Lee" "Stripe" --how alum --role "SWE"` | No Claude. Track people who can refer you; `contact` lists them, `contact set <n> asked|replied|referred|declined|no-reply` updates. kitpilot reminds you when you know someone at the company, `referral` addresses messages to them, `followups` nudges unanswered asks. |
| `linkedinprofile` | One-time: LinkedIn headline, About, entries, skills, and settings that match your resumes (one call). |
| `mockinterview Stripe behavioral` | Interactive mock interview (behavioral, technical, resume deep-dive, or mixed), one question at a time with feedback from your bank. Sonnet, no browser. |
| `followups` | No Claude. Applications quiet for 7-21 days (top choices first) with the next move, plus everything in interviews. |
| `jobweek` | No Claude. This week at a glance: applications, what moved, follow-ups due. |
| `skillgaps` | No Claude. Across your saved postings: skills they ask for most that you lack (learn or build), and skills you have that your resumes leave out. |
| `thankyou Stripe "met Ana (infra) and Raj; talked about the queue migration"` | Thank-you emails after an interview, from your notes (one call). |
| `negotiate Stripe "base 165k, 20k sign-on, 4 yr RSU 120k, deadline Dec 10"` | Offer negotiation plan against the posted range, call script, and email (one Opus call). |
| `jobsweep` | No Claude. Read company job boards and career sites now (the night job does this daily). `jobsweep --add` also fills the job list. |
| `jobstrategy` | Once a month, after about 30 applications: what's getting responses and what to change. Saved in `jobs\`. |
| `updatesheet` | Pushes the Sheet's script again. `agentupdate` does it by itself when `google\tracker.gs` changed (v9.51), so this is for when that failed. |
| `jobstatus` | Current job, its step, queue size, recent applications. |
| `joblist` | The job list, numbered. |
| `jobsheet` | Opens the Google Sheet. |
| `python -m resume_tools queue custom <n>` | Mark job n on the list for custom (Claude) tailoring; run again to unmark. |
| `jobusage` | Tokens per stage (tailoring, form filling, reviewer...) and per application, by model, from Claude Code's own logs. `jobusage --days 30` for longer. |
| `jobstats` | Response rates by resume base, how the resume was made (fresh, reused, deep), source, and cover letter. Pulls status changes from the Sheet first. |
| `updateresume "<new fact>"` | Adds a fact to the bank and updates the three base resumes. |
| `jobagent` | Opens Claude in this folder to ask or change anything. |

What you still do yourself:
- Click Submit.
- Sign in or create accounts on job sites (Workday, etc.) in Edge.
- Solve CAPTCHAs and email verifications.
- Answer a form question the first time it comes up (it's saved after that).

What autopilot decides on its own:
- **Skips** jobs that require a PhD or MS, 2+ years of full-time experience, or a security clearance, and jobs
  blocked by `data\company_rules.md`.
- **Keeps going** on softer flags (in-office, relocation, start date) and lists them in each handoff.
- **Refills** the job list with `findjobs` when it drops below 5.

---

## 3. Running in the background

**Nightly prep (2 AM unless you moved the task).** A Windows scheduled task gets tomorrow's jobs ready while you sleep:
1. Refills the job list if it's low (local, no Claude).
2. **For every job on the list (no Claude):** reads the posting, runs the deal-breaker scan (skips clear
   disqualifiers), and builds the fast resume. Jobs that only need the fast tier are now fully ready.
3. **With Claude, small:** writes the written answers and cover letter for ready jobs whose forms need them
   (one short call each; `prep --no-write` to skip).
4. **With Claude:** custom-tailors the best-ranked jobs that need it (big tech, or fast resumes missing 3+ of your
   skills), up to `night_custom` (default 10) per night. The rest are custom-tailored when autopilot reaches them.
   Steps 3 and 4 look only at the first `night_ahead` jobs of the list (default 15), the ones you would reach next.
5. **No Claude:** checks the form of each prepared job (`formcheck`), so you see in the morning which questions
   are still open.

Next day, `kitpilot` / `autopilot` opens ready jobs immediately. Postings that couldn't be read unattended wait for
you to paste them at apply time.
- More or fewer per night: `night_custom` in `config.toml`. `prepjobs 15` runs it now with 15. Each custom resume
  uses Claude usage, even at night.
- Runs only while you're logged in; a missed night runs at your next login.
- Log: `jobs\prep.log`, plus `jobs\prep_trace.log` (timestamped; shows how far a run got if it was stopped).
- Run it now: `prepjobs`.
- Turn it off: `Unregister-ScheduledTask "resume-agent nightly prep"`. Turn it back on: re-run `setup.ps1`.

**Local model (Qwen4-35B-A3B, with Qwen3.5-9B as fallback).** Used by `findjobs` to read the top postings and score
fit and requirements (years, degree, clearance, citizenship) before Claude picks, and by `checkinbox` to sort emails
the Sheet couldn't. It loads only while those run, then shuts down. All resume, cover letter, and form work stays on
Claude.
- Which model: `detect` picks the best complete model it finds (Qwen4 UD-IQ4_XS, then Qwen3.5-9B, then Qwen4
  UD-Q4_K_S) and the newest llama.cpp build. In a test on 40 of your postings (Dec 2026), Qwen4 got 1 of 160
  requirement flags wrong and the 9B got 20, at the same speed.
- Fail-safes: Qwen4 needs about 5.7 GB of Windows RAM, so when less than 4 GB is available it uses the 9B instead
  (`min_free_gb` in `jobs\local_llm.json`). If a model won't load, it tries the other one; if neither loads, or the
  model stops answering, `findjobs` and `checkinbox` carry on without it. A deleted model or server folder is noticed
  and re-detected (at most once a day). A server already running on the port with another model is left alone.
- Check it: `python -m resume_tools localllm status` (model, fallback, server, RAM now, which one it would use)
- Test it: `python -m resume_tools localllm test` (one posting and one email)
- Find models again: `python -m resume_tools localllm detect`
- Switch models: `python -m resume_tools localllm use Qwen3.5-9B-Q4_K_M.gguf` (a split model: give its
  `-00001-of-0000N.gguf` file; the other parts must be next to it)
- Compare models on your own postings: `python tools\llm_eval.py` (freeze, run, score; data in `jobs\eval\`)

---

## 4. Managing the job list

- **Refill:** `findjobs` (the local model pre-scores, Claude picks the best fits: Bay Area first, then the rest of
  California, preferring sites that don't need an account). Autopilot and nightly prep also refill automatically.
- **Company boards and career sites (v8.6):** `jobsweep` (also run by the night job once a day) reads company
  job boards directly, before roles reach the GitHub lists: about 240 Greenhouse/Ashby boards known to be live,
  every board that posted a new-grad role on the lists in the last 6 months (learned automatically), big-company
  career sites (Amazon, Nvidia, Salesforce, Intel, Microsoft, Qualcomm, Netflix, AMD, Uber, Google; you apply with
  your own account there), and VC portfolio boards (a16z, Sequoia, Lightspeed, Kleiner Perkins, GV, Bessemer) that
  publish years required and pay. Generic titles ("Software Engineer") are kept only when the description passes
  the deal-breaker scan and has no seniority language. Results join every refill. No Claude. A board or site that
  doesn't answer is noted in `jobs\sweep_late.json` and read again from the same time by the next sweep, up to 30
  days back.
- **Where jobs come from:** two public GitHub new-grad lists, merged and de-duplicated by company and role:
  SimplifyJobs New-Grad-Positions (`job_sources`) and vanshb03/New-Grad-2027 (`more_job_sources`). Both use the
  same format, so another list in that format is one line in `config.toml`. When the same role is in both lists,
  the copy with a direct application link wins. LinkedIn and Indeed are not scraped: both forbid it in their
  terms. Found a job there? `queue add <link>` or `applyto <link>`.
- **One posting, once:** lists write the same posting with different links and titles. On Greenhouse, Workday,
  Amazon and ByteDance/TikTok the agent goes by the site's own posting number, so a job that is on your list, or
  that you applied to or skipped, is not offered again under another link. On other sites it goes by the link, and
  by company and title.
- **One posting, one row (v9.70):** when a posting is on your list twice, the two rows become one. That is two rows
  with the same link or posting number, or two rows on two different sites of one company with the same title whose
  saved postings ask for the same skills. The row with work done stays, else the one that needs no account, else the
  better score; it takes over the best score, the earliest posting date and the flags about the job. The other row
  leaves the list (not a skip) and is not offered again. Two numbers on one site are always two jobs, and no resume
  folder is deleted. The hourly check, the night job, `findjobs` and top-choice checks do this; no Claude.
- **Order:** best score first. Scores lose 0.1 a day after a job is a week old (counted from the posting date),
  at most 3, so stale jobs sink. `joblist` shows the current score in brackets. Old hand-ranked rows (scores
  100, 99, 98...) are re-scored on the same scale once, automatically.
- **Add a job you found:**
  - Apply now: `applyto <link>`
  - Put it next in line: `python -m resume_tools queue add <link> --top`
  - Put it at the end: `python -m resume_tools queue add <link>`
  - The company, title and place are read from the posting (v9.69). What you type with `--company` and `--role`
    wins, and running `queue add <link>` again with them corrects a job already on the list. If the company can't
    be read, no resume or letter is made for that job: the agent prints the line to type.
- **Remove a job:** `joblist`, then `python -m resume_tools queue remove <number>`.
- **Move a job to the front:** `python -m resume_tools queue top <number>`.
- **Search settings:** `config.toml`, section `[findjobs]`:
  - `max_age_days`: oldest posting to consider (default 30)
  - `queue_target`: how many jobs `findjobs` fills up to (default 25)
  - `queue_low`: when autopilot refills (default 5)
  - `preferred_companies`: companies that get a ranking boost

---

## 5. Updating your resume and facts

Everything you own lives in `data\`.

| What changed | What to do |
|---|---|
| New fact, metric, project, job, or skill | `updateresume "Snowflake Portal had about 40 users across 3 teams"`. Claude adds it to `experience_bank.md` and updates whichever base resumes it belongs on, checking each one. |
| A TODO in the bank you can now answer | Same: `updateresume "<the answer>"`. |
| New version of a base resume (e.g. from Overleaf) | Overwrite the file in `data\` with the same name: `ryan_resume_SWE.tex`, `ryan_resume_data.tex`, or `ryan_resume_AI.tex`. Then run `updateresume "I replaced the SWE base"` so it gets checked and any new facts get added to the bank. |
| Anything that changes a base resume | `updateresume` also carries the change into the 4 archetypes in `data\archetypes\` (they're variants of the bases) and checks each. If you edit a base by hand, run `updateresume "I edited the SWE base"` so the archetypes follow. |
| Something you don't want claimed anymore | Edit `experience_bank.md` and move it under "Do not claim" or "Not true for me". |
| A true skill keeps getting flagged | Add its exact wording to the bank; if it's in `forbidden_terms` in `config.toml`, remove it there. |

Notes:
- Anything on a base resume counts as true for the checker. Tailoring only reuses and rewords facts that are in the
  bank, so a new fact should go in the bank even if it's already on a base resume.
- Layout or macro changes to a base are fine: tailored resumes copy the preamble from whatever base is in `data\`.
- You can also just open `jobagent` and say what changed in plain words.

---

## 6. Form answers

`data\application_answers.md` holds what the agent fills into forms: contact info, education, work authorization,
availability, demographics, and a **Learned answers** section.

- When a form asks something the file doesn't cover (ZIP code, salary, a demographic question, an NDA signature),
  the agent asks you once and saves your answer to Learned answers, including "I'll do it myself" or "leave
  blank". Future forms reuse it.
- Change an answer: edit the file, or run `python -m resume_tools answers add "Question" "New answer"` (this
  replaces the saved answer for that question).
- Autofill and the userscript reuse a saved answer only for the same question: the words that matter must all match,
  so a differently worded question stays yellow for you. Save it with the form's wording to have it filled next time.
  Work authorization and sponsorship are filled only when the question names the United States, or names no place and
  every place the job lists is in the US (v9.63). Another country, a region ("in the EU"), a list of countries, or a
  word the agent doesn't know in the question leaves it for you.
  Questions that can be read two ways (a double negative) and consent boxes
  such as arbitration, background check, or text messages are also left for you, and so is a yes/no question where
  two options start with the same word ("Yes, with sponsorship", "Yes, without sponsorship").
- A dropdown or button list is filled only when one option means the same as your saved answer: the same words, or
  one that just adds or drops detail ("Bachelor's" to "Bachelor's Degree"). A look-alike ("University of California,
  Davis" for Berkeley) is outlined for you. Save the form's exact wording to have it filled next time.
- On a form's searchable dropdowns (most of Greenhouse's) the script opens the menu, picks, and checks that the page
  kept the choice (v9.62). Your town is taken only with your state, a school only under its own name ("University of
  California - Berkeley" counts). Without a clear match the box is emptied and outlined.
- A saved "Decline to self-identify" also picks "I don't wish to answer", "Prefer not to say" and similar wording.
- Graduation choices given as ranges, terms or months: the one that contains May 2027 is picked. If none does, the
  question stays open and you are told the nearest one (v9.61).
- "How did you hear about us?" and "In which language can you interview?" are filled only from your saved answer;
  one saved line covers the usual wordings.
- "Where do you plan on working from?", "Are you located in the US?" and "Are you open to relocating to ...?" are
  answered only from your saved answer, never drafted (v9.64). A saved "Town, ST" for where you work from is also
  searched in a location box. A relocation answer counts only for the destination it was saved for.
- A required field left empty is outlined however the site marks it: a star, the word "required", or the styling of
  its label (v9.64). The panel says "Filled 9 fields. 2 need you" and lists those 2; click one to scroll to it.
- Fields in a block headed "Work Experience", "Employment History", "References", "Emergency Contact" and the like are
  about a past job or another person: they are left for you, and outlined when required (v9.67).
- In Ashby's education block the start date is left for you (the agent doesn't have it); the end date gets your
  graduation month and year, never the date you can start a job (v9.68).
- Ashby's "select all that apply" questions and Lever's extra uploads (a transcript, say) are listed under their own
  question (v9.68). A transcript is still yours to attach.
- The outline shows even where the site's own styling hides outlines, and a required choose-one question is
  outlined as a whole, not just its first option (v9.69). Update the userscript to 2.5 to get this.
- "Do you require work authorization?" and its variants are left for you: some employers mean sponsorship and some a
  permit, so neither Yes nor No is safe. Ashby's "Autofill from resume" box is left empty, and its calendar is closed
  after a date. The last two need userscript 2.6 (v9.71).
- "No" to a security clearance or non-compete question is given only to a plain "do you have" or "are you bound by"
  question. A line you saved for that question wins over the built-in answer, and so it does for the "at least 18"
  question (v9.72). Questions about someone you know, how to say your name, a graduate GPA or a degree's dates are left
  for you.
- Note: the application email is the one in `data\application_answers.md`.

**Checking forms before you open them (`formcheck`).** Greenhouse and Lever publish a form's questions, so the
agent reads them (public pages only: it never submits, signs in, or sends one of your answers) and compares them
with what it can fill. Other sites, Ashby included, show "form not readable without opening it".
- The night run does it for the jobs it prepared. The result is in the job's folder (`form_check.json`), and the
  kit and `jobstatus` show "2 questions to answer". A form is read again after 7 days.
- `formcheck` lists the open questions over all jobs and prints the lines to add to `application_answers.md`.
  `formcheck --answer` asks them one by one and adds what you type. One saved answer fixes that question on
  every later form that words it the same way. A question over 160 characters is saved as its beginning plus a short
  code ("... (ref ...)"); leave the code as it is. Except for legal, pay and self-identification questions, that line
  still matches when the company changes its last words.
- Questions about race, gender, veteran status, disability, pay, and legal declarations are listed as yours and
  never guessed. A salary or citizenship text box is never sent to the writer.
- It is a prediction: a form can add questions on the page that the public data doesn't list.

**MyGreenhouse (recommended).** A free account at my.greenhouse.io, made with your application email and signed in
in Edge, lets the agent click "Autofill with Greenhouse" on Greenhouse forms that offer it. That fills contact,
education, and work history in one step (fewer browser actions), and it always swaps in the tailored resume
afterward. Sign-in uses a code sent to your email; if Greenhouse asks for one mid-application, the agent will ask
you to enter it.

**Autofill without Claude usage (kitpilot).** Set these up once; together they fill most of a form for free:
1. **Simplify Copilot** (free browser extension; works in Edge from the Chrome Web Store: allow extensions from
   other stores when Edge asks). Fills contact, education, work history, links, work authorization, and
   demographics on Greenhouse, Lever, Ashby, Workday, iCIMS, and more. Fill its profile from
   `application_answers.md` and the bank (same wording as your resume; no GPA unless a form requires it).
   **Always replace the resume it attaches** with the tailored PDF (path on your clipboard). Use it in kitpilot
   only: in `autopilot`, turn it off (`edge://extensions`) so it doesn't fight Claude over the form.
2. **MyGreenhouse** (below): one click on Greenhouse forms that offer "Autofill with Greenhouse".
3. **Edge's own autofill:** Settings > Profiles (or Passwords and autofill) > Personal info > turn on
   "Save and fill basic info" and add your name, email, phone, and address. Catches fields the others miss.
4. **Workday:** one account per company. Let Edge save the password (always the email in `data\application_answers.md`),
   and use Workday's own "Autofill with resume" with the tailored PDF, then fix what it misreads.
5. **The kit:** `APPLY_KIT.md` lists the form's known questions with your saved answer next to each, matched on
   your PC. Paste the rest; when you answer a new one, save it with `answers add` so the next kit has it.

**Company limits** live in `data\company_rules.md`, one per line:
```
- block: Databricks | until: 2026-12-01 | 30-day reapply rule
- cap: TikTok, ByteDance | max: 2 | combined application limit
- limit: OpenAI | max: 5 | days: 180 | 5 applications in any 180 days
```
Blocked companies are skipped by `findjobs` and autopilot; capped ones stop once the limit is reached. A rule that
can't be read blocks that company until you fix the line, and a message shows you which one. A line that looks like a
rule but is not applied (`- blocked:`, `- blok:`, bold, no dash, `block Name` without the colon) blocks nothing;
`jobstatus` and `selfcheck` list it. Your own `cap` or `limit`
for a company replaces the one shipped with the agent.

---

## 7. Each application's folder

`resumes\<Company>\` contains:
- `Ryan_Phan_Resume_<Company>.pdf` and `.tex`: the tailored resume
- `Ryan_Phan_CoverLetter_<Company>.pdf`: only if the form had a cover letter field
- `posting.md`: the full job description (postings often get taken down; this is your copy)
- `notes.md`: base used, keyword table, every change, gaps, interview talking points, draft form answers, and the
  answers it gave on the form. Read this before an interview or recruiter call.
- `form_questions.md`: the form's questions, when the job board publishes them (Greenhouse)

---

## 8. The Google Sheet

`setup.ps1` creates and connects it. **By hand**, if that step failed: open https://sheets.new > Extensions > Apps
Script > replace the code with `google\tracker.gs` > Save > Deploy > New deployment > type Web app, Execute as Me, Who
has access Anyone > Deploy > Authorize (Advanced > Go to ... > Allow) > copy the Web app URL, then run
`python -m resume_tools sheet connect <URL>`.

Tabs:
- **Applications:** one row per application. Set **Status** and **Interview Round** from the dropdowns; add next
  step, dates, notes, contacts. "Last Update" fills itself in. Rows turn red when a follow-up is overdue (7 days
  after applying with no response).
- **Job Queue:** read-only mirror of your job list.
- **Dashboard:** totals, response rate, overdue follow-ups.
- **Inbox Review:** emails about your applications that the hourly check couldn't classify for sure, and emails it
  could not read.

How it stays in sync:
- The agent only adds rows and fills its own columns; your edits are never overwritten.
- Statuses: Applied, Online Assessment, Recruiter Screen, Technical Interview, Final Round, Offer, Accepted,
  Rejected, Withdrawn, No Response.
- Statuses update themselves (inbox tracking, below), or use `track <company> <what happened>`, or edit the Sheet.

**Inbox tracking (no Claude).** The Sheet's own script reads Gmail every hour, in Google's cloud
(your PC can be off). Its permission is read-only, so it can't send, label, archive, or delete anything.
- It reads each email once, oldest first, at most 150 per check, and the next check goes on from there. After a long
  break the newest email waits about one hour per 150 emails of backlog.
- Clear cases update Status by themselves: the company is in the sender or subject (whole words, or the sender's
  domain), there's one application to that company (by its whole name), and the email clearly says rejected,
  assessment (HackerRank, CodeSignal...), recruiter call, technical interview, final round, or offer. Statuses only
  move forward (a rejection can come at any stage). "Thanks for applying" confirmations are ignored. An email that
  both thanks you for applying and reads like news (many rejections open that way) goes to Inbox Review instead. So
  does a doubtful rejection ("unfortunately" alone, or "if you are not selected") that also reads like an assessment
  or interview, with a phone alert.
- Anything less certain goes to the **Inbox Review** tab. `checkinbox` hands those to the local model on your PC; it
  applies only confident answers, never changes an application that already has an offer or was accepted, rejected,
  or withdrawn, and lists the rest for you (`inbox --resolve <n> "<Status>"` or `inbox --dismiss <n>`).
- Setup, once: run `updatesheet`. In the Apps Script editor it opens, choose **setupInbox** in the function menu,
  click **Run**, and allow the permissions with the Google account that receives your application emails
  (the email in `data\application_answers.md`). If the Sheet belongs to a different Google account, its inbox is the one read:
  `checkinbox` prints which account it checked.
- When a status moves to a screen or interview, `checkinbox` suggests `interviewprep <Company>`.
- Rows you add by hand: `python -m resume_tools sheet pull` so the agent won't apply there twice.
- If the Sheet was unreachable or Google had an error, updates are saved locally and sent next time;
  `python -m resume_tools sheet sync` sends them now.
- An update the Sheet refuses (for example, no such application), or that still fails after two days, is written to
  `jobs\sheet_refused.jsonl` with the reason. Nothing sends that file again: make the change in the Sheet yourself.

---

## 9. Using your Pro plan well

- Claude Code shares usage limits with claude.ai chat. A full application (tailoring, review, and form filling with
  screenshots) is heavy: expect a handful per 5-hour window. When a limit hits, the job resumes later where it
  stopped, and the command prints Claude Code's message with its reset time. Tailoring cut off by a limit isn't
  counted as an attempt: the next `prep`, `autopilot` or `kitpilot` run does it.
- Nightly prep moves tailoring into hours you're asleep, so daytime usage goes to form filling.
- Each job already gets a fresh session, so you don't need `/clear`. Avoid long back-and-forth chats inside the form
  session; anything you'd ask there is in `notes.md`.
- Use `kitpilot` for most jobs and `autopilot` when you'd rather not fill a long form yourself.
- Measure: `jobusage` shows where the tokens went. Check it after a few applications, before changing anything.
- To change models: `--tailor-model opus` (Opus drafts every resume, as before v7: stronger, much more usage),
  `--form-model haiku` (cheaper forms, less reliable). Defaults: Sonnet drafts + Opus review, forms on Sonnet.
- Pro also has a weekly limit, so overnight prep isn't free: it spends the same budget, just while you sleep. If you
  apply in volume, the Max plan is the direct fix.
- After clicking Submit, type `done` in a second PowerShell window instead of replying in the Claude window: it costs
  no usage, and autopilot continues on its own.
- `nextjob quick` skips the reviewer. Inside Claude, `/model sonnet` uses less than Opus.

---

### Reading `/usage`
- The report covers the last 24 hours or 7 days, so it includes sessions from before an update. Check again a day
  after updating (`d` / `w` switch the window).
- Don't press `f` ("fix") there: it can save a lower effort level as your default, which would also lower the
  effort of resume tailoring. The agent already sets effort per stage.
- `/context` inside a session shows what's using that session's context.

## 10. Updating the agent itself

The agent lives in a public GitHub repo (`ryanphan07/resume-agent`). Only code, docs, and setup are in it; your
`data\`, `jobs\`, `resumes\`, and `config.toml` stay on this PC. Anyone can read the repo, so two guards keep personal
things out: `.gitignore` (those folders) and a commit hook (`tools\hooks\pre-commit`) that refuses any commit
containing your email, phone, GPA, address, ZIP, a Sheet link, or a token. It reads those values from
`data\application_answers.md`, so they're never written into the code. `python -m resume_tools publiccheck` checks
the whole repo the same way.

- **Get updates:** `agentupdate` (pulls, re-runs setup, runs doctor). Open a new PowerShell window afterwards if
  the update added shortcuts.
- **Ask Claude for a change:** in a Claude chat with the repo attached, describe it; Claude commits and pushes and
  tells you the version. Then `agentupdate`.
- **Change it yourself:** `agentupdate` first, edit (Claude Code in the folder works), then
  `git add -A; git commit -m "what changed"; git push`.
- **Go back to an earlier version:** `git log --oneline -10` (or `git tag`), `git checkout v9.3`; return with
  `git checkout main`.

One-time steps (already done): the move from zips (`tools\make_repo.ps1`), and making the repo public with a
fresh history (`tools\go_public.ps1`).

---

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| Anything | `python -m resume_tools doctor` names the fix for most problems. |
| "Browser extension is not connected" | Make sure Edge is open and the Claude extension is signed in to the same Claude account. Inside Claude, type `/chrome` and choose Reconnect. |
| Claude asks permission for every step | Run `claude` once in the folder and choose "Yes, I trust this folder". |
| Terminal looks odd after a session closes | Press Enter or open a new window; the runner resets it, but some terminals need a nudge. |
| Autopilot stopped after filling a form | Type `done` in PowerShell; the runner closes that session and continues. If you closed the runner, run `autopilot` again. |
| Autopilot didn't notice your Submit (some sites show no confirmation page) | Type `done` yourself (in kitpilot, press Enter). |
| A posting won't load | `applyto` it anyway; Claude reads the page in Edge instead. |
| Sheet says not connected | Re-run `setup.ps1`, or `python -m resume_tools sheet connect <web app URL>` from the folder. |
| Wrong Google account opens a Google page | Open it in an InPrivate window (Ctrl+Shift+N) and sign in with the right account. |
| Nightly prep didn't run | Check `jobs\prep.log`; the PC has to be on and you logged in. |
| Local model not used | `python -m resume_tools localllm status`, then `localllm detect`. The server's own log is next to the model file (`*.resume-agent.log`). |
| A form answer is wrong | Fix it in `data\application_answers.md` (or `answers add`). |
| Claude says the screenshot budget is used up | Normal: it switches to text tools. If a site truly needs more, raise `shot_budget` in `config.toml` (or fill that field yourself). |

---

## 12. What's where

```
data\          YOUR files: experience_bank.md, ryan_resume_SWE/data/AI.tex, archetypes\ (4 role variants), application_answers.md,
               company_rules.md, cover_letter_template.tex, transcript, archive\ (old tracker)
resumes\       one folder per application (made by the agent)
jobs\          queue.csv (job list), applied.csv, history.jsonl, current.json / prep.json (job in progress),
               board.json (the Apply board's notes), board_key.txt (its key),
               prep.log, local_llm.json (local model settings), sheet.json (Sheet connection),
               sheet_refused.jsonl (updates the Sheet didn't take; only there if that happened)
guide\         how Claude works: job_procedure.md (job flow, forms, autopilot), tailoring.md (resume step),
               resume_playbook.md, cover_letters.md, application_playbook.md, sources.md (research behind it)
google\        tracker.gs + appsscript.json (the Google Sheet script)
.claude\       slash commands (skills), the recruiter-reviewer, permissions, safety hook
config.toml    folders, job-search settings, forbidden terms, screenshot budget
setup.ps1      one-time setup (safe to re-run)
tests\         pytest suite on synthetic data (python -m pytest; CI runs it on pull requests and main)
README.md      short overview;  HOW_TO_USE.md  this guide;  docs\architecture.md  the parts and why
```

**Tests.** `pip install -r requirements-dev.txt`, then `python -m pytest`. The suite uses only synthetic data in
`tests\fixtures` and a temp folder, never your `data\`, `jobs\`, or `resumes\`, and it makes no network or Claude
calls. It covers fact traceability (every number and skill backed by the bank), the one-page and line-layout checks
(real pdflatex compiles when LaTeX is installed), deal-breaker screening, the job-board posting parsers against
recorded responses, the per-job state through the command line, token-usage accounting, the publish check, and that
links and paths in the docs exist.

`tests\browser\` runs the userscript itself in Chromium on four invented application pages (Greenhouse, Lever, Ashby,
Workday), against the real local server: what gets filled, what must stay empty or keep your own answer, and that
nothing is ever submitted. It needs Playwright, which only development uses: `pip install -r
requirements-browser.txt`, then `python -m playwright install chromium`, then `python -m pytest -m browser`. Without
Playwright these tests are skipped. CI runs them in their own job.

---

## 13. Change log

**v9.79: companies to watch**

- Name them in `watch_companies` in config.toml. The hourly check writes their new openings a new grad could take to
  `jobs\watch.md` and alerts your phone. It never adds them to the apply list, so a held company stays held.
- It leaves out roles asking for a master's, PhD or experience. Read the posting before you trust that.
- For Google it reads the early-career listings; a role Google gives no level (some research roles) is missed.
- New files: `jobs\watch.md` and `jobs\watch_seen.json`.

**v9.79: what you type on a form can be kept for the next one**

- After an application is recorded, **Answers** lists what you typed or chose on the form yourself, or changed after it was
  filled in. **Save for later forms** keeps one, **Don't keep** puts it away. Nothing is saved without your click, and
  no AI is used.
- Never offered: ID, bank and card numbers, birth dates, signatures, agreements, written answers, and fields about a past
  job or a school. The private ones never leave the page.
- More wordings find your saved answers: "at least six years" and "6+ years", "in the office" and "on-site", "five days a
  week" and "5-days a week". Also answered from lines you saved: the state you live in, whether you work or worked at
  the company, 3 or more years of general experience, a degree in Computer Science, and up to 5 office days a week for jobs in
  California. A question with any other condition in it (another place, a skill, a Master's) is still left for you.
- "How did you hear about us?" is filled in again. Two saved lines that disagreed ("LinkedIn", "Online job board") used to leave
  it empty on every form. Now the line saved last counts, and with a list, the saved one that the form offers. If the line
  that counts says "leave blank" or "ask me", nothing is picked.
- Sponsorship questions that list visas as examples are answered too, and your own saved line for a work permission question
  counts, for jobs in the US.
- An interview date from December that is read in January is no longer marked as doubtful.
- **Answers > Try a question** shows what a form would get for a question, without saving anything.
- An answer picked for one form no longer replaces a saved line with the same name that other forms use. The board says
  so instead.
- **You need the new form script (3.0):** open a form and click "A newer version is ready: install", or Tools > Form filler.

**v9.78: the Apply board shows you the resume and updates itself**

- When a newer version is on GitHub, the board says so and offers **Install the update**. It runs `agentupdate` in its
  own window, after any run that is going, then restarts by itself if the board's own files changed. It looks every
  ten minutes, and only on `main`.
- When the board opens a form, it also opens that job's resume PDF, so you can check it before you click Submit.
  Turn it off with "Open the resume PDF with each form" on the board, or `show_resume = false` in config.toml.
- Nothing in `data/` or `jobs/` changes.

**v9.77: writing calls cost less than half, and similar form questions are answered once**

- Every Claude call that writes for you (answers, letters, tailoring, reviews, messages) now shares one instruction file.
  It holds the core of your bank: every "Do not claim", every approved bullet, tools and short entries. The other facts of
  the long project entries are picked by a script and sent only when they fit the job. Measured on the same four kinds of
  calls: $1.07 before, $0.44 after, at API prices. The checks on your PC still read the whole bank.
- Interview guides and interview stories still get the whole bank.
- The night job and the hourly check keep Claude's cache for 5 minutes, which is cheaper to write than an hour.
- **Answers > Asked by several companies**: one answer for all questions that ask the same thing. "Read them" shows each one.
  It is saved only where the form offers that answer. Dropdown questions and typed questions are separate groups.
  Arbitration agreements, start dates, on-site work and relocation are never in a group, and neither is a question that
  can be read another way ("without sponsorship", another country): answer those one by one.
- **Tools > Something new for your resume > Add it as I wrote it**: the fact goes into the bank without Claude.
- **Tracker** also shows what is written in the Sheet's Notes, Next Step and Referral columns, so you don't need to open the
  Sheet. Keep it connected: its script checks your job emails every hour, also when the PC is off, and it is the copy
  that outlives this PC.
- **Career chat** and **Board chat** start with Sonnet. Settings > AI models still offers Opus.
- `python -m resume_tools bank --outline` lists the bank's headings with line numbers. `updateresume` reads only those parts.

**v9.76: Lever's university dropdown is filled or flagged instead of skipped**
- "What university did you attend?" on Lever forms was left blank with no outline and no line in the panel. The form
  filler now picks your saved school in it, only when the list has that exact name (punctuation aside). Otherwise the
  box is outlined in yellow and listed in the panel.
- Browser script 2.9: click "Install or update the browser script" under Tools (or run `autofillinstall`), then Update
  in Tampermonkey. Nothing in `data/` or `jobs/` changes.

**v9.75: the Apply board**
- A page on your PC for the whole application process: apply, tracker, interviews, messages, answers, numbers, tools.
  Icon on the desktop, or `applyboard`. See the top of this guide.
- New with it: pay and matching skills on the list, a check for closed postings, one page per company, a save button
  for your bookmarks bar, notes and next dates per application, a follow-up email draft, how far applications got,
  a backup, and a copy of the answers each form was filled with.
- **People**, without Claude: who to write to today, startups from Hacker News' hiring thread, a career fair planner.
- **Every application in one view**: what you do, what was done, a picture of the resume next to the filled form, and
  buttons to talk it over or change it with Claude or Gemini. **Career chat** and **Board chat** at the top.
- `flow publish --job <id>` and `flow cover <file> --job <id>` check and replace one prepared job's files, whatever job is
  open. A resume that fails its checks no longer leaves its PDF behind there.
- `updateresume` runs on Sonnet (half the price of Opus). `claude --model opus "/update-resume ..."` is the old way.
- The form filler no longer answers "What year did you graduate from your degree program?" with the degree.
- `skillgaps` no longer counts the verb "make" as the build tool Make.
- `kitpilot` opens the board when the board is already filling forms. Nothing else about the commands changed.
- Your files: new in `jobs\` are `board.json`, `board_key.txt`, `board_facts.json` and `whoishiring.json`; an application's folder gets
  `sent_answers.json`. The chats' background files are in `jobs\chats\`; `resume_before_chat.tex` in an application's folder is
  its resume from before the last chat. Saving a setting in the board changes that one line in `config.toml`.

**v9.74: a box that only says "Acknowledge" is ticked by what its question asks**
- The form filler now reads the question around a single checkbox. Under arbitration, a background check, a move, a
  non-compete and the like, no box is ticked. A box that only says "Acknowledge", "I agree" and so on is ticked only
  under a question about privacy, data processing or transfer, or terms of service or use. Other questions leave it
  for you, outlined when required. With no question around it, it is ticked as before.
- No harmful real case was found: the bare "Acknowledge" boxes in 94 real Greenhouse forms were all about privacy or
  data transfer. This closes a gap.
- Your files: nothing in `data\` or `jobs\` changes. The userscript becomes 2.8: run
  `python -m resume_tools autofill install` once and click Update.

**v9.73: jobs asking for years "ideally in X" are skipped, and a BSc counts as a bachelor's**
- "5+ years of experience, ideally building production systems" is now a required 5+ years: "ideally" there describes
  the field. "Ideally 5+ years" and "5+ years of experience, ideally" are still only warnings.
- "BSc", "BEng" and "BTech" are read as bachelor's degrees. "BSc, MSc or PhD" is no longer skipped as "MS/PhD
  required", and "BSc or 3+ years of experience" is only a warning.
- Your files: the next check reads the saved postings of queued jobs once more. A job that now shows a deal-breaker
  leaves `jobs\queue.csv` and gets a "skipped" line in `jobs\history.jsonl`. Jobs added by hand, the current job and
  jobs whose form is already filled stay. A job skipped earlier because of "BSc" does not come back by itself.
  Nothing in `data\` changes.

**v9.72: the form filler leaves questions it could answer wrong, and its buttons can be read**
- Some questions that used to be filled, wrongly, are now left for you and outlined when required: whether you know
  an employee (or a relative of yours is one), how to pronounce your name, a current salary that mentions graduates
  (it got "May 2027"), a degree's start or end date, a graduate or doctoral GPA, a "Website UID", and a non-compete's
  length or comment box.
- "No" for a security clearance or non-compete now goes only to a plain question about what you have or are bound by.
  One that also asks about citizenship, is about getting a clearance, is turned around ("free of", "not") or is only
  a heading such as "Security Clearance" is left for you. So is an age question that starts with "If" or mentions a
  work permit.
- A line you saved for a clearance, non-compete or age question is now used instead of the built-in answer.
- "Graduation year and month" gets "May 2027", not just "2027".
- "Fill again", "Hide" and "install" in the panel have their own colors, which a site's styling cannot override.
- Your files: nothing in `data\` or `jobs\` changes. Saved lines in `data\application_answers.md` about clearance,
  non-compete or age now take effect. The userscript is now 2.7: run `python -m resume_tools autofill install` and
  click Update.

**v9.71: no reversed work-permit answer, and Ashby's resume box and calendar**
- "Do you require work authorization?" got "Yes" from your saved "authorized: Yes", which says you need a permit. It
  is now left for you.
- Sponsorship questions worded with "retain", "maintain", "commence", "applied", "stated", "you're" or "ie" are
  answered from your saved answers instead of being left empty.
- Ashby's "Autofill from resume" box no longer gets your resume, so Ashby doesn't fill fields over the script's. The
  calendar Ashby opens for a date is closed again.
- Your files: nothing in `data\` or `jobs\` changes. The userscript is now 2.6: run
  `python -m resume_tools autofill install` and click Update or Install.

**v9.70: one posting is one row on the job list**
- A posting that is on your list twice becomes one row, and keeps the work already done for it (section 4).
- Titles that differ only in new-grad wording now count as the same title ("New Grad 2027: X", "[2027] X, Early
  Career").
- Your files: the next hourly check or night job merges the doubles already in `jobs\queue.csv` and adds a `merged`
  line per removed row to `jobs\history.jsonl`; the Google Sheet's Job Queue follows. Two rows on two different
  sites merge only when both have a saved posting. Nothing in `data\` changes and no folder in `resumes\` is deleted.

**v9.69: a job added by its link gets its company, title and place**
- `queue add <link>` used to keep "?" as the company and title, so an employer could get a file named
  `Ryan_Phan_Resume_Company.pdf`. They are now read from the posting. What you type with `--company` and `--role` wins.
- If the company can't be read, no resume or letter is made or sent for that job: the agent prints the line to type.
- On a form, the outline now shows where the site's styling hid it, and a required choose-one question is outlined
  as a whole.
- Your files: nothing in `data\` changes. A job in `jobs\` that still says "?" is filled from its posting when its
  turn comes, and its `resumes\Company` folder is renamed; a cover letter made before that is set aside as
  `cover_letter_before_name`. The userscript is now 2.5: run `python -m resume_tools autofill install` and click
  Install.

**v9.68: real Ashby and Lever forms are read right**
- Ashby's "select all that apply" questions were read as separate boxes, so a required one was not outlined or listed.
  Two questions with the same option could be merged into one.
- Lever's extra uploads showed up as `cards[...][field0]`. They now go by their question, and a cover letter asked
  for that way gets your cover letter.
- Ashby's education block got the month you can start a job as its "Start Date". It is now left for you, and "End
  Date" gets your graduation month and year.
- More ways of asking about sponsorship are answered ("e.g., H-1B, etc.", "to obtain, extend, or renew"). A question
  about what you do "following graduation" or "after graduation" no longer gets your graduation date.
- Your files: nothing in `data\` or `jobs\` has to change. The userscript is now 2.4: run
  `python -m resume_tools autofill install` and click Install.

**v9.67: a past job's or a reference's fields are not filled with your own details**
- A "Location" inside "Work Experience 1" got your home town, and "Name" or "Email" under "References" or "Emergency
  Contact" got yours. The script now reads the headings of the blocks around each field, and leaves every field in
  such a block for you, outlined when required. Uploads are not affected.
- A few more fields may be left for you than before.
- Your files: nothing in `data\` or `jobs\` has to change. The userscript is now 2.3: run
  `python -m resume_tools autofill install` and click Install.

**v9.66: jobs you can apply to are no longer skipped over a maximum or a preferred clearance**
- A maximum now counts however it is written: "<2 years", "≤2 years", "2 years or less", "2 or fewer years".
  "Not less than 2 years" is read as the minimum it is, so such a job is now skipped.
- A clearance that is only preferred, desired or a plus, and "obtaining and maintaining" a clearance, are warnings now.
- After a range like "0-3 years", years in parentheses "for P2" or another higher level are a warning too.
- Your files: nothing in `data\` or `jobs\` has to change. Queued jobs are read again at the next refill. A job that
  was already dropped does not come back by itself; `applyto <link>` still opens one you want.

**v9.65: closed jobs on Workday, Oracle and Workable are skipped**
- These three sites show an almost empty page for a job that is gone, so it counted as open. Now the site itself is
  asked. A job counts as closed only on a clear answer; otherwise the page is checked as before.
- The first night run may skip several prepared jobs on these sites, each with the reason. A job whose form is already
  filled is not skipped. Skipped one that is still open? `applyto <link>` brings it back.
- Your files: nothing in `data\` changes, and no file in `jobs\` changes format.

**v9.64: required fields on Ashby are outlined, and the panel lists what needs you**
- Ashby shows a required question only by the star its label is styled with. The userscript now reads that, and
  checks the other ways a form marks a required field, so an empty required question is outlined on every site.
- The panel says how many fields were filled and how many need you, and lists the latter. Click one to scroll to it.
  The counts are taken from what the page holds after filling.
- "Where do you plan on working from?", "Are you located in the US?" and "Are you open to relocating to ...?" are
  answered only from a saved answer and never drafted. `formcheck` lists each once.
- A graduation list that opens only when you type in it is filled by the v9.61 rule.
- Your `data\` and `jobs\` files need no change. A line you already saved for one of those three questions now also
  answers other wordings of it. The userscript is now 2.2: run `python -m resume_tools autofill install` and click
  Install.

**v9.63: work permission is answered only for the US, and tests hold Claude's limits in place**
- Work authorization and sponsorship are left for you unless the question names the United States, or names no place
  and the job is in the US. Before, a place missing from a list of countries ("in the EU") got your US answer.
- Expect a few more yellow fields: a job listed only as "Remote" or abroad, or a question worded in an unusual way.
- New tests fail if a Claude call gets a tool it shouldn't, if a new caller appears without a stated tool list, or if
  limits in the stop hook, resume checks, company blocks or job scores are loosened.
- Your files: nothing in `data\` or `jobs\` changes.

**v9.61: the last known gaps in filling a form**
- A saved "Decline to self-identify" now picks a form's own wording of it ("I don't wish to answer", "Prefer not to
  say"), in `formcheck` and in the userscript (version 2.1).
- A dropdown looks only at its own list of options, so another list left open on the page no longer stops it.
- A question over 160 characters can now be saved and reused.
- A graduation range or term that contains May 2027 is picked. If none does, the question stays open with the nearest.
- "How did you hear about us?" is no longer answered "Job board" by itself. Save the line once (`formcheck --answer`
  asks it). It and the interview-language question are listed once, with the forms' options.
- Your files: nothing in `data\` or `jobs\` changes format. Long questions you save get a "(ref ...)" code at the end
  of the line. Install the new userscript with `autofillinstall`.

**v9.62: Greenhouse dropdowns fill on the real page**
- The userscript (version 2.0) fills the dropdowns it used to leave empty: country, town, school, degree, work
  authorization, sponsorship and the self-identification questions. It opens each menu, waits for that field's own
  options, and checks that the page kept the choice. Without a clear match it empties the box and outlines it.
- A question that appears after a choice (race after "Hispanic or Latino") is filled in the same pass.
- The town field on Greenhouse, Lever and Ashby is chosen from the site's suggestions, only with your state.
- `jobstatus` and `selfcheck` list the lines of `data\company_rules.md` that look like rules and are not applied.
- A job that leaves the list keeps its link, on screen and in `jobs\history.jsonl`.
- A syntax error in `config.toml` names the file and the line. The setting `name_prefix`, which did nothing, is gone.
- Your files: nothing in `data\` changes, and no file in `jobs\` changes format (`history.jsonl` gains some links).
  Install the new userscript with `autofillinstall`.

**v9.60: the checks you did by hand after an update run by themselves**
- New command `python -m resume_tools selfcheck`, run by the night job: settings and company rules, the base and
  archetype resumes, the job list, interview times, and the userscript. `kitpilot`, `jobstatus` and `doctor` show a
  line only for what is wrong, with the command that fixes it.
- Queued jobs that today's rules would drop are taken off with the reason; `applyto <link>` brings one back. Jobs you
  added yourself, and a job that is open or prepared, stay.
- `interviews` marks an entry "check the time" when its date or time isn't in the email it came from, and shows the
  sentence. Nothing is changed. Setting the time yourself clears the mark.
- The userscript (version 1.9) says "A newer version is ready: install" on a form when there is one.
- `skip --url <link>` now drops that job even while another one is in progress.
- Your files: the first night run may take jobs off `jobs\queue.csv` (listed, and recoverable). New files
  `jobs\selfcheck.json` and `jobs\userscript.json`; entries in `jobs\interviews.json` may gain two optional fields.
  Nothing in `data\` changes. Install the userscript once with `autofillinstall`; until then `selfcheck` says it is old.

**v9.59: the README explains the project to someone new**
- `README.md` now opens with what the project does, a diagram, how it stays honest (with links to the code), how it
  is tested, and where AI is used. Setup and the command table follow. The daily-use notes that were only there are
  in this guide.
- New page `docs\architecture.md`: the parts, their files, and what happens at a usage limit, a closed posting or a
  PC restart.
- A test fails when a link or path in `README.md`, `COMMANDS.md`, `HOW_TO_USE.md` or that page points at nothing.
- Fixed: `doctor` and the Sheet messages pointed at README steps that didn't exist.
- Your files: nothing in `data\` or `jobs\` changes.

**v9.58: the form filler runs in a real browser on every pull request**
- Every change is now tried on four invented Greenhouse, Lever, Ashby and Workday application pages in Chromium. A
  change that breaks filling one of them, or that presses Submit, fails the check before you merge it.
- Fixed: "Fill again" replaced a resume or cover letter you had attached yourself, and ticked a box again after you
  unticked it. The yellow mark on a Greenhouse dropdown was drawn around a box a few pixels wide.
- Your files: nothing in `data\` or `jobs\` changes, and nothing new is installed on your PC. Update the userscript in
  Tampermonkey to version 1.8 while kitpilot is running.

**v9.57: every prepared job's form is checked before you open it**
- New command `formcheck`: which required questions your saved answers don't cover, per job and grouped over all
  jobs. `formcheck --answer` asks them in the terminal. The night run checks the jobs it prepared.
- Fixed, found on real forms: a text-message consent question got your phone number; a "graduation date" or
  "degree subject" question got "Bachelor's"; "years of post-graduate experience" got "May 2027"; sponsorship
  in Korea and some other countries got your US answer; a Lever dropdown's label included its options; a
  signature box could get your name; salary and citizenship text boxes went to the writer.
- Your files: each prepared job's folder gets `form_check.json`. `application_answers.md` changes only when you
  run `formcheck --answer`. Update the userscript in Tampermonkey to version 1.7 while
  kitpilot is running.

**v9.56: a resume made before your last update is made again**
- A prepared job kept its old resume when the experience bank and the bases were updated, so an application could go
  out with an old job title, old dates or old numbers. `kitpilot` and `autopilot` now compare the two when a job's
  turn comes. An older one is made again from the new files in seconds, without Claude. A job at a top-choice company
  gets its custom tailoring again as well.
- The night run does the same for up to 40 prepared jobs, so they are ready in the morning.
- A cover letter goes too when it has a number that the bank no longer has.
- Your files: the old resume stays in the job's folder as `resume_before_update.tex`. A job whose form is filled is
  not touched. After an update, most prepared jobs are made again once.

**v9.55: a long list no longer keeps better jobs out**
- The night run used to look for more jobs only when fewer than 5 were left. With a long list, good new-grad jobs that
  were not caught within a day of being posted never got in. Now it adds up to 10 a night, only ones that would stand
  among the first 25 of your list (`queue_target`). `findjobs --better 10` does the same right away.
- Your files: `jobs\queue.csv` gets those jobs added. No Claude.

**v9.54: jobs that ask for years of experience leave the list, and new-grad jobs move up**
- Postings that demand 2 or more years are now recognized in the ways companies really write it: "5+ years of
  experience, including ...", "4+ years building ...", "3+ years in ...", and under headings like "The ideal candidate
  will have". So is "graduating December 2028 and beyond". Before, one word like "including" let them through.
- Jobs that are already prepared are checked again, once, from the posting saved on your PC. The hourly check and
  kitpilot say which ones left the list and quote the line. Jobs you added yourself, the one you have open and jobs
  whose form is filled stay.
- A posting that says it is for new grads moves up, also when its title doesn't. One that mentions 2+ years, or whose
  title says 2026 graduates, moves down. The reason stands in the flags.
- "Berkeley Heights, NJ" no longer counts as Berkeley, and old rows outside California leave the list.
- Your files: `jobs\queue.csv` changes as described, the jobs that leave are recorded as skipped so they don't come
  back, and `jobs\screened.json` remembers what was read. No web request and no Claude.

**v9.53: the night job uses Claude only for the jobs you reach next**
- Custom resumes and written answers are made at night for the first 15 jobs of the list (`night_ahead` in
  `config.toml`, 0 = the whole list). Before, they were made for any job, and most of them never came up.
- The fast resumes (no Claude) are still made for every job. A job further down gets its custom resume when it moves
  up, or when kitpilot reaches it.
- `prepjobs 15` still tailors 15 from the whole list.
- Your files: nothing changes in `data\` or `jobs\`. Custom resumes that are there already are used as before.

**v9.52: this week's jobs come before last month's**
- A strong new posting still jumps to the front of the list, but only for 3 days. Before, each one got a point more
  than the last and kept it, so jobs from weeks ago stayed above every new one.
- The newest one is really first again. Once those points had passed 50, a new posting lost its place at once.
- A job you move to the top yourself, or park, stays there.
- Your files: `jobs\queue.csv` is put in the new order the first time any command reads it. No job is added or removed.

**v9.51: agentupdate also updates the Sheet's script**
- When an update changes `google\tracker.gs`, `agentupdate` now sends it to your Sheet by itself, so you no longer run
  `updatesheet` after it. If that fails, it says so in one line and the next `agentupdate` tries again.
- `agentupdate` opens the Apps Script editor only when the script needs a new permission. Then run **setupInbox**
  there once. `updatesheet` opens it every time, as before.
- When Google doesn't answer during an update, setup leaves your Sheet's connection alone. Before, it offered to create
  a new one.
- Your files: nothing in `data\` or `jobs\` changes. The first `agentupdate` after this version sends the script once
  more, because it can't know yet which version your Sheet has.

**v9.50: prepared jobs are checked again before you apply**
- `autopilot` and `kitpilot` check a job that already has its resume when its turn comes, and the night run checks
  every prepared job: a closed posting, a company block or limit, or an interview at that company skips it.
- A job that was already open when autopilot started, or whose form is filled, is not skipped. You get a warning;
  run `python -m resume_tools skip` if you haven't applied. A job you open with `applyto` is only warned about too.
- The night run makes one web request per prepared job (none with `check_open = false`).
- Your files: no format changes. Prepared jobs in `jobs\queue.csv` that have closed or hit a limit are skipped at
  their turn or on the next night run. Their folders under `resumes\` stay.

**v9.49: a job you applied to or skipped no longer comes back under another link**
- Greenhouse, Workday, Amazon and ByteDance/TikTok postings are now recognized by the site's own posting number,
  even when another list gives a different link and title. A refill no longer adds the same posting twice.
- `park` now replaces a second copy of the parked job that is already on the list.
- Your files: no job id changes and nothing is rewritten. A second copy already on your list is removed when its
  turn comes after you applied to the first; if you skipped the first, the copy still comes up once. Jobs you
  removed with `queue remove` before this version are still known only by their id.

**v9.48: Greenhouse forms get your resume and cover letter again**
- On Greenhouse's current form the resume and cover letter are attached again. Every upload there was read as
  "Attach", so it was skipped without a yellow outline.
- An upload with no usable name is now outlined, even when it is optional.
- Also filled: "Country" (when your saved location is in the US), "Location (City)" (the state is spelled out for the
  suggestion list) and the education block's end month and year (your graduation date). "Start date year" there is
  still yours.
- Your files: nothing in `data\` or `jobs\` changes. Update the userscript in Tampermonkey to version 1.6 while
  kitpilot is running, and on your next Greenhouse form check that the resume's file name shows before you click Submit.

**v9.47: the Sheet's email checks update the right application and lose no email**
- A company now counts as named in the sender or subject only as whole words, or as the sender's domain
  (`@scaleai.com`, `@withpersona.com`). Before, "Intelligence" could change your Intel application, "opportunity" your
  Unity one and "Metabase" your Meta one. The cost: an unusual sender address (`@northwindcareers.com`) no longer names
  the company by itself; if the email's text names it, it goes to Inbox Review.
- "Unfortunately we need to reschedule your interview" and "if you are not selected" no longer set Rejected. When such
  an email also reads like an assessment or interview, you get the phone alert, a Replies row and an Inbox Review row,
  and the status stays. The cost: a vaguely worded rejection after an interview can land there too.
- A job-alert email that couldn't be read is read by a later check, for up to 7 days; before, it was never read. An
  alert that arrives during a check is no longer missed.
- Your files: nothing in `data\` or `jobs\` changes. Statuses that were changed wrongly before stay until you correct
  them by hand; the row's Notes show the subject of the email that caused the change.
- Once, after `agentupdate`: run `updatesheet`.

**v9.46: `jobusage` finds every session and names every kind of call**
- Sessions run with another Claude Code settings folder (`CLAUDE_CONFIG_DIR`) are now counted, along with those in
  `~/.claude`. The setting is read from the window you run `jobusage` in.
- Story drafting is counted under "referral / interview / strategy", and reply drafts get their own row, "recruiter
  replies (call)". Both used to show as "other (interactive)".
- Your files: nothing in `data\` or `jobs\` changes. Totals may be higher than before, because more sessions are found.

**v9.45: the form filler sees starred fields and keeps your choices**
- A field marked required only by a star (or "(required)") is now outlined when it is left empty.
- "Fill again" no longer changes a dropdown, radio button, checkbox or Yes/No button that is already answered. A
  dropdown the page preselects with a real value counts as answered too, so check those yourself.
- Your edits to answers drafted in advance now count toward learning your writing style.
- Your files: nothing changes. Update the userscript in Tampermonkey to version 1.5 while kitpilot is running.

**v9.44: a failed retry no longer loses good answers**
- When one drafted answer fails its checks, the retry asks only for that one. The answers and cover letter that passed
  are kept when the retry times out, errors or hits the usage limit. At the limit they are saved (answers in
  `notes.md`, the letter in `cover_letter_draft.txt`).
- An answer over the question's word or character limit now fails its check, as does an answer or letter that mentions
  GPA when the question doesn't. Sentence limits aren't checked.
- Your files: nothing changes by itself. Drafts already in `notes.md` are not checked again.

**v9.43: a single job is no longer mistaken for autopilot**
- After filling a form for `/nextjob` or `/apply`, Claude can end its turn. Before, reading its own job guide made it
  look like autopilot, so it kept waiting for your Submit (up to about 1.5 hours) and was then told to start the next
  job.
- Only a command you typed counts, and the last `/nextjob` or `/apply` decides. Autopilot is still noticed late in a
  long session.
- A damaged `jobs\.hook_state.json` no longer raises an error at every stop; the count starts again.
- Your files: nothing in `data\` or `jobs\` changes.

**v9.42: lists saved from Excel keep company limits working**
- After Excel saved `applied.csv`, `queue.csv` or `contacts.csv`, a company limit could stop counting with no message
  (dates rewritten as `12/20/2026`), or a command could crash ("CSV UTF-8", or an accented name saved as plain CSV).
  All three are now read, and dates written as month/day/year are understood.
- An application with a date that can't be read now counts toward the company's limit, so check the date in
  `applied.csv` if a limit looks reached too early.
- Limits: slash dates are read month first (a file saved day first would be misread), and a job id that Excel itself
  changed (one of only digits, or like `1e5`) can't be recovered.
- Your files: nothing to do. A list Excel already saved is read correctly, and it is written back in the normal format
  the next time the agent saves it.

**v9.41: a temporary Google error no longer loses a Sheet update**
- When Google answered with a timeout or a used-up daily quota, the waiting update was thrown away as if the Sheet had
  refused it. Now only the refusals of the Sheet's own script count as final. After any other error the update stays
  and is sent by a later sync.
- An update that keeps failing is given up after at least 5 tries and 48 hours. The cost: until then it holds up the
  updates behind it. They stay saved, and each sync says so. Being offline doesn't count as a try.
- What is refused or given up goes to `jobs\sheet_refused.jsonl` with the time and the reason, and the message names
  that file. The job list is not kept there: the next sync sends a new one.
- A half-written line in the outbox (a run that was killed) no longer stops `jobstatus`, `done`, `skip` or a sync. It
  moves to the same file and the other updates go. A damaged `jobs\sheet.json` counts as "not connected" and is named.
- Your files: the outbox keeps its format, and `sheet_refused.jsonl` appears only when something lands in it.
  Applications lost before this version are still in `jobs\applied.csv`; `python -m resume_tools sheet connect <web app
  URL>` uploads all of them again.
- Uploading an application again finds its row by Job ID, so there is no double row. Two limits: a row that was created
  only halfway doesn't get its notes, status or follow-up date filled in later, and a repeated status update can add
  its note twice if only its last write had failed.

**v9.40: a malformed tailoring reply no longer stops the night run**
- When Claude's reply has the wrong shape, or a step crashes halfway, the job keeps its checked fast resume and the
  run goes on to the next job. Before, one such reply ended the night run (or autopilot): the other jobs weren't
  tailored, no interview guides were written, and the first job was left without a finished resume.
- A reply whose resume edits can't be read is not used, so that job gets the fast resume, not a custom one. No extra
  Claude call is made. Wrong shapes that only affect your notes are repaired.
- Ctrl+C still stops the run, and the unchecked draft is taken out of the job's `.tex` first.
- Your files in `data\` and `jobs\`: nothing to convert. A job that an earlier crash left without its resume step is
  rebuilt by the normal night run once it is parked, or when you open it.

**v9.39: only software jobs, with the real company name**
- A title with only "Engineer" in it no longer counts as software. "Aerodynamics Engineer", "Quality Engineer I" or
  "Propulsion Engineer" stay off your list. Titles such as "Systems Engineer" or "Platform Engineer" stay on it unless
  they also name hardware. A few odd software titles can be missed; `/apply <link>` always works.
- LinkedIn job alerts show the real company. Most of them had a piece of the email's HTML in its place, so doubles
  weren't noticed and company limits didn't work.
- "Why this one" gives the date a job was posted. "Posted in the last few hours" was still shown weeks later.
- The local model's description of you no longer says that you lack AWS, Spark and Kafka.
- Your files: the next `kitpilot` or hourly check takes the wrong jobs off `jobs\queue.csv` and lists them. Jobs you
  added yourself and the job you're on stay. Alerts in `jobs\alert_listings.json` are repaired when they are read.

**v9.38: startup discovery tries again after a bad connection**
- A startup is crossed off the weekly discovery list only when the job board sites really answered. Before, one run
  while offline (or with a site busy) crossed off every company it looked at, for good.
- When 20 companies in a row get no answer from any site, the run stops asking. When fewer than half answered, the
  next try is in about a day instead of a week.
- Your files: `jobs\ats_boards_learned.tsv` keeps every board it has. `jobs\discover_state.json` is converted by the
  first run. The next weekly runs look again at companies that were crossed off before (at most 150 per run), so a few
  new boards may appear.

**v9.37: "2000 users" is checked like any other number**
- A made-up number between 2000 and 2099 on a resume or cover letter is now an error. A year the bank doesn't have
  passes only in a date, directly after a month or season ("May 2027", "Fall 2026"). A letter may also repeat a year
  from the posting.
- "Spring 2026" or "spring semester" is no longer reported as the Spring framework, so a form answer such as
  "I can start in spring 2027." passes. "Spring Boot" and a bare "spring" are still reported.
- A cover letter written in a Claude session is now refused when it names a tool that neither the bank nor the posting
  has, as drafted letters already were.
- Your files: nothing changes by itself. A base or archetype resume in `data\` with a year that isn't after a month or
  season, and is nowhere in the bank or the base resumes, now fails its check.
- Once, after `agentupdate`: run `python -m resume_tools check <file>` for each base and archetype resume in `data\`.
  If one fails on a year, add the fact to the bank or correct the resume.

**v9.36: a data update is checked before it touches your files**
- `importdata` now tries the `resume_update_*.zip` on a test copy of `data\` first. If a resume that passes today
  would fail with it, or a new resume in it fails, nothing is installed and you see which one and why.
- A resume that already fails today only gets a warning. On a PC without pdflatex every resume fails both times, so
  updates still install there, except one that adds a new resume.
- A resume that doesn't compile now counts as a failure. Before, it could show PASS.
- A damaged zip changes nothing. If a file is open in another program, the files already replaced are put back; close
  it and run `importdata` again.
- A refused zip is no longer called installed. `agentupdate` says once per run that it was refused and does not try it
  again; `importdata` does.
- Two installs in the same minute keep two backups.
- Your files: nothing in `data\` or `jobs\` changes on update, and old backups under `data\archive\` stay. A zip that
  failed under the old version is still recorded as installed; run `python -m resume_tools importdata <zip>` to try it
  again.

**v9.35: everyday words no longer count as skills**
- "Go above and beyond", "react quickly", "the rest of the team" and "Spring 2027" in a posting no longer count as Go,
  React, REST and Spring. The same goes for Swift, Spark, Rust and Rails. They count only when written the way the tool
  is ("Go", "REST", "React") where the sentence points to the tool; "Golang" always counts.
- When it's unsure it doesn't count the word: a missed skill only leaves a skills line in its old order, a false one
  puts the wrong skill first.
- Your files: `data\` doesn't change. Resumes, `notes.md` and `keywords.json` already in `resumes\` stay as they are;
  only resumes built from now on use the new rule. Fewer jobs may be sent to a Claude tailoring.

**v9.34: the Sheet's inbox check reads every email once, oldest first**
- With more than 150 matching emails waiting, the hourly check read the newest 150 again every time and never reached
  the older ones. Now it starts with the oldest and each check goes on where the last one stopped, also after Gmail's
  quota or Google's time limit ends it. The cost: after a long break the newest email waits about one hour per 150
  emails of backlog.
- An older assessment email no longer sets a rejected application back to "Online Assessment", and a rejection that is
  read again adds no second note.
- An email Gmail can't hand over gets a row in Inbox Review, "(this email could not be read)"; look for it in Gmail
  yourself. Before, it was skipped without a word.
- Two checks no longer run at once. While the hourly check runs, a status change from the PC may have to wait; it is
  kept and sent later.
- `checkinbox --days N` reads that whole window again, oldest first and also at most 150 emails.
- Your files: nothing in `data\` or `jobs\` changes. Rows and notes already in the Sheet stay, repeated notes too. A
  Sheet that is stuck today works through its backlog in the hours after the update.
- Once, after `agentupdate`: run `updatesheet`, then **setupInbox** in the editor that opens.

**v9.33: the autofill server only answers its own userscript**
- The local server that fills forms now refuses requests addressed to any name but `127.0.0.1` or `localhost`, and
  won't hand the userscript (it holds your secret token) to a page that tries to load it as a script, frame or worker.
- Its status address no longer names the job you're on.
- A malformed or oversized (over 16 MB) request gets an error answer instead of a dropped connection.
- Your files: nothing changes. The token stays the same, so the installed userscript keeps working without a reinstall.

**v9.32: only California places count as California**
- `findjobs` no longer ranks "Newark, NJ" or "Oakland, MI" as Bay Area, or "Pasadena, TX" or "Vancouver, BC, CA" as
  California. It no longer drops Bay Area jobs written like "US-CA-Santa Clara".
- A city with nothing after it ("Newark") still counts. A posting with several places gets the score of its best one.
- Jobs already in `jobs\queue.csv` keep their score and are not removed. Look through your list once for
  out-of-state rows and `/skip` them. Jobs that were dropped before, if still open and recent, can show up in your
  next `/findjobs`.

**v9.31: the job sweep loses no postings**
- A company board, career site or VC board that doesn't answer (busy, blocked, down, or cut off by the time limit) is
  read again by the next sweep from where it was left, up to 30 days back. Before, the sweep moved on and those
  postings were never seen. Boards that were missed are read first. A closed board is not retried.
- Postings whose links differ only in the job number after "?" (Netflix, many company pages) are all kept. Before,
  only one survived.
- Titles with "Internal" are no longer dropped as internships.
- Your files: `jobs\sweep_late.json` appears after the next sweep; the others keep their format. Postings missed
  earlier don't come back by themselves. To look for them once, run `jobsweep --days 14` (add `--minutes 20` if it
  says it stopped at the time limit).

**v9.30: interview times and deadlines are read right**
- Times in ET, CT or MT are converted to Pacific (Arizona's "MST" is read an hour early for part of the year). A time
  in UTC, GMT, BST, CET or IST is left unset for an interview; for an assessment, its deadline becomes 9am the day
  before, marked as a guess.
- Deadlines: "p.m.", "by 1/8" in next year, and sentences such as "we reply within 24 hours" no longer mislead it.
  When an email states several deadlines, the earliest is used.
- A later email that moves an interview or extends a deadline ("rescheduled", "new time", "extended", ...) updates the
  calendar and restarts the reminders. Another time with no such word is shown next to the old one for you to check.
- `jobs\interviews.json` gets two new optional fields; nothing is converted. **Times already stored wrong stay wrong:**
  run `interviews`, compare each with its email, and fix one with `interview set <n> --when "..."` (for an assessment,
  `--deadline "..."`). A rescheduling email still on the Replies tab may also move a time on the next hourly check,
  including one you had set by hand, so look once more after that.

**v9.28: a typo in your settings or company rules is reported**
- A misspelled setting in `config.toml` ("autofil") or a value of the wrong type now shows one `resume-agent:` message.
  The default is used; a misspelling is never applied as a guess.
- In `data\company_rules.md`, `Block:`, `*` bullets and `Max:` now work. A line with an unreadable date or number, or a
  `cap`/`limit` without a `max`, blocks that company until you fix it, instead of crashing the command.
- Your own `cap` or `limit` now really replaces the shipped one for that company.
- Your files are not rewritten. Run `jobstatus` once and fix any line it names.

**v9.27: reply drafts only offer times you're really free**
- Interviews already in your calendar (`jobs\interviews.json`) and January 1, July 4, Thanksgiving and December 25 are
  no longer offered.
- `availability` accepts `Mon-Fri 1pm-5pm`, full day names, `weekdays`, `daily` and comma lists. An entry that can't be
  read is named under the draft instead of being dropped without a word or crashing `replies`.
- With no free time to offer, the draft asks the recruiter which times work.

**v9.26: cold emails go to the right company and a correctly spelled name**
- `outreach` takes a domain from a posting only when it is the company's whole name (or a usual variant such as
  `withpersona.com`). Before, Meta could get `metabase.com` and Box `dropbox.com`; now those are marked as a guess.
- Accents, titles, degrees, hyphenated names and particles are handled: "Dr. José Álvarez, PhD" gives `jose.alvarez`.
  A name that can't be written in a-z gives no address, so use the LinkedIn note. Write names as "First Last":
  everything after a comma is dropped.
- Drafts and contacts saved earlier keep their old address; check an unsent one before you send it.

**v9.25: resume bullets stay under their own job**

- A tailoring plan can no longer put one job's or project's bullet under another, print a bullet twice, or name an
  entry that isn't on the resume without it being reported. The report goes back to Claude in the fix request, so
  some tailoring runs may need one more fix request.
- Resumes already made and your files in `data\` and `jobs\` don't change.

**v9.24: Web research no longer sees your bank or resume, and a failed call is never saved**
- Prep guides now take two Claude calls. The first (Sonnet) searches the web and is given only the company, role,
  round, and assessment platform. The second (Opus) has your bank, stories, resume, the posting, and the employer's
  email, and no web access. Before, one call had both, so text hidden in a page or an email could have asked it to
  send your data somewhere. One thing is left: Claude Code itself tells every call your Claude account's email
  address, and has no documented setting to turn that off. The sections and sources of the guide are the same; the
  cost is one extra Sonnet call.
- When Claude returns an error or nothing, coaching commands (`referral`, `thankyou`, `outreach`, `negotiate`, reply
  drafts, and so on) try once more, then stop and say so. A timeout stops at once. Before, the error text was saved
  as if it were the result.
- If `stories` fails, your previous story bank is put back.
- One new generated file, `jobs\research_system.md`, with nothing personal in it. Guides you already have stay. Worth
  a quick look once: search your old `referral.md` files and `data\story_bank.md` for "API Error" or "[timed out]",
  and run `referral` or `stories` again where you find it.

**v9.35: A link that now goes to a job list counts as closed**
- Some boards don't say a job is gone: they send its link to the company's job list, a search page or the front page.
  When the job's ID is also gone from the address, the night job, `kitpilot` and `autopilot` now skip it as closed.
  Other redirects (a new title in the address, a sign-in page) are left alone. `check_open = false` turns the whole
  check off.
- Your `data\` and `jobs\` files are unchanged. Queued jobs get the new check the next time it runs for them.

**v9.23: The posting scan stops skipping jobs that fit**
- Years are only a warning when a bachelor's degree is offered instead ("bachelor's or 4+ years"). They still skip
  the job when the degree option asks for its own years ("or a BS plus 3 years").
- No longer counted as a requirement: a maximum ("up to 2 years"), the length of a degree ("4 year degree"), a
  teammate's experience ("the team averages 8 years", "a mentor with", "a manager with"), and time at the company
  ("after 2 years of working here").
- "No security clearance required" and "PhD not required" add no flag. A clearance held by users, customers, or
  clients is only a warning.
- Nothing in `data\` or `jobs\` changes. Jobs skipped earlier stay skipped; `jobs\history.jsonl` lists them with
  the reason "auto-screen".

**v9.22: Dropdowns never pick a neighbouring or opposite answer**
- Autofill no longer picks the option that shares the most words with your saved answer. That could choose "I am a
  protected veteran" for "I am not a protected veteran", or another campus of your university.
- A few more dropdowns will be outlined in yellow. Add the form's exact wording to `application_answers.md` and they
  fill. Nothing in `data\` or `jobs\` changes.

**v9.21: Two runs at once lose nothing**
- The night job, autopilot and a command you type can now run at the same time. Changes to the job list, the applied
  list and the other files in `jobs\` take turns through one lock file, `jobs\.lock`, held only for the save itself. If
  it can't be had within 20 seconds, the command stops, changes nothing and names the file.
- Files are written to a temporary file and then swapped in, so a crash or a closed window can't leave half a file. A
  damaged `job.json` is now named in a warning and left alone instead of crashing the command.
- Google Sheet: changes made while a sync is sending are no longer lost, only one run sends at a time, and a sync that
  dies halfway is picked up by the next one.
- The night job checks again, before it tailors or parks a job, that you haven't opened it.
- Links that name the job in `pid=`, `job=`, `req=`, `jobid=`, `reqid=` or `requisitionid=` are no longer treated as
  one job. Jobs already stored keep their ids.
- A sign-in page is no longer read as a job posting, and "when applications are closed" in an FAQ no longer marks a
  posting as closed.

**v9.20: Letters, answers and statuses hit the right company**
- A cover letter has to name the company in full ("the" no longer passes for The Trade Desk, or "metadata" for Meta).
  A legal ending such as Inc or Labs can be left off only if the posting leaves it off. Naming another company from
  your job or applied list is an error unless the posting or your bank names it.
- Drafted answers: a number or common tool that only the posting has can't appear in a sentence about your own work
  ("I", "my", "we"). A year has to be in your bank, a base resume, or the posting.
- Resume check: skills match as whole words ("R" and "Java" no longer pass inside other words), and every title,
  employer, and date under Experience and Education must match a base resume. Kubernetes and Terraform joined the
  common-tools list.
- Statuses: `sheet update`, `track`, `inbox --resolve`, the inbox scan, and the Sheet itself match a company by its
  whole name. When several applications match, nothing changes and you get their ids to pick from. An email that
  thanks you for applying and also reads like a rejection goes to Inbox Review, and "unable to extend you an offer"
  is no longer read as an offer.
- `done --company X` while another company's job is open records nothing and says how to record each.
- Run `updatesheet` once after `agentupdate`: the Sheet's script changed. Your `data\` and `jobs\` files are
  unchanged. A resume tailored earlier can fail a re-check if it words a skill or heading differently from your bank
  and base resumes.

**v9.13: Qwen4 as the local model, and fail-safes around it**
- The local model is now Qwen4-35B-A3B (UD-IQ4_XS) on llama.cpp b13042, with Qwen3.5-9B as the fallback. The old
  setting pointed at Gemma 4 12B, which was deleted, so screening and inbox sorting had silently stopped. `agentupdate`
  re-detects once and prints what it picked. Tested on 40 real postings: Qwen4 got 1 of 160 requirement flags wrong,
  the 9B got 20 (it mixed up "no visa sponsorship" with "US citizenship required" and invented MS requirements).
- Detection: picks the newest llama.cpp build, counts a split model only when every part is present, and ignores
  Maneframe's bundled copies. Each model family gets the llama-server flags it needs.
- Fail-safes: the smaller model is used when Windows has less than 4 GB of RAM free, or when the big one won't load;
  `findjobs` and `checkinbox` carry on without the local model if neither loads or it stops answering (they used to
  crash). Bad JSON is retried once; out-of-range answers are clamped; an email status outside the list is never acted
  on. A port held by another program's server moves to the next free port.
- Inbox: the local model no longer changes an application that already has an offer or was accepted, rejected, or
  withdrawn. In the test, Qwen4 read IBM's withdrawal confirmation as a rejection; that now goes to you instead.
- Fit scores record which model made them; scores from before 9.13 are redone as time allows. `localllm use` keeps
  the old scores as `fit_cache.previous.json` instead of deleting them. `localllm status` and `test` say more.
- New: `tools\llm_eval.py` compares models on your own postings and emails (data stays in `jobs\eval\`).

**v9.11: Workday postings that answer 429**
- Some Workday sites (BMO, Exelixis) refuse a cold API call with `429 Too Many Requests`. The fetcher now loads the
  job page first, waits (it honors Retry-After, capped at 20 seconds), and retries the API twice the way a browser
  would, with the page's cookies and Referer. If the API still refuses, it reads the posting from the page's own
  JobPosting data. Other errors are not retried, and a job still blocked after that falls back to reading it in Chrome.

**v9.10: the night job keeps its own trace**
- `prep` now writes `jobs\prep_trace.log` itself, line by line: a dated header for each run, each step and job as it
  starts, and how the run ended (finished, or stopped by a console close, sign-out, shutdown, or Ctrl+C). The
  scheduled task's `jobs\prep.log` comes through PowerShell, so a killed run (exit code 3221225786, `0xC000013A`)
  used to leave nothing behind. A stopped run also releases the job it was holding.

**v9.9: readable `jobusage`**
- Long stage names ("referral / interview / strategy") no longer run into the model column, the table ends with a
  total row, and with no applications in the window it says so and suggests `jobusage --days 14` instead of leaving
  the per-application line out silently.

**v9.8: company names match by whole words**
- "Same company" checks (already applied here, company limits, `/track`, referral contacts) now match a shorter name
  only by whole words of the longer one: "Amazon" still matches "Amazon Web Services", but "Meta" no longer matches
  "Metabase", and a word like "data" in a `/track` note no longer matches Databricks. Checked against your current
  company rules and applications: nothing there changes. 160 tests now.

**v9.7: a test suite, CI, and three fixes it found**
- 148 pytest tests on synthetic data (`tests\`), run by GitHub Actions on every push: Ubuntu with pdflatex (real
  compiles) and Windows. Nothing changes in how you use the agent; `pip install -r requirements-dev.txt` and
  `python -m pytest` if you want to run them yourself.
- Fixed: postings fetched as HTML (Greenhouse, Workday, Oracle, SmartRecruiters, Lever lists, and plain pages) glued a
  list's last item to the heading after it ("...projectsPreferred qualifications"). That hid keywords and could put a
  "Preferred" section under the required one, so a preferred "3+ years" was screened as skip-worthy. Block elements
  now break on both sides, table cells keep a space, and legal boilerplate is trimmed paragraph by paragraph as
  intended.
- Fixed: `park` either crashed or bumped every job in the list (reversing its order) when the parked job was already
  in the list. Now only the parked job moves to the top.

**v9.6: agentupdate installs chat updates for you**
- When a Claude chat changes your bank or resumes, download its `resume_update_*.zip` to Downloads and run
  `agentupdate`. It now runs `importdata --if-new`: it installs the newest zip once (backing up what it replaces and
  re-checking every resume) and skips a zip it has already installed (recorded in `jobs\imported_updates.json`).
- C++, HTML, CSS, and Bash are now forbidden terms (not resume skills for you); C stays.

**v9.5: two new resume checks**
- Words that run together when an ATS parses the PDF (a line packed so tight its spaces vanish at default parser
  spacing) are now an error, not a hidden low-priority warning. It caught two lines on the data base resume.
- A Technical Skills line that wraps and leaves one or two words alone on the next line is now an error.

**v9.4: pgvector, RAG, and stored procedures are true now**
- `pgvector`, `RAG`, and `Stored Procedures` are no longer forbidden terms (GC Wrapped and GoFundMe made them true).
  `agentupdate` removes them from your `config.toml` automatically.
- New `importdata`: when a Claude chat updates your bank or resumes, it hands you a `resume_update_*.zip` (personal
  files never go through the public repo). `python -m resume_tools importdata` installs the newest one from
  Downloads into `data\`, saves the replaced files under `data\archive\before_<date>\`, and re-checks all 7
  base and archetype resumes.

**v9.3: the repo is public**
- `tools\go_public.ps1` (run once) replaced the GitHub repo with a public one that has a single clean commit,
  authored with your GitHub noreply email. The old history stays on this PC only (branch `old-private-history`).
- Your email, GPA, and work-authorization answers were taken out of the code and playbooks; the agent reads them
  from `data\application_answers.md` instead (nothing changes in how forms are filled).
- New commit hook plus `python -m resume_tools publiccheck` keep personal details out of every future commit.

**v9.2: interviews and online assessments** (and: the agent moves to a private GitHub repo; `agentupdate`)
- Automatic: when the hourly inbox check files an email as Online Assessment, Recruiter Screen, Technical, or Final
  (or you set that status in the Sheet), it goes on a calendar (`interviews`) with the OA platform, deadline, or
  interview time read from the email. Within the hour, one Claude call (Sonnet) researches the company on the web,
  knowing only the company, role, round, and platform; a second (Opus, no web access) writes a prep guide from those
  notes and your bank into the job's folder, and your phone gets a ping. The guide covers: how the company hires new
  grads, this round's format (for OAs: platform, question count, time, scoring, proctoring), what people report being asked (Glassdoor,
  LeetCode Discuss, Reddit, Blind, company pages; each fact with its source and how often it comes up), advice from
  people who did it, your intro / "why us" / answers from your story bank, weak spots, a day-by-day practice plan
  to the date, a day-of checklist, and questions to ask. It uses formats and patterns, never leaked test content.
- Reminders to your phone: OAs 48h and 24h before the deadline; interviews 24h and 1h before; then a debrief nudge.
- `debrief <Company>` after each round: a short form opens (who, what they asked, what was hard); saved to your
  question log, used by the next round's guide, and turned into thank-you note drafts.
- `mock [Company] --type coding|behavioral|system|recruiter`: a live mock with Claude as that company's interviewer,
  built from the guide, your story bank, and past debriefs; it keeps time, doesn't hand you solutions, and scores
  you at the end (saved next to the guide). Type "done" to get scored, then /exit.
- `mock <Company> --type oa`: a timed online-assessment simulation in the style of that company's reported
  assessment (2-4 problems, 70 minutes by default, no hints). Problems appear as problem_N.md; you write
  solution_N.py; at the end Claude writes hidden tests, runs them, and scores you (`oa_language`, default Python).
- `mock <Company> --type project`: a deep-dive on your own projects (GoFundMe, GC Wrapped, Maneframe): why each
  choice, how it works under the hood, how each number was measured, what you'd change. Anything you say that isn't
  in your experience bank is listed in the feedback so you can check it. Guides for technical rounds now schedule
  both this and a coding mock; OA guides schedule `--type oa`.
- `practice`: two LeetCode problems a day by pattern (151-problem list), spaced review of the ones you missed, and
  your upcoming interviews' patterns first. `practice done 1 --mins 25 [--hint | --failed]`. Today's two also go to
  your phone each morning (`practice_push`).
- Also: `interviews --open <n>`, `interview set <n> --when "Dec 3 2pm"` (times the email didn't state),
  `interview add <Company> --stage ...`, `questions`, `interviewprep <Company>` (a guide on demand).

**v9.1: Handshake as a job source**
- `handshake` opens your Handshake searches. The userscript (1.3) saves each job card you see and, for each job you
  click, the full description and the Berkeley alumni Handshake lists at that employer. Nothing is crawled: it only
  reads pages you open, and it never saves, applies, or messages on Handshake. Jobs you browse on Handshake while the
  agent isn't running are kept in Tampermonkey and handed over the next time kitpilot or `handshake` runs.
- Saved Handshake jobs are scored with everything else (hourly check, night job). With a saved description they lose
  no points and never ask you to paste; when kitpilot reaches one without a description, it opens the page and the
  userscript reads it for you.
- kitpilot and `referral` name the Berkeley alumni at the company (from Handshake), so the referral ask goes to a
  real person.
- Why not Handshake's alert emails? They go to your berkeley.edu address, which the Sheet's inbox check can't read.
- After updating: run `autofillinstall` once and accept the update (the userscript now also runs on Handshake).

**v9.0: apply fast, reply fast**
- Hourly check (`jobfresh`, scheduled by `setup.ps1`): sweeps company boards every 3 hours; a strong match posted in
  the last day (score >= `fresh_min_score`, passes the fit gate) jumps to the front of the job list, its fast resume
  is built right away, and your phone gets a ping with the link. kitpilot lists them first.
- Phone alerts through the free ntfy app (`pushsetup`). Alerts carry only a company, a role, and a short reason.
- Recruiter replies: the Sheet's script now checks the inbox every hour; emails about a screen, an interview, an OA,
  or an offer go to a Replies tab and ping your phone; the PC drafts the reply (`replies`). You send it.
  Run `updatesheet` and then setupInbox once (new permission for the alerts).
- LinkedIn connections: `contact import Connections.csv` (your own data export: LinkedIn > Settings & Privacy > Data
  privacy > Get a copy of your data > Connections). kitpilot and referral drafts then know who you know at each
  company; `contact matches` lists them for your whole job list.
- Fit gate: auto-picked jobs need a local fit of at least `min_fit` (5), and every job in the list carries a "why
  this one" line that kitpilot shows when it opens.
- Apply lag: each application records how many days after posting you applied; `jobstats` shows response rates by
  that lag, so you can see whether applying early pays off for you.
- `stories`: an interview story bank (STAR stories mapped to common behavioral questions) built from the experience
  bank only; gaps are marked [ask Ryan: ...]. Interview briefs and reply drafts use it. Technical-stage briefs now
  end with a 5-day practice plan.
- Workday autofill (beta), userscript 1.2: "Select One" dropdowns, text fields, the resume upload, step by step.
  It never fills a sign-in or create-account page.
- Startup discovery (`discover`, weekly in the hourly check): hiring YC companies in California get their
  Greenhouse / Ashby / Lever boards found and swept.
- Reposts: a role first seen 45+ days ago loses 1.5 points and is flagged "listed for N+ days (repost or
  evergreen?)". Job-developer / placement-specialist titles are filtered out.

**v8.9: outreach, your voice, first-in-line, and more sources**
- `outreach`: cold emails to hiring managers in the format that works (common ground, proof with a number, a
  15-minute ask with a time window), a follow-up, a LinkedIn fallback, and likely addresses. Referral drafts now
  include a manager email. Managers are tracked in `contact`.
- Writing style: `writingstyle` learns your voice from text you wrote; edits you make to drafted answers before
  submitting are saved automatically and refresh the style overnight. All drafts follow it.
- Priority: every 4 hours (and nightly) fresh postings from top-choice companies jump to the front of the job list;
  kitpilot announces them. Big-tech new-grad reqs fill fast, so day one matters.
- Job-alert emails: the Sheet's daily check copies job links from LinkedIn, Handshake, Berkeley lists, and similar
  alerts into a Job Alerts tab; the night job adds them to the job sources (a link that needs a login is pasted at
  apply time; a role also on a company board uses the direct link). Run `updatesheet` once.
- Interview briefs write themselves when the inbox sees an interview stage; Technical and Final rounds include web
  research on the company with sources (`interviewprep --research` by hand).
- `githubreview`: public course projects, pins, missing descriptions / topics / READMEs; `--write` drafts README tops.
- Tailoring keeps "why it mattered" context from the bank in bullets; the recruiter review checks for it.
- Gmail: both inboxes star application emails (ATS senders and application subjects), mark them important, and
  leave them unread. The filter's search is in `google\gmail_star_filter.txt` if you want to edit it.
- More postings: speedyapply's 2027 SWE and AI/ML new-grad lists are now job sources (about 100 more fitting roles
  on the first run). Level II/III titles are filtered out.
- Your GoFundMe title is now "Data & Analytics Intern, Data Platform" (May 2026 - Aug 2026) everywhere, matching
  LinkedIn. Your data files are updated automatically the first time kitpilot or the night job runs.
- Userscript 1.1 (auto-updates from the agent while kitpilot runs).

**v8.8: forms fill themselves**
- Autofill (`resume_tools/autofill.py` + a Tampermonkey userscript): Greenhouse, Lever, and Ashby forms fill in your
  own browser: text fields, dropdowns, radio and yes/no buttons, searchable dropdowns (school, degree), the resume
  and cover letter files, consent boxes, and written questions (drafts, or one writer call). Unfilled fields are
  outlined. No Claude for ordinary fields.
- kitpilot watches for the page's confirmation and records the application by itself, then opens the next job: you
  only review and click Submit.
- `unsupported_forms` ("kit" or "claude") for sites autofill doesn't handle. New `autofill install|serve`,
  `autofillinstall`.

**v8.7: referrals, freshness, reuse, and interview practice**
- Referral pipeline: `contact` tracker (no Claude); kitpilot shows who you know at the company; `referral`
  addresses messages to them; the night job drafts referral messages for every big-tech job it custom-tailors
  (`auto_referral`); `followups` nudges asks with no reply after 5 days. (Ashby's data, via Huntr: a referred
  application reaches an interview at about 40% vs about 3% cold.)
- Freshness: postings under 2 days old rank higher (Wellfound's data: day-one applications do best).
- Token savings: a custom resume made for a near-identical posting (same base, 80%+ the same skills asked) is reused
  when it passes every check here, with no Claude call (`reuse_custom`, `reuse_min_overlap`).
- Night job summary shown once when kitpilot starts; `daily_goal` (default 15) shows today's count.
- New: `linkedinprofile` (one call), `mockinterview` (interactive skill), `packet <Company>`.
- Resume check: warns when most bullets have no number.

**v8.6: more jobs, fewer wasted applications, the rest of the search**
- `sweep` / `jobsweep`: company job boards (Greenhouse, Ashby, Lever), big-company career sites (Amazon, Workday,
  Eightfold, AMD, Uber, Google), and VC portfolio boards, merged into every refill; runs nightly. Board list and
  portal code adapted from alecswang/please-hire-me (MIT); boards seen on the GitHub lists are learned automatically.
- Skipped before any work: closed postings, company limits (new rolling `limit:` rules; known limits shipped),
  companies where you're mid-interview, postings closed to new grads.
- AI-trap protection: canary and no-AI-policy detection; Claude doesn't write answers for those postings; written
  answers are checked for tool-speak and planted words.
- Posted pay range in the kit.
- New commands (no Claude): `followups`, `jobweek` (digest), `skillgaps`. New (one call each): `thankyou`,
  `negotiate`.
- Ideas also borrowed from career-ops (follow-up cadence, liveness checks, negotiation) and ai-job-search
  (drafter/reviewer separation, already how custom tailoring works).

**v8.5: reasoning where it counts, code for the rest**
- Custom tailoring is now a few one-shot calls (`resume_tools/tailor.py`): plan, PC checks, targeted fixes, one
  review call. Estimated 60-100k tokens per custom resume instead of a long agentic session; confirm with
  `jobusage`. Big tech defaults to Opus (`custom_model`), gap upgrades to Sonnet (`gap_model`).
- Fast tier swaps up to 3 bullets for the bank's approved variants that match the posting better
  (`resume_tools/texedit.py`), each kept only if the page still passes every check. No Claude.
- New check: common tools you don't have (AWS, Kafka, TypeScript...) can't appear anywhere on a resume.
- Inbox tracking moved into the Sheet's script (Gmail read-only, daily, in Google's cloud) + the local model;
  `checkinbox` and `track` no longer use Claude. New `inbox` command; `updatesheet` pushes the script.
- New: `referral`, `interviewprep`, `jobstrategy` (one call each).
- Night job: up to `night_custom` (default 10) custom resumes per night; written answers use Sonnet.
- `jobusage` shows the new stages.

**v8.4: written answers and cover letters**
- `resume_tools/writer.py`: one Claude call per job (Sonnet, no tools, fixed system prompt with the bank) writes the
  form's written questions and, when there's a field for it, the cover letter. Checked on your PC (numbers, Do not
  claim, cliches, length), one automatic retry.
- kitpilot: drafts are written before the kit opens; new keys **w** (answer the copied question) and **v** (cover
  letter). autopilot: drafts are written before Claude opens the form, and the form session runs
  `write` for questions it finds instead of writing them in the browser session.
- Night job writes drafts for ready jobs. New `python -m resume_tools write`. `jobusage` shows the new stage
  ("answers + cover letters").

**v8.3: no custom limits, a fuller night job, local answer matching**
- No weekly limit on custom tailoring: every big-tech job and every fast resume missing 3+ of your skills gets
  Claude (`custom_per_week` and `custom_gap_per_week` removed; old values in your config.toml are ignored).
- Night job (`prep`): fast resume and deal-breaker scan for every queued job (no Claude), then Claude tailors up to
  `--count` of the jobs that need custom, best first.
- `APPLY_KIT.md`: each form question known from the job board gets your matching saved answer from
  `application_answers.md`, matched on your PC (no Claude).
- Docs: zero-usage autofill setup (section 6).

**v8.2: screening, gap upgrades, a second job list**
- Deal-breaker scan before tailoring (`resume_tools/screen.py`, no Claude): skips 2+ years / MS-PhD / active
  clearance required; warns on citizenship, graduation or start window, in-office, relocation, enrolled. Used by
  autopilot, kitpilot, and prep; warnings go in `APPLY_KIT.md`. New `python -m resume_tools screen [job]`.
- Fast resumes that miss 3+ of your skills the posting asks for are upgraded to custom. New config:
  `custom_gap_min`, `auto_skip_dealbreakers`.
- Queue: age decay (0.1/day after a week, max 3); old shortlist rows re-scored once; `joblist` shows scores;
  `queue top` and "later" work with the new order.
- Second job list (vanshb03/New-Grad-2027) via `more_job_sources`; roles de-duplicated across lists (titles
  like "New Grad 2027: Software Engineer" match "Software Engineer"; "SambaNova Systems" matches "SambaNova");
  short links are followed to the real application page; titles with "Master's" are filtered out. A list that fails
  to download is skipped instead of stopping the refill.
- Prep reads the posting first (no Claude) so disqualified jobs are skipped before any tailoring.

**v8.1: big tech as the custom tier**
- `custom_companies` in config.toml lists the largest U.S. tech companies (Nvidia, Apple, Google/Alphabet/DeepMind,
  Microsoft, Amazon/AWS, Meta, Broadcom, Tesla, Oracle, Netflix, Salesforce, Cisco, AMD, Adobe, Intel, Qualcomm, IBM,
  Uber, Palantir, ServiceNow). Edit the list any time.
- Custom-tier company matching is now exact (after removing Inc./Corp. and the like), so "Meta" no longer matches
  "Metabase".

**v8: two tiers (built from measured usage)**
- Fast tier: 7 archetype resumes (`data/archetypes/` + the 3 bases) adapted per job on your PC by
  `resume_tools/fast.py` (archetype choice, skills/coursework/bullet ordering, full checks). No Claude.
- Custom tier: Claude tailors on top of the fast draft for top-choice companies (`[tiers]` in config.toml,
  `custom_per_week`), jobs marked with `queue custom <n>`, or `c` at the kitpilot prompt.
- Reviewer back on Sonnet (your sessions all ran on Sonnet; Opus only with `deep`), reading a compact
  `python -m resume_tools packet` instead of the PDF, the whole bank, and the playbook (about 43k tokens per review
  measured before).
- If the usage limit hits, the run continues on the fast tier.
- Overnight prep only prepares custom-tier jobs (fast ones take seconds at apply time); `prep --all` for everything.
- `updateresume` keeps the archetypes in sync with the bases.
- Experience bank: Resume Agent facts now include the two tiers and the measured usage.
- Fixed: reopening a job for custom tailoring broke its saved steps.

**v7: restructured for lower usage**
- `kitpilot`: tailoring, then you fill the form from `APPLY_KIT.md` (no browser session); Enter = submitted.
- Tailoring: Sonnet drafts, Opus reviews once (`recruiter-reviewer-opus`); `deep` = Opus throughout. Overnight
  `prep` uses the same default.
- Job-list refills are local (no Claude): listings, scoring, and local-model screening; auto-picks skip
  PhD/MS/2+ years/clearance flags and weak local fits, at most 2 per company.
- Unreadable postings: copy-and-paste from the browser instead of a browser session.
- `jobusage` / `python -m resume_tools usage`: tokens per stage and per application from Claude Code's session logs.
- `python -m resume_tools bank`: trimmed bank view used by tailoring and the reviewer.
- Experience bank: Resume Agent facts updated to the new design.

**v6.3: reuse, progress, outcomes, and the Resume Agent project**
- Tailoring can start from a similar earlier resume (`resume_tools/similar.py`; `flow resume --no-reuse` to opt out).
- The runner shows progress while tailoring (posting read, tailoring, checking, published) instead of a silent wait.
- Each application records how its resume was made (fresh, reused, +deep), also shown in the Sheet's Resume Base
  column; new `jobstats` command reports response rates by base, mode, source, and cover letter.
- Fixed: `flow start` with a posting file crashed (introduced in v6).
- Experience bank: new "Resume Agent" project entry (facts, tools, bullet variants, interview stories, do-not-claim,
  TODO), skills inventory and synonym map updated.
- Base resumes: Resume Agent added to AI (2 bullets) and SWE (1 bullet); the GoFundMe Terraform bullet reworded on
  all three so its text extracts with spaces in ATS parsers; a few opening verbs varied.

**v6.2: MyGreenhouse autofill**
- On Greenhouse forms with "Autofill with Greenhouse", the agent uses it first, then replaces the attached resume
  with the tailored one and checks every autofilled field against your saved answers.

**v6.1: browser and session limits**
- Screenshot budget (12 per session, `shot_budget` in config.toml) enforced by a hook (`resume_tools/shot_hook.py`).
- Project settings: standard context window instead of 1M, compaction at 150k tokens, helper agents on Sonnet,
  `claude-api` skill blocked.
- Agent sessions (autopilot, prep, findjobs, checkinbox, track) start with `.claude/runner-settings.json`: no
  synced claude.ai skills or plugins, no bundled skills, no prompt suggestions.

**v6: lower usage, same resume strength**
- Tailoring sessions run at the model's default effort (high for `nextjob deep`) and load no extra MCP servers.
- Form sessions run on Sonnet at low effort; `findjobs` and `checkinbox` at low effort; `track` on Haiku at low
  effort with no MCP servers.
- Greenhouse jobs: the form's questions are fetched with the posting (`form_questions.md` in the job folder).
  Tailoring then writes the cover letter and drafts custom answers ("## Draft form answers" in notes.md) on Opus;
  the form session pastes them.
- Procedure split into `guide/job_procedure.md` (job flow, form filling, autopilot), `guide/tailoring.md`
  (resume step), and `guide/cover_letters.md`; the playbook's source list moved to `guide/sources.md`.
- Postings: legal boilerplate removed (pay info kept), 20,000-character cap.
- `findjobs` shows Claude 50 pre-scored candidates instead of 80.
- New runner options: `--tailor-effort`, `--form-effort`.

**v5: fresh session per job**
- `autopilot` / `nextjob` became a runner: unattended tailoring on your default model, then a Sonnet form session
  that closes when you type `done`; the next job starts in a new session.
- The experience bank and resume playbook are no longer preloaded into every message.
- Text-first browsing rules (one field map per form, form_input, screenshots only when needed).
- Short handoffs; details only in notes.md.
- `findjobs` and `checkinbox` moved to Sonnet, `track` to Haiku.

**v4.3: waiting for Submit**
- Autopilot keeps waiting after the handoff (Stop hook) using `wait --until-done`, which costs nothing and ends
  when you type `done` in another window; it checks the tab for a confirmation page every 9 minutes otherwise.

**v4.2: form answers**
- Every new personal answer (including "I'll do it myself") is saved with `answers add` in general wording; no
  guessing personal fields; questions asked in groups of at most 4.

**v4.1: setup and local model**
- `localllm use <file>` to switch the screening model (now Gemma 4 12B).
- Setup: trust check covers parent folders, opens Claude only once, Sheet connect runs from the right folder,
  harmless execution-policy warning hidden.
- `HOW_TO_USE.md` added.

**v4: autonomy**
- `setup.ps1` does everything (installs, Chrome/Edge extension, form questionnaire, local model, Google Sheet via
  clasp, nightly prep, shortcuts, checkup).
- `/nextjob autopilot`, `/prepjob` (overnight), `/checkinbox`, local-model job screening.

