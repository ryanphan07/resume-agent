---
name: apply
description: Apply to one specific job Ryan found (a link or a pasted job description), even if it isn't on the job list - same tailoring and form filling as /nextjob.
argument-hint: "<job link | pasted description> [deep] [quick]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read Edit Write WebFetch AskUserQuestion Agent mcp__claude-in-chrome
---

Ryan wants to apply to: $ARGUMENTS

1. If he pasted a description instead of a link, Write it to `jobs/postings/pasted.md` and use that file as the
   source (ask for the application link too, since the form has to be opened in Chrome).
2. Run `python -m resume_tools flow start "<link or file>"` (add `--url "<link>"` when the source is a file).
   - BUSY: another job is in progress. Ask Ryan (AskUserQuestion): "Park <that job> and come back to it later",
     "Skip <that job>", or "Finish <that job> first". Park: `python -m resume_tools park`. Skip:
     `python -m resume_tools skip --reason "..."`. Finish first: stop here and tell him to run /nextjob.
   - NEED the company and role: read the printed posting text, then re-run with
     `--company "<Company>" --role "<exact role title>"` (and `--location` if you know it).
   - FETCH FAILED: open the link in Chrome, read the posting, and still start the job with --company/--role.
     Then Write the posting to posting.md in the job folder and run `python -m resume_tools flow posting`.
   - ALREADY APPLIED: tell Ryan; only continue with `--force` if he says so.
3. Read `guide/job_procedure.md` and follow it from the printed NEXT STEP through filling the application.
   ("deep" / "quick" in the arguments work as in /nextjob.)
