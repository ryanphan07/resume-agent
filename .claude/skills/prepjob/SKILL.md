---
name: prepjob
description: Unattended pre-tailoring of the resume for one queued job (used by `python -m resume_tools prep`, usually overnight). Never opens an application.
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read Grep Glob Edit Write WebFetch Agent
disable-model-invocation: true
---

You are running headless: nobody can answer questions, and there is no browser. Options: $ARGUMENTS
("runner" = started by autopilot for the job Ryan is about to apply to; "deep" = top-choice company, rewrite
more heavily around the role; "quick" = skip the recruiter-reviewer pass; "opus-review" = use the Opus reviewer;
"kit" = Ryan will fill the form himself, so also draft the kit answers in tailoring.md step 7). Work only on the job that
`python -m resume_tools flow next` prints (the prep runner already started it).

1. Run `python -m resume_tools flow next`. If NEXT STEP is not `posting` or `resume`, stop and say "already prepared".
2. Posting: if it wasn't fetched, try `python -m resume_tools fetch <job link>`, then WebFetch of the link. Write the
   full description to `<folder>/posting.md` and run `python -m resume_tools flow posting`. If the posting can't
   be read (sign-in wall, expired, empty page): in runner mode, stop and say "posting needs the browser" (the
   runner will ask Ryan to paste it); otherwise run
   `python -m resume_tools skip --later --reason "posting unreadable unattended"` and stop.
3. Hard disqualifiers in the posting (PhD or MS required, 2+ years of full-time experience required, security
   clearance required, US citizenship required for a clearance). The runner already scanned for these
   (`screen.md` in the job folder, or `python -m resume_tools screen`); only judge what the scan couldn't. If one
   clearly applies, run
   `python -m resume_tools skip --reason "<the requirement, quoted briefly>"` and stop.
4. Resume: follow `guide/tailoring.md` exactly, including steps 7-8 (kit answers; pre-writing the form when
   form_questions.md exists); skip its step 5 in "quick" mode (base, keyword analysis, edits, check until PASS,
   recruiter-reviewer pass, notes.md, `flow publish`). Where the procedure says to ask Ryan, don't: leave the
   question under "Questions that would strengthen this resume" in notes.md and use only facts from the bank.
5. Write a cover letter only as tailoring.md steps 7-8 say (the form's questions are known). Never open the application.
6. End with one line: company, base, keyword coverage, and "resume ready" (or why it stopped).
