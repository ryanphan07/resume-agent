# How resume-agent works

One person, one Windows PC, a Google Sheet. Claude Code is the only paid model; everything that can be plain code is.

## The parts and their files

| Part | Code | Files it owns |
|---|---|---|
| Finding jobs: public lists, company boards, alerts, Handshake | [findjobs.py](../resume_tools/findjobs.py), [sweep.py](../resume_tools/sweep.py) | `jobs\queue.csv` |
| Job state: list, current job, history | [store.py](../resume_tools/store.py) | `jobs\applied.csv`, `jobs\history.jsonl`, `jobs\current.json`, `jobs\prep.json`, `resumes\<Company>\job.json` |
| Screening and resumes | [screen.py](../resume_tools/screen.py), [fast.py](../resume_tools/fast.py), [tailor.py](../resume_tools/tailor.py), [checks.py](../resume_tools/checks.py) | `resumes\<Company>\` |
| Forms: a userscript in the browser, served from the PC | [autofill.py](../resume_tools/autofill.py), [autofill.user.js](../resume_tools/data/autofill.user.js) | a secret token in `jobs\` |
| The Apply board: a page served from the PC that calls the same functions | [board.py](../resume_tools/board.py), [prepare.py](../resume_tools/prepare.py), [board.html](../resume_tools/data/board.html) | `jobs\board.json` (notes, next dates), `jobs\board_key.txt`, `jobs\board_facts.json` (pay and skills, made again when missing), `sent_answers.json` in a job's folder, `jobs\typed_answers.json` (what he typed on forms, until he keeps it or not: [typed.py](../resume_tools/typed.py)) |
| Who to write to, startups that hire directly, career fairs (no Claude, nothing is sent) | [people.py](../resume_tools/people.py) | `jobs\contacts.csv`, `jobs\whoishiring.json` |
| Claude calls and written answers | [oneshot.py](../resume_tools/oneshot.py), [writer.py](../resume_tools/writer.py) | drafts in each job's folder |
| Tracking and inbox | [sheet.py](../resume_tools/sheet.py), [tracker.gs](../google/tracker.gs) | the Google Sheet, `jobs\sheet_outbox.jsonl` |

The user's own files (`data\`, `config.toml`) are inputs. The agent writes to `data\` too, for example when it saves
a form answer, adds a fact with `updateresume` or installs an imported update.

## The Apply board

It takes `kitpilot`'s place while it is open: it serves the form filler and hears when an application was submitted, so
only one of the two runs at a time. Reading and small changes happen in the board; preparing a job and every other
command run as their own process. It listens on 127.0.0.1 only, wants a key (kept in a cookie), and its page can name
an action from a fixed list, never a command. It never clicks Submit and never sends a message.

It is started through [apply_board.py](../tools/apply_board.py), because an update waits until no `resume_tools`
process runs. After an update the board says so and offers a restart.

What was done for an application and what is left is worked out by [story.py](../resume_tools/story.py) from the job's
folder, without a model. The chats are in [chats.py](../resume_tools/chats.py): the board writes a background file and starts
Claude Code with it, with no rights beyond the project's own settings. Text for Gemini goes to the clipboard, without
contact or demographic answers, and Ryan pastes it: nothing here works in Google's page or sends it anything. The board's own code is
changed in a second clone without personal files, through a pull request.

## When Claude's usage limit is reached

Claude Code says so, and the run does not retry against it. `kitpilot` and `autopilot` carry on with fast resumes,
which need no Claude. The night run stops its Claude work; a tailoring that was cut off is not counted as an attempt
and is done at apply time or the next night. Other commands print the message, with the reset time, and stop.

## When a posting is gone

A prepared job is checked again when its turn comes and each night: the job board is asked, or the page is read. A
closed posting is skipped with the reason. If the check can't tell, the job is kept. A job already open or with its
form filled only gets a warning. The text read earlier stays in `posting.md`.

## When the PC restarts

Each job records every finished step, so `nextjob` or `autopilot` continues from there. The job list and job state are
written to a temporary copy and then swapped in, so a restart does not leave half a file. Sheet updates that were not sent wait in
the outbox. The nightly task runs at the next login if the PC was off or logged out. `kitpilot` does not start itself
again.

## Why files and not a database

- There is one user on one PC, and the lists are small.
- CSV, JSON and Markdown open in Excel or an editor, so a wrong row can be read and understood without a tool.
- Every step leaves something to look at: the posting, the resume, the notes.
- No server to install, and backing up is copying folders.

The cost: the code has to do its own locking between the night run and an open window, and a CSV that Excel holds
open cannot be written until it is closed.
