---
name: findjobs
description: Refill Ryan's job list with new-grad SWE, Data, and AI roles in California that fit his resume and profile.
argument-hint: "[how many to add]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read Write WebFetch
---

1. Run `python -m resume_tools localllm status`. If it says enabled, run
   `python -m resume_tools findjobs --show 50 --screen 25` (the local model reads the top postings first and adds
   fit scores and requirement flags; this takes a few minutes). Otherwise run `python -m resume_tools findjobs --show 50`.
   Candidates come pre-filtered for California, SWE/Data/AI engineering, Bachelor's-level, recent, and not
   applied/queued/skipped, ranked by score.
2. Choose which to add. Target: enough to bring the queue to about 25 (or the number Ryan gave: $ARGUMENTS).
   To judge fit, read only the "Skills Inventory" section of data/experience_bank.md (Grep for
   "## Skills Inventory" with about 20 lines after it), not the whole bank:
   - Strong: backend, platform, infrastructure, data engineering, AI/LLM applications, ML infrastructure or
     inference, new-grad / early-career general SWE. Bay Area first, then the rest of California.
   - Weak or skip: frontend-only, mobile, embedded, robotics, graphics, QA/test, pure data science or research
     scientist roles, defense roles needing clearance, anything senior despite the title filter.
   - Local-model flags ("2+ yrs required", "MS required", "PhD required", "clearance required") and a low fit
     score are hints, not verdicts; drop the job only if the title and company agree.
   - Prefer "no account needed" over "needs an account" when two jobs are otherwise equal.
   - Keep company rules in mind (data/company_rules.md); avoid two near-identical roles at one company.
   - Flags like "US citizenship required" or "applied to this company before": include only if still a good
     fit, and keep the flag.
3. Write `jobs/picks.json` as a JSON list, best first, e.g.
   `[{"n": 4, "base": "AI", "reason": "LLM agents + evals match Maneframe and MCP tools"}]`
   (`n` = the candidate number; `base` = SWE/Data/AI; `reason` = one short line on why it fits).
4. Run `python -m resume_tools findjobs --add jobs/picks.json`.
5. Tell Ryan how many were added, the top 5 (company | role | location), and how many are in the queue now.
