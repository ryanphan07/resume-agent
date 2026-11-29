---
name: skip
description: Skip the current job (not a fit, closed, blocked) or push it to the end of the job list.
argument-hint: "[reason] [later]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *)
---

Arguments: $ARGUMENTS
- If they include "later": `python -m resume_tools skip --later --reason "<reason>"` (moves it to the end of the list).
- Otherwise: `python -m resume_tools skip --reason "<reason or 'not a fit'>"` (removes it for good).

Confirm in one line, and say "Type /nextjob for the next one."
