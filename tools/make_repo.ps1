# One-time (already done): turn this folder into a GitHub repo (ryanphan07/resume-agent) without committing personal data.
# To make an existing private repo public, use tools\go_public.ps1 instead.
# Run from the resume-agent folder:  powershell -ExecutionPolicy Bypass -File .\tools\make_repo.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
function Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Refresh-Path { $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User") }

Step "Checking git and the GitHub CLI"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements; Refresh-Path }
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { winget install --id GitHub.cli -e --source winget --accept-package-agreements --accept-source-agreements; Refresh-Path }
if (-not (Get-Command git -ErrorAction SilentlyContinue) -or -not (Get-Command gh -ErrorAction SilentlyContinue)) {
  Write-Host "git or gh was just installed but this window can't see it yet. Close PowerShell, open a new one, and run this script again." -ForegroundColor Yellow; exit 1 }
$ErrorActionPreference = "Continue"
gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Sign in to GitHub in the browser that opens (one time)."; gh auth login --web --git-protocol https --hostname github.com }
gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "GitHub sign-in didn't finish. Run this script again." -ForegroundColor Yellow; exit 1 }
$login = gh api user -q .login
$uid = gh api user -q .id
Write-Host "Signed in to GitHub as $login"

Step "Preparing the local repository"
if (-not (Test-Path .git)) { git init -b main | Out-Null }
if (-not (git config user.name)) { git config user.name "Ryan Phan" }
if (-not (git config user.email)) { git config user.email "$uid+$login@users.noreply.github.com" }
git config core.autocrlf true
# Hook (tools/hooks/pre-commit): refuse any commit that includes personal files or personal details.
git config core.hooksPath tools/hooks

git add -A
$staged = git diff --cached --name-only
$bad = $staged | Where-Object { $_ -match '^(data/|jobs/|resumes/|config\.toml$|google/clasp_project/)' }
if ($bad) { Write-Host "Stopping: personal files would be committed:`n$($bad -join "`n")" -ForegroundColor Red; exit 1 }
Write-Host ("{0} files will be committed (code, docs, setup); data\, jobs\, resumes\ and config.toml stay on this PC only." -f ($staged | Measure-Object).Count)
if ($staged) { git commit -q -m "resume-agent v9.2" }

Step "Creating the public repo on GitHub and pushing"
gh repo view "$login/resume-agent" *> $null
if ($LASTEXITCODE -eq 0) {
  Write-Host "$login/resume-agent already exists; connecting to it."
  if (-not (git remote)) { git remote add origin "https://github.com/$login/resume-agent.git" }
  git fetch origin *> $null
  git rev-parse --verify origin/main *> $null
  if ($LASTEXITCODE -eq 0) {
    # The repo on GitHub already has commits (e.g. a README GitHub added): merge them, keeping this folder's files.
    git merge origin/main --allow-unrelated-histories --no-edit -X ours -m "Merge GitHub's initial commit" *> $null
    if ($LASTEXITCODE -ne 0) { git checkout --ours . *> $null; git add -A; git commit -q --no-edit -m "Merge GitHub's initial commit" }
  }
  git push -u origin main
} else {
  gh repo create "$login/resume-agent" --public --source . --remote origin --push --description "Claude Code agent that tailors LaTeX resumes and fills job applications up to Submit. My data stays on my laptop."
}
if ($LASTEXITCODE -ne 0) { Write-Host "The push didn't go through; see the message above." -ForegroundColor Red; exit 1 }


Step "Repo settings: no wiki/issues/projects/discussions, delete merged branches"
$vis = gh repo view "$login/resume-agent" --json visibility -q .visibility
gh repo edit "$login/resume-agent" --enable-wiki=false --enable-issues=false --enable-projects=false --enable-discussions=false --delete-branch-on-merge *> $null
$vis = gh repo view "$login/resume-agent" --json visibility -q .visibility
$bad = gh api "repos/$login/resume-agent/contents" -q '.[].name' | Where-Object { $_ -in @("data","jobs","resumes","config.toml") }
if ($bad) { Write-Host "WARNING: personal items are on GitHub: $($bad -join ', '). Tell Claude before doing anything else." -ForegroundColor Red }
Write-Host "`nDone: https://github.com/$login/resume-agent ($vis)" -ForegroundColor Green
Write-Host "From now on, update with:  agentupdate   (open a new PowerShell window first so the shortcut loads)"
