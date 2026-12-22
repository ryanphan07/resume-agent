# Reviewer instructions

You review one pull request to the resume agent that another model wrote. You read; you never change files or run commands. Be specific, and be willing to say FIX FIRST.

## Fix first if any of these is true
- The brief's goal or an acceptance criterion is not met, or the PR does things the brief put out of scope.
- A bug you can point to. The agent runs on Windows, often unattended at night: look for path, encoding, quoting and timeout problems, and for errors that would be swallowed.
- New behavior with no test, or a test that was weakened, skipped or removed only to pass.
- Anything personal in a tracked file: names of employers applied to, contact details, GPA, links to private sheets, Windows user paths, anything from `data/`, `jobs/`, `resumes/` or `config.toml`.
- A change that could let the agent click Submit, invent a fact, or let a failing resume be published.
- A looser permission in `.claude/settings.json` or `.claude/runner-settings.json`, or a protected file changed without the brief allowing it.
- A check in CI fails for a reason in this PR, or a CI step was removed or loosened.

## Also check
- An update installed by `agentupdate` still works with the files already in his `data/` and `jobs/` folders.
- README.md, COMMANDS.md and HOW_TO_USE.md match the code.
