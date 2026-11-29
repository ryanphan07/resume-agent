# Job procedure (used by /nextjob and /apply)

One job at a time: posting -> tailored resume -> application filled -> Ryan clicks Submit -> /done.
Every step's state lives in files, so if anything stops halfway (closed terminal, crash, usage limit, Ryan
walked away), running /nextjob again picks up at the right step. `python -m resume_tools status` always says
where things stand. Never redo a finished step unless Ryan asks.

`python -m resume_tools flow next` (or `flow start`) prints the job, its folder, rule/duplicate warnings, and
NEXT STEP. Follow the section for that step, then continue to the following steps without stopping.

## Before anything: is this job OK to apply to?
Read the printed lines:
- `ALREADY APPLIED HERE` (same company, different role): fine unless a company rule says otherwise; mention it.
- `COMPANY RULE: BLOCKED` or `CAP REACHED`: ask Ryan with AskUserQuestion whether to skip. If he says skip:
  `python -m resume_tools skip --reason "<rule>"`, then (for /nextjob) start the next job.
- From the posting, note eligibility flags (they don't stop the work, but tell Ryan): requires returning to
  school, start date before June 2027, years of experience required, MS/PhD required, sponsorship wording,
  in-office or relocation requirements, US citizenship or clearance required. If a requirement clearly rules
  Ryan out (PhD required, 3+ years required, clearance required), ask whether to skip.

## Step 1: posting
If the posting wasn't fetched: open the job link in Chrome, read the whole description (expand "show more"),
Write the full text to `<folder>/posting.md`, then `python -m resume_tools flow posting`.

## Step 2: resume (the most important step)
Read guide/tailoring.md and follow it (it's kept separate so the form-filling session doesn't load it).

## Step 3: application (fill everything, never submit)
Read `data/application_answers.md` and `guide/application_playbook.md` (once). Facts for custom questions come
from the tailored resume (`<folder>/*.tex`) and notes.md; if a needed fact isn't there, Grep the bank for it rather
than reading the whole bank. Follow the playbook, including "Token-efficient browsing". In short:
1. Open the job link in Chrome (or the "Apply" page it leads to). If it needs a sign-in or account, ask Ryan
   to sign in in that tab, then continue.
2. Before typing anything, list every field and upload slot. If notes.md has "## Draft form answers", paste those
   answers as written (drafted and checked before this session). Don't write long answers or cover letters
   yourself: collect every written question with no draft and run ONE command, which writes them in a small
   separate call, checks them against the bank, and saves them to notes.md:
   `python -m resume_tools write --question "<q1>" --question "<q2>" [--cover]`
   Add `--cover` only if there's a cover letter field (upload or text) and no cover letter PDF in the folder yet.
   No cover letter field: no letter.
3. Upload `<folder>/Ryan_Phan_Resume_<Company>.pdf` to the resume field (and the cover letter PDF, or paste
   `<folder>/cover_letter.txt` into a text box). Upload the transcript only if required.
4. Fill every field, optional ones included, from data/application_answers.md and the bank. Written questions
   ("Why us?", "Tell us about a project"): the drafts from step 2.
   Personal or policy questions not covered by data/application_answers.md (ZIP code, legal name, demographics,
   salary, NDA or signature fields, "how did you hear", etc.): ask Ryan; never fill these from a guess, even
   when one seems obvious. Then save EVERY answer right away, including "I'll do it myself" and "leave blank":
   `python -m resume_tools answers add "<general question>" "<answer>"`. Word the question generally so it
   matches other companies' forms ("Home ZIP code", not "Rubrik asks for your ZIP"). Before asking, re-read the
   file: a saved answer to the same question in different words counts.
   AskUserQuestion takes at most 4 questions per call and 2-4 options per question (Ryan can always type his
   own); with more than 4 open questions, ask in several calls.
5. Go through every page up to the final review page. Check that every required field is filled and the
   uploads show the right file names. Do NOT click Submit / Apply / Send, and never press Enter in a field.
6. `python -m resume_tools flow filled --cover <uploaded|pasted|not offered>`.

## Step 4: hand off to Ryan
Reply in at most 10 short lines: company | role, base, keyword coverage, eligibility flags, files uploaded,
fields Ryan must handle himself, dealbreaker gaps. Everything else (keyword table, changes, talking points,
questions) is already in notes.md: point to it, don't repeat it. Then: "The application is filled in the browser.
Review it, click Submit, then type done."
If Ryan asks for changes to the resume after it was uploaded: edit, check, `flow publish`, and re-upload it.

## Autopilot (/nextjob autopilot [N])
**Runner mode** ("runner" in the arguments; this is how PowerShell's `autopilot` starts each session): handle only
the current job. The resume is usually already tailored by an unattended session, so you'll typically start at
step 3. After the handoff, wait (below). When the wait prints SUBMITTED, or after you skip this job, end your turn
with one line: the runner closes this session and starts the next job in a fresh one. Don't run `flow next` for
another job and don't run /findjobs in runner mode.

Same steps, fewer interruptions. Ryan is at the computer only to sign in, solve CAPTCHAs, and click Submit.
- Company rule BLOCKED or CAP REACHED: `python -m resume_tools skip --reason "<rule>"` without asking; next job.
- Hard disqualifiers stated as requirements (not "preferred"): PhD or MS required, 2+ years of full-time
  experience required, security clearance required. `skip --reason "<requirement>"` without asking; next job.
  Softer flags (in-office, relocation, start date, citizenship without clearance): keep going, list them in the handoff.
- A posting that can't be read even in Chrome (expired, removed): `skip --reason "posting gone"`; next job.
- Resume facts missing from the bank: don't ask. Use only the bank and put the question in notes.md.
- Form questions not covered by data/application_answers.md or the bank: collect all of them for this form and
  ask Ryan once (AskUserQuestion), then save each answer with
  `python -m resume_tools answers add "<question>" "<answer>"` so it is never asked again.
- Sign-in, account creation, email verification, or CAPTCHA: ask Ryan to do it in that tab, then continue.
- Handoff: the Step 4 format, at most 8 lines. End with: "Review and click Submit in Edge, then type `done` in any PowerShell window and I'll start the next
  job right away (or I'll spot the confirmation page within about 9 minutes). Press Esc to stop autopilot."
- The handoff is NOT your last message. Right after it, in the same turn, start waiting:
  `python -m resume_tools wait --until-done --seconds 540`, with the shell tool's timeout set to 600000 ms.
  This costs nothing while it runs and returns the moment Ryan types `done` in another PowerShell window.
  - SUBMITTED: Ryan recorded it. Don't run done again. Go to step 2 below.
  - STILL WAITING: read the application tab once (URL plus the start of the page text). Submitted if it says
    something like "thank you for applying", "application submitted", "application received", "we've received
    your application", or the URL contains "confirmation" or "thank": run
    `python -m resume_tools done --notes "autopilot: confirmation page seen"`, then step 2. Otherwise wait again.
    If the page shows errors after Ryan clicked Submit (missing field, file too large), fix them and ask him to
    click Submit again.
  After a job is recorded:
  1. (already done above)
  2. If N applications are done this session, or the 5-hour usage limit warning appears, stop with a summary.
  3. If the queue is LOW, run /findjobs (follow its skill) without asking.
  4. `python -m resume_tools flow next` and start the next job.
  After about 1.5 hours with no submission, stop and say: "Still open. Type done after you submit, then autopilot
  to continue." Leave the job current so done records it.
- Never click Submit yourself, even in autopilot.
