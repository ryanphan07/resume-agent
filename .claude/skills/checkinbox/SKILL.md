---
name: checkinbox
description: Read Ryan's job-search inbox in Chrome (Gmail, read-only) and update application statuses in the Google Sheet - rejections, assessments, interview invites, offers.
argument-hint: "[days back, default 14]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read mcp__claude-in-chrome
---

Read-only on email: never send, reply, archive, delete, label, or click links inside emails.

1. `python -m resume_tools apps` lists the open applications (company, role, status, date applied).
2. In Chrome, open a new tab at
   `https://mail.google.com/mail/u/0/#search/newer_than:<N>d (application OR interview OR assessment OR "next steps" OR offer OR unfortunately OR "moving forward")`
   with N = $ARGUMENTS or 14. Use the account for the email in data/application_answers.md (switch accounts in Gmail if another one
   opens; if not signed in, ask Ryan to sign in in that tab, then continue).
3. Read pages as text (get_page_text / read_page), not screenshots. Read each result that comes from a company in the list (sender domain, company name, or ATS sender such as
   greenhouse, ashby, lever, workday, myworkday). Skip newsletters, job alerts, and plain "we received your
   application" confirmations.
4. Map each to a status and update it:
   - rejection ("unfortunately", "not moving forward", "other candidates") -> Rejected
   - HackerRank / CodeSignal / Karat / take-home / online assessment -> Online Assessment (--next "OA" --date <deadline>)
   - recruiter call / phone screen / "schedule time to chat" -> Recruiter Screen
   - technical / coding interview -> Technical Interview (--round N)
   - onsite / final / "virtual onsite" -> Final Round
   - offer -> Offer
   Command: `python -m resume_tools sheet update "<Company>" --status "<Status>" [--round N] [--next "<what>"] [--date YYYY-MM-DD] --note "<email date>: <one line>"`
   Only move a status forward (never from Technical Interview back to Recruiter Screen) unless it's a rejection.
   If two applications match one company, the command lists their ids: run it again with the id of the role named
   in the email in place of the company; if unclear, note it and skip.
5. Reply with a short table: company | new status | next step and date. List anything that needs Ryan's action
   (scheduling links, assessment deadlines) first, with the deadline.
