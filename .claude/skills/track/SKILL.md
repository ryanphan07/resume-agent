---
name: track
description: Update an application's status in Ryan's Google Sheet - heard back, online assessment, interview round, offer, rejection.
argument-hint: "<Company> <what happened>"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *)
---

Ryan says: $ARGUMENTS

Map it to one status: Applied, Online Assessment, Recruiter Screen, Technical Interview, Final Round, Offer,
Accepted, Rejected, Withdrawn, No Response. Pull out the interview round number, the next step and its date
(YYYY-MM-DD) if he mentioned them, and a short note. Then run:

`python -m resume_tools sheet update "<Company>" --status "<Status>" [--round N] [--next "<next step>"] [--date YYYY-MM-DD] [--note "<note>"]`

Confirm in one line. If the company isn't found, show close matches from `python -m resume_tools status` and ask. If it says several
applications match, ask which one, then run the command again with that id in place of the company.
