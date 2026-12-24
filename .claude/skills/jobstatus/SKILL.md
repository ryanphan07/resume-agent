---
name: jobstatus
description: Show where Ryan's job search stands - the job in progress and its step, the job list, applications, and Google Sheet sync.
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *)
---

Run `python -m resume_tools status` and summarize it in a few lines: the job in progress and its next step (and
that /nextjob continues it), how many jobs are queued (with the next 3), total applications, and the Google Sheet
state. If something is waiting to sync or failed, say what to do. Repeat every "CHECK:" and "Selfcheck:" line as it
is printed: a company he meant to block may not be blocked.
