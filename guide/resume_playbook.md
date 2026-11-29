# Resume playbook (recruiter-informed, applied to Ryan)

Rules distilled from recruiter research and guides, written for Ryan's situation. They sit on top of the hard rules
in CLAUDE.md; when a playbook idea conflicts with experience_bank.md, the bank wins (never invent to follow advice).
Sources are listed at the end. Last researched Nov 13, 2026 (sections 9-10 added the same evening).

## 1. Win the 6-second scan
- Recruiters decide fit/no-fit in about 6 seconds, and spend most of it on: name, current and previous titles and
  companies, start/end dates, and education. Bullet detail barely matters in that first pass [1].
- 2026 guides say the same: the first scan is about 5-15 seconds on the top third (companies, titles, headline impact);
  the hiring manager then reads bullets for 30-60 seconds [2].
- So for Ryan: keep the header, Education, and the GoFundMe title/company/dates exactly as in the base (clean,
  consistent dates). The **first GoFundMe bullet is the headline**: it must carry the posting's #1 theme.
- Keep titles and dates identical to LinkedIn; recruiters cross-check [2].

## 2. What the ATS actually does
- Mainstream ATSs (Greenhouse, Lever, Ashby, Workday) parse the resume into fields and let recruiters search them;
  they rarely auto-reject on resume content. Hard filters come from knockout questions such as work authorization [3][4].
- Consequence: the risk is being *invisible to a recruiter's keyword search*, not being "rejected by a robot." Use the
  posting's exact terms (through the bank's Synonym Map) in plain text, in context, not stuffed.
- Single column, standard headings, text-based PDF. No columns, tables, icons, white text [2][5].

## 3. Bullets
- Use the XYZ shape: accomplished [X] as measured by [Y] by doing [Z] [6]. It's a thinking tool, not a sentence
  template; strong bullets rarely say "as measured by" [7]. The common junior failure is skipping Y (the measure) [7].
- Order inside each role: most relevant to the posting first. 3-6 bullets per role [2].
- Outcomes, not duties: never "worked on", "responsible for", "helped with" [2].
- Vary opening verbs. Five bullets starting with "Built" reads as templated. Good substitutes when the fact supports
  them: Designed, Shipped, Cut, Replaced, Modeled, Hardened, Secured, Automated, Benchmarked, Led, Instrumented.
- Ryan's real numbers are a strength: specific, uneven figures (299 s to 251 s, 330+ tests, 13 MCP tools) read as
  measured. Guides note that round, generic numbers look made up [8]. Never round them into "about 300".

## 4. Don't read as AI-written
- Hiring managers report spotting AI-written resumes by generic phrasing and buzzwords; many say they discount
  them [8][9]. What gets penalized is generic, unpersonalized text, not AI use itself [9].
- Banned on Ryan's resumes (the checker warns): results-driven, detail-oriented, team player, self-starter,
  passionate, innovative, cutting-edge, seamless, leverage(d), spearheaded, utilize(d), proven track record.
- Avoid em dashes (house style; heavy em-dash use is a common AI tell). Prefer commas, colons, semicolons.
- Every line must survive a 5-minute interview follow-up [10]. If Ryan couldn't explain it, cut it.

## 5. New-grad specifics
- Education first is right for a current student [11]. GPA only at 3.5+ [11][2]; Ryan's bases leave it off, so never list it.
- Coursework: 4-6 relevant courses, no generic intro courses [11]. Pick the ones matching the posting (bank lists them
  by role).
- Projects: 2-3 substantial builds beat many small ones; class projects must be presented honestly as class
  projects [11]. Ryan's CS 161 entry says "Co-designed" and links nothing, which is correct.
- Clubs only with leadership roles [11]. Ryan's Head Coordinator role qualifies and shows scope (57 members, revenue).
- One page, strictly. Fill space with stronger work, not spacing [11].

## 6. Skills section
- Short, grouped by category; no rating bars; drop tools touched once [2][11].
- Put the posting's must-haves first on each line. Only list what the bank supports (the checker enforces this).

## 7. AI tools (Claude Code)
- Name the specific tool you really use rather than "AI coding tools," and list one or two, not five [10].
- Ryan used Claude Code heavily at GoFundMe and on both projects, so it belongs in Skills (AI/LLM line). In bullets,
  describe the workflow honestly when relevant (designed the system, directed the agent, reviewed every change), which
  is exactly what AI-native roles look for [10]. Don't claim to have hand-written AI-assisted code.

## 8. How hard to tailor
- Most applications: light tailoring (skills order, 1-2 swapped bullets, first bullet aligned to the role). Top-choice
  companies: a deeper rewrite that leads with the most relevant work [2]. `/nextjob` and `/apply` do standard tailoring by default and a deeper rewrite with the word `deep`.

## 9. Built for ATS parsing (what the checker simulates)
- Parsers extract name, email, phone, education (school, degree, dates), work history (company, title, dates),
  and skills; a mis-parse can file work history under the wrong section, which hides you from recruiter
  searches on those fields [12].
- Workday matches section headers against a fixed dictionary ("Experience", "Education", "Skills"); custom
  headers can fail to populate fields [13]. Keep the five standard headings exactly.
- One date format everywhere: "Mon YYYY - Mon YYYY" [13][14]. The checker flags season-style dates in the date
  column ("Spring 2026"); change one only if Ryan confirms the months.
- Single column; no tables, text boxes, or contact info in headers/footers; text-based PDF [12][14].
  Greenhouse can't parse files over 2.5 MB [15]; Jake's template PDFs are far smaller.
- Some write-ups report that Workday's matcher weights the Skills section heavily [13]: every posting must-have
  Ryan truly has should appear in Technical Skills AND, naturally, in a bullet.
- `check --text` shows the page exactly as a parser extracts it.

## 10. Cover letters
See guide/cover_letters.md (read it only when writing one).

Sources for this playbook: guide/sources.md.
