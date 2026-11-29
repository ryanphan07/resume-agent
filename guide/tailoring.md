# Tailoring the resume (step 2 of a job)

Used by /prepjob and by /nextjob or /apply when a job is at the resume step. CLAUDE.md has the hard rules
and base selection.

## Steps
0. Run `python -m resume_tools bank` (the experience bank minus interview stories and demographics) and read
   `guide/resume_playbook.md` now. They aren't preloaded; read each once and don't re-read them.
1. Read `<folder>/posting.md` fully. Pick the base by the role's core work (CLAUDE.md "Base selection"):
   `python -m resume_tools flow resume --base <SWE|Data|AI>`. If it says the draft already exists, the fast tier
   built it from an archetype (an already-reviewed resume for this kind of role, adapted to the posting): start from
   it. notes.md lists the posting terms you have but it doesn't show: close those first, then polish. If it says REUSED, the draft starts from an earlier
   resume tailored for a similar posting (same base, high skill overlap): treat it as a strong first draft, but
   still do every step below for THIS posting (keyword analysis, order, wording, checks, recruiter review). It
   usually needs fewer edits; it never skips a step. If the earlier company's emphasis clearly doesn't fit, restart
   with `flow resume --base <...> --fresh --no-reuse`.
2. Analyze: the posting's top 10-15 keywords and phrases (required skills, preferred skills, repeated terms).
   Sort into (a) already on the resume, (b) true for Ryan per the bank but not on the resume, (c) Ryan lacks.
   Decide the one theme the first GoFundMe bullet must carry for this role.
3. Edit the draft .tex in place (Edit tool, content only). Apply guide/resume_playbook.md:
   - Work in group (b) keywords with the posting's exact wording, only via the bank's Synonym Map.
   - Must-have keywords Ryan has go in Technical Skills (first on their line) AND, where true, in a bullet.
   - Most relevant bullets first in each entry; swap in stronger bank variants; vary opening verbs.
   - Coursework: 4-6 courses matching the posting. Mindbloom: 1 bullet unless frontend/full-stack/React/CI-CD.
   - Never add group (c) keywords anywhere.
4. `python -m resume_tools check --keywords "<comma-separated group a+b keywords>"`. Fix every ERROR; fix
   warnings unless doing so weakens content ("(low priority)" ones can stay). Repeat until RESULT: PASS.
   A fact that would clearly help but isn't in the bank: ask Ryan (AskUserQuestion); if he gives it, use it AND
   ask whether to add it to the bank.
5. Recruiter review: launch the `recruiter-reviewer-opus` agent if your options include "opus-review", otherwise
   the `recruiter-reviewer` agent. It reads everything it needs from `python -m resume_tools packet`. Apply every fix that fits the bank and rules
   (for an Opus review, treat its rewrites as the default unless they break a rule); re-run check.
6. Write `<folder>/notes.md` (format below), then `python -m resume_tools flow publish`.
   Until publish succeeds, a Stop hook keeps you working on the resume.

notes.md format:
```
# <Company>: <Role>
**Base:** <base>, <one-sentence reason>
**Eligibility flags:** <list or none>
**Keyword coverage:** <n>/<m> (from the check)
## Keywords
| Keyword | Status (added / already there / missing) | Where |
## Changes
- one line per change
## Gaps
- **<keyword>** (dealbreaker | nice-to-have): note
## Talking points
- 2-3 points connecting Ryan's experience to this role (interviews, recruiter messages)
## Questions that would strengthen this resume
- up to 3 questions about bank TODOs
## Application answers
- (filled in during step 3: each custom question and the answer given)
```
7. Kit mode (options include "kit": Ryan fills this form himself): always draft, under "## Draft form answers"
   in notes.md, "### Why are you interested in <Company>?" (60-100 words, specific to the posting and true to the
   bank). If the posting mentions a cover letter, write one too (guide/cover_letters.md).
8. Pre-write the form (only if `<folder>/form_questions.md` exists; the job board published its questions):
   - "Cover letter field: YES": write the letter now (guide/cover_letters.md) and run `flow cover` until it passes.
   - Custom free-text questions ("Why us?", "Tell us about a project", "Anything else?"): draft each answer
     (short, specific, honest; built from the bank and the posting) under "## Draft form answers" in notes.md,
     one `### <question>` heading each, so the form session pastes them as written.
   - Don't answer personal or policy questions (ZIP, demographics, salary, signatures): those come from
     data/application_answers.md.
9. Keep the final reply to one line. Check output: read only ERROR/WARNING lines and RESULT; don't re-read the PDF
   text unless a check points at a specific line.
