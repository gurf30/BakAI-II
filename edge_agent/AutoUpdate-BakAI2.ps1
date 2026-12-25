param(
    [string]$RepoRoot = "",
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$LogFile = "C:\BakAI2_Data\logs\autoupdate.log",
    [switch]$NoTaskRestart
)

$ErrorActionPreference = "Continue"

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

function Log-Upd([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Output $line
    try { Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 } catch {}
}

function Find-RealGit {
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*WindowsApps*")) { return $cmd.Source }
    foreach ($p in @(
        "$env:ProgramFiles\Git\cmd\git.exe",
        "$env:ProgramFiles\Git\bin\git.exe",
        "${env:ProgramFiles(x86)}\Git\cmd\git.exe"
    )) {
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

function Invoke-Git([string]$GitExe, [string]$ArgsText) {
    $out = cmd /c "`"$GitExe`" -C `"$RepoRoot`" $ArgsText 2>&1"
    return [pscustomobject]@{
        ExitCode = $LASTEXITCODE
        Output   = (($out | Out-String).Trim())
    }
}

$gitExe = Find-RealGit
if (-not $gitExe) {
    Log-Upd "SKIP: git executable not found."
    exit 0
}
if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot ".git"))) {
    Log-Upd "SKIP: '$RepoRoot' is not a git repository."
    exit 0
}

# Skip pull if any active BakAI2 UI robot lock exists
$dataRoot = Split-Path -Parent (Split-Path -Parent $ConfigPath)
if ([string]::IsNullOrWhiteSpace($dataRoot) -or -not (Test-Path -LiteralPath $dataRoot)) {
    $dataRoot = "C:\BakAI2_Data"
}
$lockDir = Join-Path $dataRoot "locks"
if (Test-Path -LiteralPath $lockDir) {
    $activeLocks = Get-ChildItem -LiteralPath $lockDir -Filter "*.lock" -File -ErrorAction SilentlyContinue | Where-Object {
        ((Get-Date) - $_.LastWriteTime).TotalMinutes -lt 45
    }
    if ($activeLocks) {
        Log-Upd "DEFER: Active robot lock detected ($($activeLocks[0].Name)). Will retry next cycle."
        exit 0
    }
}

# Abort cleanly only if tracked files under edge_agent/ were modified locally
$diffTracked = Invoke-Git $gitExe "-c core.safecrlf=false diff --name-only -- edge_agent"
$dirtyEdge = @($diffTracked.Output -split '\r?\n' | Where-Object { $_ -and $_ -notlike "warning:*" -and $_.Trim() })
if ($diffTracked.ExitCode -eq 0 -and $dirtyEdge.Count -gt 0) {
    Log-Upd "SKIP: Tracked edge_agent files modified locally ($($dirtyEdge -join ', '))."
    exit 0
}

$beforeRes = Invoke-Git $gitExe "rev-parse HEAD"
$beforeSha = if ($beforeRes.ExitCode -eq 0) { $beforeRes.Output } else { "" }

$fetchRes = Invoke-Git $gitExe "fetch --quiet origin main"
if ($fetchRes.ExitCode -ne 0) {
    Log-Upd "WARN: git fetch failed (exit=$($fetchRes.ExitCode)): $($fetchRes.Output)"
    exit 1
}

$pullRes = Invoke-Git $gitExe "pull --ff-only origin main"
if ($pullRes.ExitCode -ne 0) {
    Log-Upd "WARN: git pull --ff-only failed (exit=$($pullRes.ExitCode)): $($pullRes.Output)"
    exit 1
}

$afterRes = Invoke-Git $gitExe "rev-parse HEAD"
$afterSha = if ($afterRes.ExitCode -eq 0) { $afterRes.Output } else { "" }

if (-not $beforeSha -or $beforeSha -eq $afterSha) {
    Log-Upd "OK: Already up to date ($($afterSha.Substring(0, [Math]::Min(7, $afterSha.Length))))."
    exit 0
}

$changedRes = Invoke-Git $gitExe "diff --name-only $beforeSha $afterSha"
$changedFiles = @($changedRes.Output -split '\r?\n' | Where-Object { $_ -and $_.Trim() })
Log-Upd "UPDATED: $($beforeSha.Substring(0, [Math]::Min(7, $beforeSha.Length))) -> $($afterSha.Substring(0, [Math]::Min(7, $afterSha.Length))) ($($changedFiles.Count) files)"

if ($NoTaskRestart) { exit 0 }

# If setup_scheduled_tasks.ps1 changed, refresh task definitions preserving SkipBackend choice
if ($changedFiles -contains "edge_agent/setup_scheduled_tasks.ps1") {
    $setupScript = Join-Path $RepoRoot "edge_agent\setup_scheduled_tasks.ps1"
    if (Test-Path -LiteralPath $setupScript) {
        $hasBackend = [bool](Get-ScheduledTask -TaskName "BakAI2-Backend" -ErrorAction SilentlyContinue)
        $sArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $setupScript, "-RepoRoot", $RepoRoot, "-ConfigPath", $ConfigPath, "-LogDir", (Split-Path -Parent $LogFile))
        if (-not $hasBackend) { $sArgs += "-SkipBackend" }
        Log-Upd "Refreshing scheduled tasks from updated setup_scheduled_tasks.ps1..."
        & powershell.exe @sArgs 2>&1 | ForEach-Object { Log-Upd "$_" }
    }
}

# If Edge_JobRunner.ps1 changed, restart BakAI2-JobRunner cleanly only if no child job is running
if ($changedFiles -contains "edge_agent/Edge_JobRunner.ps1") {
    $jrTask = Get-ScheduledTask -TaskName "BakAI2-JobRunner" -ErrorAction SilentlyContinue
    if ($jrTask) {
        $busyProc = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object {
            $_.CommandLine -and ($_.CommandLine -like "*BakAI2_Data\jobs\*" -or $_.CommandLine -like "*Run-AfimilkLactation*" -or $_.CommandLine -like "*Bakai2_*")
        }
        if (-not $busyProc) {
            Log-Upd "Restarting BakAI2-JobRunner to load updated Edge_JobRunner.ps1..."
            Stop-ScheduledTask -TaskName "BakAI2-JobRunner" -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
            Start-ScheduledTask -TaskName "BakAI2-JobRunner" -ErrorAction SilentlyContinue
        } else {
            Log-Upd "DEFER JobRunner restart: active child job detected."
        }
    }
}

# If backend or ingestion Python files changed and BakAI2-Backend task exists, restart it cleanly
$pyChanged = @($changedFiles | Where-Object { $_ -like "backend/*" -or $_ -like "ingestion/*" })
if ($pyChanged.Count -gt 0) {
    $beTask = Get-ScheduledTask -TaskName "BakAI2-Backend" -ErrorAction SilentlyContinue
    if ($beTask) {
        Log-Upd "Restarting BakAI2-Backend to load updated Python modules ($($pyChanged.Count) files)..."
        Stop-ScheduledTask -TaskName "BakAI2-Backend" -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
        Start-ScheduledTask -TaskName "BakAI2-Backend" -ErrorAction SilentlyContinue
    }
}

exit 0
