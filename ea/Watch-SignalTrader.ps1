# Watch-SignalTrader.ps1 -- MT4 EA auto-deploy watcher (runs on the terminal PC).
#
# Polls the dashboard for the current SignalTrader.mq4. On a new sha256:
#   1. backs up the live .mq4/.ex4, writes the new source
#   2. compiles via MetaEditor CLI
#   3. on success restarts ONLY the configured terminal instance
#      (charts + attached EA auto-restore from the saved profile)
#   4. on compile failure restores the backup and changes nothing
#
# Setup (one time):
#   1. Copy this file anywhere on the PC (e.g. C:\EA-Deploy\).
#   2. Fill in the CONFIG block below:
#      - $DataFolder  : this terminal's data folder (MT4 -> File -> Open Data
#                       Folder, e.g. ...\Terminal\1A2B3C4D5E6F7890...).
#      - $TerminalExe : this instance's terminal.exe (match by full path, so
#                       other MT4 instances are never touched).
#      - $ApiKey      : dashboard INGEST_API_KEY value.
#   3. Run once manually to verify, then create a Scheduled Task
#      (every 10 min): powershell.exe -ExecutionPolicy Bypass -File C:\EA-Deploy\Watch-SignalTrader.ps1
#
# The terminal account stays logged in across restarts; AutoTrading must stay
# enabled. A restart costs ~30s of ticks -- the EA backfills the gap on launch.

# ---------------- CONFIG ----------------
$DashboardUrl = "https://trading-dashboard.nexvision.cc"
$ApiKey       = "PASTE_INGEST_API_KEY_HERE"
$DataFolder   = "PASTE_DATA_FOLDER_HERE"   # e.g. $env:APPDATA + "\MetaQuotes\Terminal\<HASH>"
$TerminalExe  = "PASTE_TERMINAL_EXE_HERE"  # e.g. "C:\Program Files\MT4\terminal.exe"
$EaName       = "SignalTrader"
# ----------------------------------------

$ErrorActionPreference = "Stop"
$StampFile = Join-Path $PSScriptRoot "ea-sha.txt"
$LogFile   = Join-Path $PSScriptRoot "ea-deploy.log"

function Log($msg) {
  $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $msg"
  Add-Content -Path $LogFile -Value $line
  Write-Output $line
}

try {
  $headers = @{ "X-API-Key" = $ApiKey }
  $ea = Invoke-RestMethod -Uri "$DashboardUrl/api/ea" -Headers $headers -TimeoutSec 30
  if (-not $ea.success) { Log "server error: $($ea.error)"; exit 1 }

  $stamp = ""
  if (Test-Path $StampFile) { $stamp = (Get-Content $StampFile -Raw).Trim() }
  if ($stamp -eq $ea.ea.sha256) { exit 0 }  # already current

  Log "new EA v$($ea.ea.version) sha=$($ea.ea.sha256.Substring(0,12))... (was $($stamp.Substring(0,[Math]::Min(12,$stamp.Length))))"

  $expertsDir = Join-Path $DataFolder "MQL4\Experts"
  $mq4 = Join-Path $expertsDir "$EaName.mq4"
  $ex4 = Join-Path $expertsDir "$EaName.ex4"
  $bak = "$mq4.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
  if (Test-Path $mq4) { Copy-Item $mq4 $bak; Log "backup: $bak" }
  if (Test-Path $ex4) { Copy-Item $ex4 "$bak.ex4" }

  [IO.File]::WriteAllText($mq4, $ea.ea.source, [Text.Encoding]::UTF8)
  Log "source written ($($ea.ea.bytes) bytes)"

  $metaeditor = Join-Path (Split-Path $TerminalExe -Parent) "metaeditor.exe"
  if (-not (Test-Path $metaeditor)) { throw "metaeditor.exe not found next to $TerminalExe" }
  $compileLog = Join-Path $PSScriptRoot "compile.log"
  $p =   Start-Process -FilePath $metaeditor -ArgumentList "/compile:`"$mq4`"", "/log:`"$compileLog`"" -WindowStyle Hidden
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

  # Restart ONLY this instance (matched by exe full path).
  $procs = Get-CimInstance Win32_Process -Filter "Name='terminal.exe'" | Where-Object { $_.ExecutablePath -eq $TerminalExe }
  if (-not $procs) { throw "no running terminal.exe matching $TerminalExe -- start it manually once" }
  foreach ($pr in $procs) {
    Log "stopping terminal pid $($pr.ProcessId)"
    Stop-Process -Id $pr.ProcessId -Force
  }
  Start-Sleep -Seconds 5
  Start-Process -FilePath $TerminalExe
  Log "terminal restarted; charts+EA restore from profile"

  Set-Content -Path $StampFile -Value $ea.ea.sha256 -NoNewline
  Log "deploy complete: v$($ea.ea.version)"
}
catch {
  Log "ERROR: $($_.Exception.Message)"
  exit 1
}
