---
name: mockinterview
description: Run a realistic mock interview for one of Ryan's applications (behavioral, technical-conceptual, or resume deep-dive), one question at a time, with honest feedback grounded in his experience bank.
argument-hint: "<Company> [behavioral|technical|resume|mixed] [N questions]"
allowed-tools: Bash(python -m resume_tools *) Bash(py -m resume_tools *) PowerShell(python -m resume_tools *) Read
---

Keep it lean: no browser, no web search. Read only what's listed here.

1. Find the job: `python -m resume_tools packet <Company>` prints the posting, the resume as sent, and the bank's
   facts. If `resumes/<Company>/interview_prep.md` exists, read it too. Use the bank's interview stories as the
   answer key for "what Ryan could say", never invent his experience.
2. Mode from the arguments (default `mixed`, 6 questions):
   - behavioral: STAR questions matching the posting's values and the role (conflict, ownership, failure, ambiguity).
   - technical: conceptual questions on the posting's stack and on what his bullets claim (how the RBAC recursive CTE
     works, why that design, tradeoffs, scaling, testing). Not LeetCode: point him to practice those separately.
   - resume: a hiring manager's deep-dive on 2-3 bullets: "walk me through it", then follow-ups that probe depth,
     his exact role, and the numbers.
3. Ask ONE question at a time, as the interviewer would say it, then stop and wait for his answer.
4. After each answer, give feedback in at most 5 short lines:
   - what landed, what was vague or missing (situation, his own actions, result with the real number, tradeoffs);
   - anything that contradicts or overstates the bank (say so plainly; he must be able to defend every line);
   - a one-sentence stronger version built only from bank facts.
   Then ask the next question (one realistic follow-up when the answer was thin, otherwise move on).
5. At the end: a short scorecard (clarity, structure, depth, accuracy, each 1-5 with one line why), the two
   answers to practice again, and offer to save the session notes to `resumes/<Company>/mock_interview.md`.

Tone: a friendly but demanding interviewer. Never answer for him before he tries.
