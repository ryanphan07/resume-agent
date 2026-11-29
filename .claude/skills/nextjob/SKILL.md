---
name: nextjob
description: Apply to the next job on Ryan's job list - tailor the resume, write a cover letter if the form allows, and fill the application up to (not including) Submit. Resumes a job left halfway. "autopilot" keeps going job after job.
argument-hint: "[autopilot [N]] [deep] [quick]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read Edit Write WebFetch AskUserQuestion Agent mcp__claude-in-chrome
---

Options from Ryan: $ARGUMENTS ("deep" = top-choice company, rewrite more heavily around the role; "quick" = skip
the recruiter-reviewer pass to save usage; "autopilot" = keep going job after job, see below; a number after
autopilot = stop after that many applications).

Run `python -m resume_tools flow next`.

- QUEUE EMPTY: in autopilot, run /findjobs (follow `.claude/skills/findjobs/SKILL.md`) and run `flow next` again;
  otherwise tell Ryan and offer /findjobs.
- RESUMING: a job was left halfway (or was prepared overnight). Say which job and step, continue from that step.
- Otherwise a new job has started.

Then read `guide/job_procedure.md` and follow it from the printed NEXT STEP through filling the application.
If the queue line says LOW: in autopilot run /findjobs right after the current job's handoff without asking;
otherwise mention that /findjobs will refill the list.

## Runner (when $ARGUMENTS contains "runner")
Only the current job, then stop: see "Runner mode" in guide/job_procedure.md. Skip the QUEUE EMPTY / LOW handling.

## Autopilot (only when $ARGUMENTS contains "autopilot")
Follow the "Autopilot" section of `guide/job_procedure.md`: decide routine questions yourself, skip clear
disqualifiers, and after the handoff wait for Ryan to click Submit, record it with `done`, and start the next job.
