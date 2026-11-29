# Application playbook (filling forms in Chrome)

## Golden rules
- **Never submit.** Don't click Submit / Apply / Send / Finish / "Submit application", don't press Enter inside any
  field (on some Greenhouse forms Enter submits), and don't tick "I certify" boxes that submit on click. Ryan
  reviews and submits himself, then types /done.
- Fill every field, optional ones included, unless the answer would be false or Ryan declined it.
- Facts come only from data/application_answers.md and data/experience_bank.md. Never invent. If a required
  question isn't covered, ask Ryan (AskUserQuestion), then save it with
  `python -m resume_tools answers add "<general question>" "<answer>"` (job_procedure.md step 3.4).
- GPA: only when the field is required (value in data/application_answers.md). Optional GPA fields stay blank.
- Uploads: resume `<folder>/Ryan_Phan_Resume_<Company>.pdf`; cover letter `<folder>/Ryan_Phan_CoverLetter_<Company>.pdf`
  (or paste `<folder>/cover_letter.txt`); transcript `data/berkeley_unofficial_transcript.pdf` only when required.
- After uploading the resume, many ATSs auto-fill fields from it. Check and correct every auto-filled value
  (titles, dates, school names often parse wrong).
- If a JavaScript dialog pops up or the page stops responding, tell Ryan to dismiss it, then continue.
- Sign-ins, account creation, email verification codes, and CAPTCHAs are Ryan's: ask him to do them in the
  open tab, then continue. Never type passwords.

## Per-ATS notes
**Greenhouse** (job-boards.greenhouse.io, or ?gh_jid= on company sites)
- If the form shows "Autofill with Greenhouse" (MyGreenhouse Quick Apply) and Ryan is signed in, click it first:
  it fills contact, education, and work history in one step. Then ALWAYS replace the resume it attached with
  `<folder>/Ryan_Phan_Resume_<Company>.pdf` (its saved resume is a generic one), add the cover letter if there's a
  field, and check every autofilled field against application_answers.md (fix any that differ). If it asks for a
  sign-in code, ask Ryan to enter it from his email.
- Dropdowns are react-select: click the field, then click the option (don't press Enter).
- Location (City) is an autocomplete: type "Berkeley", wait, click "Berkeley, California, United States".
- "Education" blocks: school, degree, discipline, start/end month and year.
- Voluntary self-identification is at the bottom: fill from application_answers.md.

**Ashby** (jobs.ashbyhq.com): one page. Resume upload first (it auto-fills); then check every field.

**Lever** (jobs.lever.co): resume upload auto-fills name/email/phone; "Additional information" box is where a
short cover note goes when there's no cover letter field (only if the posting invites one).

**Workday** (*.myworkdayjobs.com): needs an account; ask Ryan to sign in or create one. Steps: My Information ->
My Experience (upload the resume, then fix the auto-filled work history and education; delete duplicated
entries) -> Application Questions -> Voluntary Disclosures -> Self Identify -> Review. Stop on Review.

**Oracle HCM / Taleo / iCIMS / SmartRecruiters / company portals**: usually an account; same rules. Multi-page:
use the "Next" / "Continue" buttons only; stop on the final review page.

## Common questions
- Work authorization, sponsorship, earliest start, graduation: from data/application_answers.md.
- Relocation / in-office: answer from "Learned answers" if present; otherwise ask Ryan once.
- Salary expectations: ask Ryan once per company unless "Learned answers" has a default.
- "How did you hear about us": Online job board (or the source in job.json).
- "Why do you want to work here?" (1-2 short paragraphs): cite something specific and public about the
  company's product or engineering work from the posting, then connect it to one real thing Ryan built.

## Token-efficient browsing
Screenshots are the most expensive thing in this workflow. Prefer text and form tools:
- Read the posting or page with get_page_text (or read_page with filter "interactive" for forms), not screenshots.
- Map the whole form once: one javascript_tool call that returns every input, select, textarea, and file field
  (label, name/id, type, required, current value, options for selects), as compact JSON. Plan all answers from
  that, then fill with form_input (by ref) or one javascript_tool call per page. Re-map only after the page changes.
- Batch actions with browser_batch where possible instead of one call per click.
- Take a screenshot only when text tools can't answer (a custom widget that won't fill, a CAPTCHA, a layout
  check before the handoff), and at most one per page.
- Use find to locate a specific button or field instead of reading the whole page again.
- Don't re-read pages you've already read unless they changed.

