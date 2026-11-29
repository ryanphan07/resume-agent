# One-time: republish resume-agent as a PUBLIC GitHub repo with a fresh, one-commit history.
# Why a fresh repo instead of just flipping it public: the old history has personal details in it (email, GPA),
# and GitHub's Activity page keeps links to old commits even after a force-push. This folder keeps everything;
# only the GitHub copy is replaced. data\, jobs\, resumes\ and config.toml were never on GitHub and aren't touched.
# Run from the resume-agent folder:  powershell -ExecutionPolicy Bypass -File .\tools\go_public.ps1
# Safe to re-run: it picks up where it stopped.
$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot -Parent)
function Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host "`nStopped: $m" -ForegroundColor Red; exit 1 }
$py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "py" }
$desc = "Claude Code agent that tailors LaTeX resumes from an experience bank and fills job applications up to Submit. My data stays on my laptop."

Step "Checking GitHub sign-in"
$login = gh api user -q .login 2>$null
if (-not $login) { gh auth login --hostname github.com --git-protocol https --web; $login = gh api user -q .login 2>$null }
if (-not $login) { Fail "not signed in to GitHub. Run: gh auth login" }
$uid = gh api user -q .id
$repo = "$login/resume-agent"
$noreply = "$uid+$login@users.noreply.github.com"
Write-Host "Signed in as $login"

Step "Checking this folder"
if ((git rev-parse --abbrev-ref HEAD) -ne "main") { Fail "switch to main first: git checkout main" }
if (git status --porcelain --untracked-files=no) { Fail "there are uncommitted changes to agent files (run: git status). Commit or undo them first." }
gh repo view $repo --json name *> $null
$exists = ($LASTEXITCODE -eq 0)
$count = [int](git rev-list --count HEAD)
$author = git log -1 --format=%ae
if ($exists) {
  git fetch origin --prune *> $null
  $vis = gh repo view $repo --json visibility -q .visibility
  if ($vis -eq "PUBLIC" -and $count -eq 1 -and $author -eq $noreply) {
    Write-Host "Already done: $repo is public with a clean history." -ForegroundColor Green; exit 0
  }
  if ((git rev-parse HEAD) -ne (git rev-parse origin/main)) { Fail "this folder isn't on the latest version. Run agentupdate first, then this again." }
  Write-Host "GitHub repo: $repo ($vis), $count commit(s), author $author"
} else {
  Write-Host "$repo isn't on GitHub right now (an earlier run deleted it); it will be created."
}

Step "Checking everything git tracks is safe to publish"
if (-not (Test-Path data\application_answers.md)) { Fail "data\application_answers.md is missing, so your email, phone, and GPA can't be checked." }
& $py -m resume_tools publiccheck
if ($LASTEXITCODE -ne 0) { Fail "fix the items above (paste them to Claude), then run this again. Nothing was changed." }

if ($exists) {
  Step "Confirm"
  Write-Host "This will:"
  Write-Host "  1. Delete the GitHub copy of $repo. Only code is there; this folder keeps everything,"
  Write-Host "     and GitHub can restore a deleted repo for 90 days (Settings > Repositories > Deleted repositories)."
  Write-Host "  2. Recreate it as PUBLIC with one clean commit (v9.3), authored with your private GitHub noreply email."
  Write-Host "  3. Leave data\, jobs\, resumes\ and config.toml alone (they stay on this PC only)."
  $ans = Read-Host "Type resume-agent to continue (anything else cancels)"
  if ($ans -ne "resume-agent") { Fail "cancelled. Nothing changed." }

  Step "Letting gh delete the old repo (if a browser page opens, approve it)"
  $st = gh auth status 2>&1 | Out-String
  if ($st -notmatch "delete_repo") { gh auth refresh -h github.com -s delete_repo }
}

Step "Building the clean history"
git config core.hooksPath tools/hooks
git config user.name "Ryan Phan"
git config user.email $noreply
if ($count -eq 1 -and $author -eq $noreply) {
  Write-Host "Already clean."
} else {
  git branch -f old-private-history HEAD | Out-Null
  $tree = git rev-parse "HEAD^{tree}"
  $new = git commit-tree $tree -m "resume-agent v9.3"
  if (-not $new) { Fail "couldn't create the commit. Nothing on GitHub changed." }
  git reset -q --hard $new
  Write-Host "One commit, authored as $noreply. (The old history is kept on this PC only, in branch old-private-history.)"
}
foreach ($t in (git tag -l)) { git tag -d $t | Out-Null }
git tag v9.3

if ($exists) {
  Step "Deleting the old GitHub repo"
  gh repo delete $repo --yes
  if ($LASTEXITCODE -ne 0) { Fail "couldn't delete it (see above). Nothing was published. Run this script again to retry." }
}

Step "Creating the public repo and pushing"
gh repo create $repo --public --disable-wiki --disable-issues --description $desc
if ($LASTEXITCODE -ne 0) { Fail "the repo couldn't be created (see above). Run this script again; it picks up from here." }
if (git remote) { git remote set-url origin "https://github.com/$repo.git" } else { git remote add origin "https://github.com/$repo.git" }
git push -u origin main
if ($LASTEXITCODE -ne 0) { Fail "the push didn't go through (see above). Run this script again." }
git push origin v9.3 *> $null
gh repo edit $repo --enable-projects=false --enable-discussions=false --delete-branch-on-merge *> $null

Step "Verifying"
$vis = gh repo view $repo --json visibility -q .visibility
$bad = gh api "repos/$repo/contents" -q '.[].name' | Where-Object { $_ -in @("data", "jobs", "resumes", "config.toml") }
$n = gh api "repos/$repo/commits" -q 'length'
if ($bad) { Write-Host "WARNING: personal items are on GitHub: $($bad -join ', '). Make the repo private now: gh repo edit $repo --visibility private --accept-visibility-change-consequences" -ForegroundColor Red; exit 1 }
Write-Host "https://github.com/$repo is $vis with $n commit(s). Your personal folders aren't in it." -ForegroundColor Green

Step "Last step: give Claude access to the new repo (a GitHub page opens)"
Write-Host "Next to Claude, click Configure. Under Repository access, add resume-agent, then Save."
Write-Host "(The old repo's access went away with it. Without this, Claude chats can't update the agent.)"
Start-Process "https://github.com/settings/installations"
Write-Host "`nDone. agentupdate keeps working as before." -ForegroundColor Green
