---
name: done
description: Ryan clicked Submit - record the current application as applied (job list, applied list, and Google Sheet).
argument-hint: "[notes, e.g. referral from Jane]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *)
---

Run `python -m resume_tools done` (add `--notes "$ARGUMENTS"` if Ryan gave notes).

Report in one or two lines: what was recorded, whether the Google Sheet synced (if not, it's saved locally and
syncs later), any company rule now in effect, and how many jobs are left. If the queue is LOW, offer /findjobs.

If it says there's no job in progress but Ryan says he applied somewhere, record it with
`python -m resume_tools done --company "<Company>" --role "<Role>" [--url "<link>"]`.

If it says the job in progress is for another company, tell Ryan and ask which one he submitted; don't park or
record anything until he answers.

End with: "Type /clear and then /nextjob for the next one." (/clear keeps the next job's context small.)
