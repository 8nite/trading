# Install-EaWatcher.ps1 -- one-shot setup for MT4 EA auto-deploy.
#
# Copy this ONE file to the PC and run it (right-click -> Run with PowerShell,
# or: powershell -ExecutionPolicy Bypass -File .\Install-EaWatcher.ps1).
# It will:
#   1. Auto-detect the data folder (if run from ...\MQL4\Experts) and the
#      running terminal.exe (prompts only if several MT4 instances run).
#   2. Ask for the dashboard API key (one paste).
#   3. Write Watch-SignalTrader.ps1 + config into THIS dir.
#   4. Register a Scheduled Task (every 10 min, only when logged on --
#      the MT4 GUI needs your session anyway).
#   5. Run the watcher once now so you can paste the log back.
#
# All files stay ASCII-only on purpose (PS 5.1 parser safety).

param(
  [string]$ApiKey = "",
  [string]$DataFolder = "C:\Users\herbe\AppData\Roaming\MetaQuotes\Terminal\B202CE1ABCD671EE8B01C9DD314A8C83",
  [string]$TerminalExe = "C:\Program Files (x86)\IG MetaTrader 4 Terminal 2\terminal.exe"
)

$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot
if (-not $Dir) { $Dir = (Get-Location).Path }

# ---- 1. data folder ----
if (-not $DataFolder) {
  if ($Dir -match "^(.*)\\MQL4\\Experts\\?$") {
    $DataFolder = $Matches[1]
  } else {
    $DataFolder = Read-Host "Data folder (MT4 -> File -> Open Data Folder)"
  }
}
if (-not (Test-Path $DataFolder)) { throw "data folder not found: $DataFolder" }
Write-Output "data folder : $DataFolder"

# ---- 2. terminal exe ----
if (-not $TerminalExe) {
  $terms = @(Get-CimInstance Win32_Process -Filter "Name='terminal.exe'" -ErrorAction SilentlyContinue)
  if ($terms.Count -eq 1) {
    $TerminalExe = $terms[0].ExecutablePath
  } elseif ($terms.Count -gt 1) {
    Write-Output "several terminal.exe found:"
    for ($i = 0; $i -lt $terms.Count; $i++) {
      Write-Output ("  [{0}] pid={1} path={2}" -f $i, $terms[$i].ProcessId, $terms[$i].ExecutablePath)
    }
    $pick = Read-Host ("pick the target instance [0-{0}]" -f ($terms.Count - 1))
    $TerminalExe = $terms[[int]$pick].ExecutablePath
  } else {
    $TerminalExe = Read-Host "Full path to THIS instance's terminal.exe"
  }
}
if (-not (Test-Path $TerminalExe)) { throw "terminal.exe not found: $TerminalExe" }
Write-Output "terminal    : $TerminalExe"

# ---- 3. api key ----
if (-not $ApiKey) {
  Write-Output "API key: on the host run:"
  Write-Output "  kubectl get secret dashboard-secret -n trading -o jsonpath='{.data.INGEST_API_KEY}' | base64 -d"
  $ApiKey = Read-Host "paste API key"
}
if (-not $ApiKey) { throw "API key required" }

# ---- 4. write config + watcher ----
$cfg = @{
  DashboardUrl = "https://trading-dashboard.nexvision.cc"
  ApiKey       = $ApiKey
  DataFolder   = $DataFolder
  TerminalExe  = $TerminalExe
  EaName       = "SignalTrader"
} | ConvertTo-Json
Set-Content -Path (Join-Path $Dir "ea-watcher-config.json") -Value $cfg -Encoding Ascii
Write-Output "config written"

$watcher = @'
# Watch-SignalTrader.ps1 -- MT4 EA auto-deploy watcher (written by installer).
# Polls dashboard /api/ea; on new sha: backup -> write source -> metaeditor
# /compile -> restart target terminal only -> rollback on failure.

$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot
if (-not $Dir) { $Dir = (Get-Location).Path }
$StampFile = Join-Path $Dir "ea-sha.txt"
$LogFile   = Join-Path $Dir "ea-deploy.log"

function Log($msg) {
  $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $msg"
  Add-Content -Path $LogFile -Value $line
  Write-Output $line
}

try {
  $cfg = Get-Content (Join-Path $Dir "ea-watcher-config.json") -Raw | ConvertFrom-Json
  $headers = @{ "X-API-Key" = $cfg.ApiKey }
  $ea = Invoke-RestMethod -Uri "$($cfg.DashboardUrl)/api/ea" -Headers $headers -TimeoutSec 60
  if (-not $ea.success) { Log "server error: $($ea.error)"; exit 1 }

  $stamp = ""
  if (Test-Path $StampFile) { $stamp = (Get-Content $StampFile -Raw).Trim() }
  if ($stamp -eq $ea.ea.sha256) { Log "up to date: v$($ea.ea.version)"; exit 0 }

  $short = $ea.ea.sha256.Substring(0, 12)
  Log "new EA v$($ea.ea.version) sha=$short"

  $expertsDir = Join-Path $cfg.DataFolder "MQL4\Experts"
  $mq4 = Join-Path $expertsDir "$($cfg.EaName).mq4"
  $ex4 = Join-Path $expertsDir "$($cfg.EaName).ex4"
  $bak = "$mq4.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
  if (Test-Path $mq4) { Copy-Item $mq4 $bak; Log "backup: $bak" }
  if (Test-Path $ex4) { Copy-Item $ex4 "$bak.ex4" }

  [IO.File]::WriteAllText($mq4, $ea.ea.source, [Text.Encoding]::UTF8)
  Log "source written ($($ea.ea.bytes) bytes)"

  $metaeditor = Join-Path (Split-Path $cfg.TerminalExe -Parent) "metaeditor.exe"
  if (-not (Test-Path $metaeditor)) { throw "metaeditor.exe not found next to $($cfg.TerminalExe)" }
  $compileLog = Join-Path $Dir "compile.log"
  if (Test-Path $compileLog) { Remove-Item $compileLog -Force }
  Start-Process -FilePath $metaeditor -ArgumentList "/compile:`"$mq4`"", "/log:`"$compileLog`"" -WindowStyle Hidden
  Log "compile started; waiting for log"
  $deadline = (Get-Date).AddSeconds(240)
  $stable = 0
  $lastSize = -1
  while ((Get-Date) -lt $deadline) {
    if (Test-Path $compileLog) {
      $sz = (Get-Item $compileLog).Length
      if ($sz -eq $lastSize -and $sz -gt 0) { $stable++ } else { $stable = 0 }
      $lastSize = $sz
      if ($stable -ge 2) { break }
    }
    Start-Sleep -Seconds 2
  }
  if (-not (Test-Path $compileLog)) { throw "compile log never appeared: $compileLog" }
  $logText = ""
  if (Test-Path $compileLog) { $logText = Get-Content $compileLog -Raw }
  $errCount = -1
  if ($logText -match "Result:\s*(\d+)\s+errors?") { $errCount = [int]$Matches[1] }
  if ($errCount -eq -1) {
    $tail = ($logText -split "`r?`n" | Where-Object { $_ -ne "" } | Select-Object -Last 3) -join " | "
    Log "unparsed compile log tail: $tail"
  }
  if ($errCount -ne 0) {
    Log "COMPILE FAILED (errors=$errCount). Restoring backup; terminal untouched."
    Copy-Item $bak $mq4 -Force
    exit 1
  }
  Log "compile OK"

  $procs = @(Get-CimInstance Win32_Process -Filter "Name='terminal.exe'" | Where-Object { $_.ExecutablePath -eq $cfg.TerminalExe })
  if ($procs.Count -eq 0) { throw "no running terminal.exe matching $($cfg.TerminalExe) -- start it manually once" }
  foreach ($pr in $procs) {
    Log "stopping terminal pid $($pr.ProcessId)"
    Stop-Process -Id $pr.ProcessId -Force
  }
  Start-Sleep -Seconds 5
  Start-Process -FilePath $cfg.TerminalExe
  Log "terminal restarted; charts+EA restore from profile"

  Set-Content -Path $StampFile -Value $ea.ea.sha256 -NoNewline
  Log "deploy complete: v$($ea.ea.version)"
}
catch {
  Log "ERROR: $($_.Exception.Message)"
  exit 1
}
'@
Set-Content -Path (Join-Path $Dir "Watch-SignalTrader.ps1") -Value $watcher -Encoding Ascii
Write-Output "watcher written"

# ---- 5. scheduled task (every 10 min, only when logged on) ----
$taskName = "EA-SignalTrader-Watch"
$psExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$action = New-ScheduledTaskAction -Execute $psExe -Argument "-ExecutionPolicy Bypass -File `"$Dir\Watch-SignalTrader.ps1`"" -WorkingDirectory $Dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(11) -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Days 365)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
try { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue } catch {}
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal | Out-Null
Write-Output "scheduled task registered: $taskName (every 10 min)"

# ---- 6. run once now ----
Write-Output "--- first run ---"
& (Join-Path $Dir "Watch-SignalTrader.ps1")
Write-Output "--- done (full log: $Dir\ea-deploy.log) ---"
