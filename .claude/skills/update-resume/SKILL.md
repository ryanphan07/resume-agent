---
name: update-resume
description: Update Ryan's experience bank with new facts (new project, metric, job, skill) and bring all three base resumes in line, or check a base resume he replaced by hand.
argument-hint: "<what changed>"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read Edit AskUserQuestion
---

Ryan's update: $ARGUMENTS

**Reading costs the most here.** The bank is about 100,000 tokens, so never read it whole. Run
`python -m resume_tools bank --outline` once: it lists every heading with its line numbers. Then read only the lines of the
entries that change (`offset` and `limit`), and Grep for a word when you need one fact. Read each `.tex` file once. Don't
render or open a PDF or a picture unless a check fails.

**If he gave new or corrected facts:**
1. Edit `data/experience_bank.md`: put each fact in the right section (Facts / Metrics, Tools, a new bullet
   variant, or remove a TODO / Do-not-claim line it resolves). Keep his wording; don't embellish. Ask if anything
   is ambiguous (for example, whether a number is exact or approximate).
2. For each base (`data/ryan_resume_SWE.tex`, `data/ryan_resume_data.tex`, `data/ryan_resume_AI.tex`): decide
   whether the new facts belong on it (angle: SWE / Data / AI), edit content only (never the preamble), and run
   `python -m resume_tools check data/<file>` until it passes. Apply guide/resume_playbook.md.
3. Archetypes (`data/archetypes/*.tex`: swe_infra, swe_fullstack, swe_security, ai_infra) are variants of the
   bases used by the fast tier. Apply the same change to each one where it fits its focus (keep its ordering and
   emphasis), and run `python -m resume_tools check data/archetypes/<file>` until each passes. A fact that changes
   a shared line (education, GoFundMe, leadership) must change in every file that has that line.
4. List what changed in the bank, on each base, and on each archetype, one line each.

**If he says he replaced or edited a base resume himself** (for example, pasted a new one from Overleaf into
data/): run `python -m resume_tools check data/<file>` on it, carry the same changes into the archetypes built from
that base (step 3 above), explain any errors in plain words, and offer fixes.
Point out anything on it that isn't backed by the bank, and offer to add the missing facts to the bank so tailored
resumes can use them.
