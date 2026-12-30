# resume-agent setup. Installs everything, connects Claude in Chrome, saves your form answers, finds your local
# model, creates your Google Sheet tracker, schedules nightly resume prep, and adds shortcut commands.
# Safe to run again: anything already done is skipped.
# Run in this folder:   powershell -ExecutionPolicy Bypass -File .\setup.ps1

$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
# Your settings: config.toml is personal (not in git); a new machine starts from the defaults.
if (-not (Test-Path "$Root\config.toml") -and (Test-Path "$Root\config.example.toml")) { Copy-Item "$Root\config.example.toml" "$Root\config.toml" }
# The repo is public: this hook blocks any commit with personal files, contact details, GPA, or secrets.
if ((Test-Path "$Root\.git") -and (Get-Command git -ErrorAction SilentlyContinue)) { git -C "$Root" config core.hooksPath tools/hooks }
Set-Location $Root
$Total = 10
$script:n = 0
function Step($msg) { $script:n++; Write-Host "`n== [$script:n/$Total] $msg" -ForegroundColor Cyan }
function Note($msg) { Write-Host "   $msg" -ForegroundColor Yellow }
function RefreshPath {
  $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') + ";$env:APPDATA\npm;$HOME\.local\bin"
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Ask($q, $default) {
  $a = Read-Host "   $q [$default]"
  if ([string]::IsNullOrWhiteSpace($a)) { return $default } else { return $a.Trim() }
}
function YesNo($q, $default) { return ((Ask "$q (Y/N)" $default) -match '^[Yy]') }

# Remembers one-time answers (Chrome installed, questionnaire done) so re-runs don't ask again.
$StateP = Join-Path $Root "jobs\setup_state.json"
$State = @{}
if (Test-Path $StateP) { (Get-Content $StateP -Raw | ConvertFrom-Json).psobject.Properties | ForEach-Object { $State[$_.Name] = $_.Value } }
function SaveState { $State | ConvertTo-Json | Set-Content -Encoding UTF8 $StateP }

# ---------------------------------------------------------------- installs
Step "Python"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py -or $py.Source -like "*WindowsApps*") {
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1"
  RefreshPath
} else { Write-Host "   already installed" }
python -m pip install --user --quiet --disable-pip-version-check -r requirements.txt
Write-Host "   Python packages: ok"

Step "LaTeX (MiKTeX) and Node.js"
if (-not (Has pdflatex)) { winget install -e --id MiKTeX.MiKTeX --accept-source-agreements --accept-package-agreements; RefreshPath }
if (Has initexmf) { initexmf --set-config-value "[MPM]AutoInstall=1" | Out-Null }
$nodeOk = $false
if (Has node) { $nodeOk = ([int]((node -v) -replace '^v','').Split('.')[0]) -ge 22 }
if (-not $nodeOk) { winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements; RefreshPath }
Write-Host "   MiKTeX: $(Has pdflatex)   Node.js: $(if (Has node) { node -v } else { 'missing' })"

Step "Claude Code (your Pro plan, no API key)"
if (-not (Has claude)) { Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression; RefreshPath }
if ([Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY','User')) {
  [Environment]::SetEnvironmentVariable('ANTHROPIC_API_KEY', $null, 'User'); Write-Host "   removed ANTHROPIC_API_KEY (would bill API credits)"
}
Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
$trusted = python -c "from resume_tools.cli import folder_trusted; print(folder_trusted())"
if ($trusted -ne "True" -and -not $State.claude_opened) {
  Note "Claude Code opens now. Sign in with your Pro account if asked, choose 'Yes, I trust this folder', then type /exit"
  Read-Host "   Press Enter to open it"
  claude
  $State.claude_opened = $true; SaveState
} else { Write-Host "   signed in and this folder is trusted" }

# ---------------------------------------------------------------- browser
Step "Claude in Chrome (fills applications)"
if (-not $State.chrome) {
  if (-not (YesNo "Is the Claude extension already installed in Chrome and signed in?" "N")) {
    Start-Process "https://chromewebstore.google.com/detail/claude/fcoeoabgfenejglbffodgkkbkcdhcgfn"
    Note "Click 'Add to Chrome', sign in with the same Claude account, and pin it (puzzle icon > pin)."
    Read-Host "   Press Enter when done"
  }
  $State.chrome = $true; SaveState
} else { Write-Host "   already set up" }

# ---------------------------------------------------------------- form answers
Step "Application form answers (asked once, saved to data\application_answers.md)"
$answersText = Get-Content (Join-Path $Root "data\application_answers.md") -Raw
$qs = @(
  @("Willing to relocate within California", "Yes"),
  @("Open to in-office or hybrid work", "Yes, open to in-office, hybrid, or remote"),
  @("Desired salary / compensation expectations", "Open and negotiable; aligned with the posted range for the role"),
  @("Pronouns", "he/him"),
  @("At least 18 years old", "Yes"),
  @("Years of professional experience", "Less than 1 year (software engineering internship)"),
  @("U.S. citizen (asked by some government-adjacent roles)", "")
)
$asked = 0
foreach ($q in $qs) {
  if ($answersText -match [regex]::Escape("- $($q[0]):")) { continue }
  if ($asked -eq 0) { Note "Press Enter to accept the suggestion in brackets; leave blank to let Claude ask you later." }
  $asked++
  $ans = Ask $q[0] $q[1]
  if ($ans) { python -m resume_tools answers add $q[0] $ans | Out-Null }
}
Write-Host "   $(if ($asked) { "saved $asked answer(s)" } else { 'already saved' })"

# ---------------------------------------------------------------- local model
Step "Local model (optional; pre-screens job fit for /findjobs, never writes resumes)"
$llm = python -m resume_tools localllm status
if ($llm -match "^Local model: enabled") { Write-Host "   $llm" }
elseif (-not $State.llm_asked) {
  if (YesNo "Look for llama-server and your Qwen .gguf models on this PC? (up to 2 min)" "Y") {
    python -m resume_tools localllm detect | Select-Object -Last 1
    if ((python -m resume_tools localllm status) -match "^Local model: enabled") {
      if (YesNo "Quick test (loads the model once, about 1 min)?" "Y") { python -m resume_tools localllm test }
    }
  }
  $State.llm_asked = $true; SaveState
} else { Write-Host "   skipped earlier (run: python -m resume_tools localllm detect)" }

# ---------------------------------------------------------------- Google Sheet
function SetupSheet {
  if (-not (Has clasp)) { npm install -g @google/clasp; RefreshPath }
  if (-not (Has clasp)) { throw "clasp didn't install (npm install -g @google/clasp)" }
  Note "A) On the page that opens, switch 'Google Apps Script API' to ON, then come back."
  Start-Process "https://script.google.com/home/usersettings"
  Read-Host "   Press Enter when it is ON"
  if (-not (Test-Path "$HOME\.clasprc.json")) {
    Note "B) Sign in to Google in the browser and click Allow."
    clasp login
  }
  $dir = Join-Path $Root "google\clasp_project"
  New-Item -ItemType Directory -Force $dir | Out-Null
  Push-Location $dir
  try {
    if (-not (Test-Path ".clasp.json")) { clasp create-script --type sheets --title "Job Applications" | Out-Host }
    if (-not (Test-Path ".clasp.json")) { throw "clasp couldn't create the sheet" }
    Get-ChildItem -File | Where-Object { $_.Name -ne ".clasp.json" } | Remove-Item -Force
    Copy-Item (Join-Path $Root "google\tracker.gs") ".\tracker.js"
    Copy-Item (Join-Path $Root "google\appsscript.json") ".\appsscript.json"
    clasp push -f | Out-Host
    $out = (clasp create-deployment -d "job tracker" 2>&1 | Out-String)
    Write-Host $out
    $m = [regex]::Match($out, 'AKfy[\w-]+')
    $id = $m.Value
    if (-not $m.Success) {
      $line = (clasp list-deployments 2>&1) | Where-Object { "$_" -match 'AKfy' -and "$_" -notmatch '@HEAD' } | Select-Object -Last 1
      $id = [regex]::Match("$line", 'AKfy[\w-]+').Value
    }
    if (-not $id) { throw "couldn't read the deployment ID from clasp" }
    $url = "https://script.google.com/macros/s/$id/exec"
    Note "C) A page opens: click 'Review permissions', pick your Google account, then Advanced > 'Go to ... (unsafe)' > Allow."
    Note "   (It's your own script; Google shows that warning for every personal script.) Wait for 'Job tracker is ready'."
    Start-Process $url
    Read-Host "   Press Enter when the page says 'Job tracker is ready'"
  } finally { Pop-Location }
  python -m resume_tools sheet connect $url
  if ($LASTEXITCODE -ne 0) { throw "connect failed (URL: $url)" }
  python -m resume_tools sheet open | Out-Null
}

Step "Google Sheet tracker (applications, statuses, interview rounds)"
$sheet = (python -m resume_tools sheet status | Out-String).Trim()
Write-Host $sheet
if ($sheet -match "not reachable") {
  Note "Nothing was changed. The next agentupdate tries again."  # a bad connection is no reason to make a second one
} elseif ($sheet -notmatch "not connected") {
  python -m resume_tools sheet push-script --if-changed
} else {
  if (YesNo "Create and connect your Google Sheet now? (about 3 minutes of clicking Allow)" "Y") {
    try { SetupSheet }
    catch {
      Write-Host "   Automatic setup failed: $_" -ForegroundColor Red
      Note "Manual way (2 min): open https://sheets.new > Extensions > Apps Script > paste google\tracker.gs > Save >"
      Note "Deploy > New deployment > Web app, Execute as: Me, Who has access: Anyone > Deploy > Authorize > copy the URL, then run:"
      Note "python -m resume_tools sheet connect <that URL>"
    }
  }
}

# ---------------------------------------------------------------- nightly prep
Step "Nightly prep at 2 AM (fast resumes for every queued job; Claude custom-tailors up to night_custom; refills the list when low)"
$TaskName = "resume-agent nightly prep"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { Write-Host "   already scheduled" }
elseif (YesNo "Schedule it? (runs only while you're logged in; skipped nights run at next login)" "Y") {
  $pyExe = (Get-Command python).Source
  $cmd = "Set-Location '$Root'; & '$pyExe' -m resume_tools prep --refill *>> '$Root\jobs\prep.log'"
  $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$cmd`""
  $trigger = New-ScheduledTaskTrigger -Daily -At 2am
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)
  Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "Pre-tailors resumes for queued jobs (resume-agent)" | Out-Null
  Write-Host "   scheduled (log: jobs\prep.log; remove with: Unregister-ScheduledTask '$TaskName')"
}
# v9.0: every hour (no Claude except short reply drafts): fresh strong matches jump the line and ping your phone, their
# fast resumes get built, startup boards are found weekly, and recruiter emails get reply drafts. Replaces the v8.9
# 4-hourly priority check.
$OldPrio = "resume-agent priority check"
if (Get-ScheduledTask -TaskName $OldPrio -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $OldPrio -Confirm:$false; Write-Host "   replaced the 4-hourly priority check with the hourly check" }
$FreshName = "resume-agent hourly check"
if (Get-ScheduledTask -TaskName $FreshName -ErrorAction SilentlyContinue) { Write-Host "   hourly check already scheduled" }
else {
  $pyExe = (Get-Command python).Source
  $cmd = "Set-Location '$Root'; & '$pyExe' -m resume_tools fresh *>> '$Root\jobs\fresh.log'"
  $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$cmd`""
  $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(7) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 40)
  Register-ScheduledTask -TaskName $FreshName -Action $action -Trigger $trigger -Settings $settings -Description "Fresh matches first, phone alerts, reply drafts (resume-agent)" | Out-Null
  Write-Host "   hourly check scheduled (log: jobs\fresh.log; remove with: Unregister-ScheduledTask '$FreshName')"
  Note "Phone alerts: run  pushsetup  once and subscribe in the free ntfy app."
}

# ---------------------------------------------------------------- shortcuts
Step "Shortcut commands (PowerShell profile)"
try { Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force -ErrorAction Stop } catch { }  # 'overridden' warning is expected while setup runs with Bypass
if (!(Test-Path $PROFILE)) { New-Item -ItemType File -Force $PROFILE | Out-Null }
$block = @"
# >>> resume-agent >>>
`$ResumeDir = "$Root"
function autopilot    { Set-Location `$ResumeDir; python -m resume_tools autopilot @args }
function applyboard   { Set-Location `$ResumeDir; python tools\apply_board.py @args }
function kitpilot     { Set-Location `$ResumeDir; python -m resume_tools autopilot kit @args }
function jobusage     { Set-Location `$ResumeDir; python -m resume_tools usage @args }
function nextjob      { Set-Location `$ResumeDir; python -m resume_tools autopilot 1 @args }
function applyto      { Set-Location `$ResumeDir; claude --chrome "/apply `$args" }
function done         { Set-Location `$ResumeDir; python -m resume_tools done @args }
function skipjob      { Set-Location `$ResumeDir; python -m resume_tools skip --reason "`$args" }
function laterjob     { Set-Location `$ResumeDir; python -m resume_tools skip --later --reason "`$args" }
function jobstatus    { Set-Location `$ResumeDir; python -m resume_tools status }
function joblist      { Set-Location `$ResumeDir; python -m resume_tools queue }
function findjobs     { Set-Location `$ResumeDir; claude --model sonnet --effort low --settings .claude\runner-settings.json "/findjobs `$args" }
function formcheck    { Set-Location `$ResumeDir; python -m resume_tools formcheck @args }
function prepjobs     { Set-Location `$ResumeDir; if (`$args.Count) { python -m resume_tools prep --count `$args[0] --refill } else { python -m resume_tools prep --refill } }
function checkinbox   { Set-Location `$ResumeDir; python -m resume_tools inbox @args }
function track        { Set-Location `$ResumeDir; python -m resume_tools track @args }
function referral     { Set-Location `$ResumeDir; python -m resume_tools referral @args }
function interviewprep { Set-Location `$ResumeDir; python -m resume_tools interviewprep @args }
function jobstrategy  { Set-Location `$ResumeDir; python -m resume_tools strategy @args }
function updatesheet  { Set-Location `$ResumeDir; python -m resume_tools sheet push-script }
function jobsweep     { Set-Location `$ResumeDir; python -m resume_tools sweep @args }
function followups    { Set-Location `$ResumeDir; python -m resume_tools followups @args }
function jobweek      { Set-Location `$ResumeDir; python -m resume_tools digest }
function skillgaps    { Set-Location `$ResumeDir; python -m resume_tools skillgaps @args }
function thankyou     { Set-Location `$ResumeDir; python -m resume_tools thankyou @args }
function negotiate    { Set-Location `$ResumeDir; python -m resume_tools negotiate @args }
function autofillinstall { Set-Location `$ResumeDir; python -m resume_tools autofill install }
function contact      { Set-Location `$ResumeDir; python -m resume_tools contact @args }
function linkedinprofile { Set-Location `$ResumeDir; python -m resume_tools linkedin @args }
function mockinterview { Set-Location `$ResumeDir; python -m resume_tools mock @args }
function jobsheet     { Set-Location `$ResumeDir; python -m resume_tools sheet open }
function jobstats     { Set-Location `$ResumeDir; python -m resume_tools stats }
function updateresume { Set-Location `$ResumeDir; claude --model sonnet "/update-resume `$args" }
function jobagent     { Set-Location `$ResumeDir; claude --chrome @args }
function outreach     { Set-Location `$ResumeDir; python -m resume_tools outreach @args }
function writingstyle { Set-Location `$ResumeDir; python -m resume_tools writingstyle @args }
function jobpriority  { Set-Location `$ResumeDir; python -m resume_tools priority @args }
function githubreview { Set-Location `$ResumeDir; python -m resume_tools githubreview @args }
function pushsetup    { Set-Location `$ResumeDir; python -m resume_tools pushsetup }
function replies      { Set-Location `$ResumeDir; python -m resume_tools replies @args }
function jobfresh     { Set-Location `$ResumeDir; python -m resume_tools fresh @args }
function stories      { Set-Location `$ResumeDir; python -m resume_tools stories @args }
function discover     { Set-Location `$ResumeDir; python -m resume_tools discover @args }
function handshake    { Set-Location `$ResumeDir; python -m resume_tools handshake @args }
function agentupdate  { Set-Location `$ResumeDir; git pull --ff-only; if (`$LASTEXITCODE -eq 0) { powershell -ExecutionPolicy Bypass -File .\setup.ps1; python -m resume_tools doctor; python -m resume_tools importdata --if-new; Write-Host "Updated to: `$(git describe --tags --always). Open a new window if new shortcuts were added." } }
function interviews   { Set-Location `$ResumeDir; python -m resume_tools interviews @args }
function interview    { Set-Location `$ResumeDir; python -m resume_tools interview @args }
function debrief      { Set-Location `$ResumeDir; python -m resume_tools debrief @args }
function questions    { Set-Location `$ResumeDir; python -m resume_tools questions @args }
function practice     { Set-Location `$ResumeDir; python -m resume_tools practice @args }
function mock         { Set-Location `$ResumeDir; python -m resume_tools mock @args }
# <<< resume-agent <<<
"@
$current = Get-Content $PROFILE -Raw -ErrorAction SilentlyContinue
if ($null -eq $current) { $current = "" }
$current = [regex]::Replace($current, '(?s)\r?\n?# >>> resume-agent >>>.*?# <<< resume-agent <<<\r?\n?', '')
Set-Content $PROFILE ($current.TrimEnd() + "`r`n`r`n" + $block)
Write-Host "   added: applyboard, autopilot, kitpilot, jobusage, nextjob, applyto, done, skipjob, laterjob, jobstatus, joblist, findjobs, formcheck, prepjobs,"
Write-Host "          checkinbox, track, referral, interviewprep, jobstrategy, updatesheet, jobsweep, followups, jobweek, skillgaps, thankyou, negotiate, contact, linkedinprofile, mockinterview, autofillinstall, jobsheet, jobstats, updateresume, jobagent,"
Write-Host "          outreach, writingstyle, jobpriority, githubreview, pushsetup, replies, jobfresh, stories, discover, handshake, agentupdate,"
Write-Host "          interviews, interview, interviewprep, debrief, questions, practice, mock"

# The Apply board's icon, once: delete it and it stays away (Tools > Desktop icon in the board makes it again).
if (-not $State.board_icon) {
  python -m resume_tools board --icon
  if ($LASTEXITCODE -eq 0) { $State.board_icon = $true; SaveState }
}

Step "Checkup"
python -m resume_tools doctor

Write-Host "`nSetup finished. Open the Apply board with its icon on your desktop, or open a NEW PowerShell window and type:  applyboard" -ForegroundColor Green
