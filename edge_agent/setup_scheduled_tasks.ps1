param(
    [string]$RepoRoot = "",
    [string]$DailyTime = "06:00",
    [int]$EdgeIntervalMinutes = 5,
    [int]$VetWatchIntervalHours = 2,
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$LogDir = "C:\BakAI2_Data\logs",
    [string]$PythonExe = "",
    [switch]$SkipBackend,
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"

$DailyTaskName = "BakAI2-DailyExports"
$HerdAllTaskName = "BakAI2-HerdAllWeekly"
$EstimatesTaskName = "BakAI2-EstimatesWeekly"
$EdgeTaskName = "BakAI2-EdgeAgent"
$BackendTaskName = "BakAI2-Backend"
$VetWatchTaskName = "BakAI2-VetVisitWatch"
$MilkReviewTaskName = "BakAI2-MilkReviewSync"
$CattleEyeTaskName = "BakAI2-CattleEyeSync"
$CattleEyeBcsWeeklyTaskName = "BakAI2-CattleEyeBcsWeekly"
$RuminationHourlyTaskName = "BakAI2-AfimilkRuminationHourly"
$JobRunnerTaskName = "BakAI2-JobRunner"
$AutoUpdateTaskName = "BakAI2-AutoUpdate"

if ($Unregister) {
    foreach ($name in @($DailyTaskName, $HerdAllTaskName, $EstimatesTaskName, $EdgeTaskName, $BackendTaskName, $VetWatchTaskName, $MilkReviewTaskName, $CattleEyeTaskName, $CattleEyeBcsWeeklyTaskName, $RuminationHourlyTaskName, $JobRunnerTaskName, $AutoUpdateTaskName)) {
        $existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if ($existing) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "[REMOVED] Scheduled task '$name'"
        } else {
            Write-Host "[SKIP] Scheduled task '$name' not found"
        }
    }
    exit 0
}

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path

$DailyScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-DailyExports.ps1"
$HerdAllScript = Join-Path $RepoRoot "edge_agent\robot_runner\Bakai2_HerdDataAll.ps1"
$EstimatesScript = Join-Path $RepoRoot "edge_agent\robot_runner\Bakai2_EstimatesExport.ps1"
$VetSyncScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-VetVisitSync.ps1"
$MilkReviewSyncScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-MilkReviewSync.ps1"
$RuminationHourlyScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-AfimilkRumination.ps1"
$EdgeScript = Join-Path $RepoRoot "edge_agent\bakai_edge_agent.py"
$CattleEyeScript = Join-Path $RepoRoot "edge_agent\cattleeye_fetcher.py"
$CattleEyeBcsWeeklyScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-CattleEyeBcsWeekly.ps1"
$BackendScript = Join-Path $RepoRoot "backend\run_backend_silent.py"
$JobRunnerScript = Join-Path $RepoRoot "edge_agent\Edge_JobRunner.ps1"
$AutoUpdateScript = Join-Path $RepoRoot "edge_agent\AutoUpdate-BakAI2.ps1"
$HiddenVbs = Join-Path $RepoRoot "edge_agent\Run-HiddenPowerShell.vbs"

if (-not (Test-Path -LiteralPath $DailyScript)) {
    throw "Missing daily export script: $DailyScript"
}
if (-not (Test-Path -LiteralPath $HerdAllScript)) {
    throw "Missing full herd export script: $HerdAllScript"
}
if (-not (Test-Path -LiteralPath $VetSyncScript)) {
    throw "Missing vet visit sync script: $VetSyncScript"
}
if (-not (Test-Path -LiteralPath $MilkReviewSyncScript)) {
    throw "Missing milk review sync script: $MilkReviewSyncScript"
}
if (-not (Test-Path -LiteralPath $EdgeScript)) {
    throw "Missing edge agent script: $EdgeScript"
}
if (-not (Test-Path -LiteralPath $CattleEyeScript)) {
    throw "Missing CattleEye fetcher script: $CattleEyeScript"
}
if (-not (Test-Path -LiteralPath $BackendScript)) {
    throw "Missing silent backend launcher: $BackendScript"
}

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        throw "Python executable not found in PATH. Pass -PythonExe explicitly."
    }
    $PythonExe = $pyCmd.Source
}
if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "Python executable not found at: $PythonExe"
}
$PythonWExe = Join-Path (Split-Path -Parent $PythonExe) "pythonw.exe"
if (-not (Test-Path -LiteralPath $PythonWExe)) {
    $PythonWExe = $PythonExe
}

if ($EdgeIntervalMinutes -lt 1 -or $EdgeIntervalMinutes -gt 1440) {
    throw "EdgeIntervalMinutes must be between 1 and 1440 (got $EdgeIntervalMinutes)"
}

$parsedDailyTime = [datetime]::ParseExact($DailyTime, "HH:mm", [System.Globalization.CultureInfo]::InvariantCulture)

if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$DailyLog = Join-Path $LogDir "daily_exports.log"
$EdgeLog = Join-Path $LogDir "edge_agent.log"
$BackendLog = Join-Path $LogDir "backend.log"

$Principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

function New-SilentPsTaskAction {
    param(
        [Parameter(Mandatory = $true)][string]$PsArguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory
    )
    if (Test-Path -LiteralPath $HiddenVbs) {
        return New-ScheduledTaskAction `
            -Execute "wscript.exe" `
            -Argument "//B //Nologo `"$HiddenVbs`" $PsArguments" `
            -WorkingDirectory $WorkingDirectory
    }
    return New-ScheduledTaskAction `
        -Execute "powershell.exe" `
        -Argument $PsArguments `
        -WorkingDirectory $WorkingDirectory
}

# 1. Daily NOA Exports (requires interactive desktop session for NOA + Excel GUI)
$DailyCmd = "& { & '$DailyScript' -ConfigPath '$ConfigPath' *>> '$DailyLog'; exit `$LASTEXITCODE }"
$DailyAction = New-SilentPsTaskAction `
    -PsArguments "-NoProfile -ExecutionPolicy Bypass -Command `"$DailyCmd`"" `
    -WorkingDirectory (Split-Path -Parent $DailyScript)

$DailyTrigger = New-ScheduledTaskTrigger -Daily -At $parsedDailyTime.ToString("HH:mm")
$DailySettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $DailyTaskName `
    -Action $DailyAction `
    -Trigger $DailyTrigger `
    -Principal $Principal `
    -Settings $DailySettings `
    -Description "BakAI-II automated daily NOA exports (Run-DailyExports.ps1)" `
    -Force | Out-Null

# 2. Edge Uploader Agent (polls staging/export folders and uploads to BakAI-II backend cleanly via pythonw.exe with zero console window)
$EdgeAction = New-ScheduledTaskAction `
    -Execute $PythonWExe `
    -Argument "`"$EdgeScript`" --log-file `"$EdgeLog`"" `
    -WorkingDirectory $RepoRoot

$EdgeTrigger = New-ScheduledTaskTrigger `
    -Once `
    -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $EdgeIntervalMinutes)

$EdgeSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $EdgeTaskName `
    -Action $EdgeAction `
    -Trigger $EdgeTrigger `
    -Principal $Principal `
    -Settings $EdgeSettings `
    -Description "BakAI-II edge agent uploader cycle (bakai_edge_agent.py)" `
    -Force | Out-Null

# 3. Persistent Core Backend API (uvicorn on 127.0.0.1:8000, skipped for cloud-only farms)
if ($SkipBackend) {
    $existingBe = Get-ScheduledTask -TaskName $BackendTaskName -ErrorAction SilentlyContinue
    if ($existingBe) { Unregister-ScheduledTask -TaskName $BackendTaskName -Confirm:$false }
    Write-Host "[SKIP] Skipped local '$BackendTaskName' scheduled task (-SkipBackend)"
} else {
    $BackendAction = New-ScheduledTaskAction `
        -Execute $PythonWExe `
        -Argument "`"$BackendScript`" --host 127.0.0.1 --port 8000 --log-file `"$BackendLog`"" `
        -WorkingDirectory $RepoRoot

    $BackendTrigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $BackendSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $BackendTaskName `
        -Action $BackendAction `
        -Trigger $BackendTrigger `
        -Principal $Principal `
        -Settings $BackendSettings `
        -Description "BakAI-II Core FastAPI backend (127.0.0.1:8000)" `
        -Force | Out-Null
}

# 4. Intra-week Vet Visit Detail Watcher (checks every N hours for new/changed vet visits)
# Note: Run-VetVisitSync.ps1 writes its own log file; outer redirection would lock the same file.
$VetWatchCmd = "& { & '$VetSyncScript' -ConfigPath '$ConfigPath'; exit `$LASTEXITCODE }"
$VetWatchAction = New-SilentPsTaskAction `
    -PsArguments "-NoProfile -ExecutionPolicy Bypass -Command `"$VetWatchCmd`"" `
    -WorkingDirectory (Split-Path -Parent $VetSyncScript)

$vetAnchor = (Get-Date).Date.AddHours(8).AddMinutes(30)
while ($vetAnchor -lt (Get-Date).AddMinutes(2)) { $vetAnchor = $vetAnchor.AddHours($VetWatchIntervalHours) }
$VetWatchTrigger = New-ScheduledTaskTrigger `
    -Once `
    -At $vetAnchor `
    -RepetitionInterval (New-TimeSpan -Hours $VetWatchIntervalHours)

$VetWatchSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $VetWatchTaskName `
    -Action $VetWatchAction `
    -Trigger $VetWatchTrigger `
    -Principal $Principal `
    -Settings $VetWatchSettings `
    -Description "BakAI-II intra-week planned vet visit detail watcher (every ${VetWatchIntervalHours}h)" `
    -Force | Out-Null

# 5. Weekly Full Herd (All Cattle: Active + Exited + Pension) on Sundays at 05:30
$HerdAllLog = Join-Path $LogDir "herd_all_weekly.log"
$HerdAllCmd = "& { & '$HerdAllScript' -ConfigPath '$ConfigPath' *>> '$HerdAllLog'; exit `$LASTEXITCODE }"
$HerdAllAction = New-SilentPsTaskAction `
    -PsArguments "-NoProfile -ExecutionPolicy Bypass -Command `"$HerdAllCmd`"" `
    -WorkingDirectory (Split-Path -Parent $HerdAllScript)

$HerdAllTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "05:30"
$HerdAllSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 45) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $HerdAllTaskName `
    -Action $HerdAllAction `
    -Trigger $HerdAllTrigger `
    -Principal $Principal `
    -Settings $HerdAllSettings `
    -Description "BakAI-II weekly full NOA herd export (active + exited + pension)" `
    -Force | Out-Null

# 5b. Automated NOA Genetic Breeding Estimates export (Cows + Bulls) twice weekly (Sun & Wed 05:05)
if (Test-Path -LiteralPath $EstimatesScript) {
    $EstimatesLog = Join-Path $LogDir "estimates_export.log"
    $EstimatesCmd = "& { & '$EstimatesScript' -Only both -ConfigPath '$ConfigPath' *>> '$EstimatesLog'; exit `$LASTEXITCODE }"
    $EstimatesAction = New-SilentPsTaskAction `
        -PsArguments "-NoProfile -ExecutionPolicy Bypass -Command `"$EstimatesCmd`"" `
        -WorkingDirectory (Split-Path -Parent $EstimatesScript)

    $EstimatesTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday,Wednesday -At "05:05"
    $EstimatesSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 35) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $EstimatesTaskName `
        -Action $EstimatesAction `
        -Trigger $EstimatesTrigger `
        -Principal $Principal `
        -Settings $EstimatesSettings `
        -Description "BakAI-II automated NOA breeding estimates export (cows & bulls) -> cow_pedigree_merits + bull_catalog" `
        -Force | Out-Null
}

# 6. Rolling W234 Milk Review Detail Sync at 07:10 (outside 05:50-06:20 and :25-:35)
$MilkReviewCmd = "& { & '$MilkReviewSyncScript' -ConfigPath '$ConfigPath'; exit `$LASTEXITCODE }"
$MilkReviewAction = New-SilentPsTaskAction `
    -PsArguments "-NoProfile -ExecutionPolicy Bypass -Command `"$MilkReviewCmd`"" `
    -WorkingDirectory (Split-Path -Parent $MilkReviewSyncScript)

$MilkReviewTrigger = New-ScheduledTaskTrigger -Daily -At "07:10"
$MilkReviewSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 45) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $MilkReviewTaskName `
    -Action $MilkReviewAction `
    -Trigger $MilkReviewTrigger `
    -Principal $Principal `
    -Settings $MilkReviewSettings `
    -Description "BakAI-II daily rolling check & export for new W234 milk reviews (outside 06:00 and :25-:35)" `
    -Force | Out-Null

# 7. CattleEye Mobility & BCS Cloud Sync (08:15 and 19:15 daily via pythonw.exe; cleanly skips if farm has no CattleEye creds)
$CattleEyeLog = Join-Path $LogDir "cattleeye_sync.log"
$CattleEyeAction = New-ScheduledTaskAction `
    -Execute $PythonWExe `
    -Argument "`"$CattleEyeScript`" --if-configured --auto-sync --config `"$ConfigPath`" --log-file `"$CattleEyeLog`"" `
    -WorkingDirectory $RepoRoot

$ceTriggerMorning = New-ScheduledTaskTrigger -Daily -At "08:15"
$ceTriggerEvening = New-ScheduledTaskTrigger -Daily -At "19:15"
$CattleEyeSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $CattleEyeTaskName `
    -Action $CattleEyeAction `
    -Trigger @($ceTriggerMorning, $ceTriggerEvening) `
    -Principal $Principal `
    -Settings $CattleEyeSettings `
    -Description "BakAI-II automated CattleEye mobility/BCS sync (08:15 & 19:15, skips cleanly if unconfigured)" `
    -Force | Out-Null

# 7b. Weekly Off-Hours CattleEye BCS -> NOA 10031 Entry (Sundays at 04:15 when PC is idle)
if (Test-Path -LiteralPath $CattleEyeBcsWeeklyScript) {
    $CeBcsLog = Join-Path $LogDir "cattleeye_bcs_weekly.log"
    $CeBcsCmd = "& { & '$CattleEyeBcsWeeklyScript' -ConfigPath '$ConfigPath' *>> '$CeBcsLog'; exit `$LASTEXITCODE }"
    $CeBcsAction = New-SilentPsTaskAction `
        -PsArguments "-NoProfile -STA -ExecutionPolicy Bypass -Command `"$CeBcsCmd`"" `
        -WorkingDirectory (Split-Path -Parent $CattleEyeBcsWeeklyScript)

    $CeBcsTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "04:15"
    $CeBcsSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $CattleEyeBcsWeeklyTaskName `
        -Action $CeBcsAction `
        -Trigger $CeBcsTrigger `
        -Principal $Principal `
        -Settings $CeBcsSettings `
        -Description "BakAI-II weekly off-hours CattleEye BCS entry into NOA 10031 (Sundays 04:15)" `
        -Force | Out-Null
}

# 8. Interactive Remote JobRunner (hidden desktop session polling /api/robot/jobs/next every 10s)
if (Test-Path -LiteralPath $JobRunnerScript) {
    $JobRunnerAction = New-SilentPsTaskAction `
        -PsArguments "-NoProfile -WindowStyle Hidden -STA -ExecutionPolicy Bypass -File `"$JobRunnerScript`" -ConfigPath `"$ConfigPath`"" `
        -WorkingDirectory $RepoRoot

    $JobRunnerLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $JobRunnerWatch = New-ScheduledTaskTrigger `
        -Once `
        -At ((Get-Date).AddMinutes(1)) `
        -RepetitionInterval (New-TimeSpan -Minutes 5)
    $JobRunnerSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 5 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $JobRunnerTaskName `
        -Action $JobRunnerAction `
        -Trigger @($JobRunnerLogon, $JobRunnerWatch) `
        -Principal $Principal `
        -Settings $JobRunnerSettings `
        -Description "BakAI-II interactive remote robot job runner (Edge_JobRunner.ps1)" `
        -Force | Out-Null

    Start-ScheduledTask -TaskName $JobRunnerTaskName -ErrorAction SilentlyContinue
}

# 9. Automatic Safe Git Sync every 6 hours (03:15, 09:15, 15:15, 21:15) so fixes propagate to all farms
if (Test-Path -LiteralPath $AutoUpdateScript) {
    $AutoUpdateLog = Join-Path $LogDir "autoupdate.log"
    $AutoUpdateAction = New-SilentPsTaskAction `
        -PsArguments "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AutoUpdateScript`" -RepoRoot `"$RepoRoot`" -ConfigPath `"$ConfigPath`" -LogFile `"$AutoUpdateLog`"" `
        -WorkingDirectory $RepoRoot

    $auAnchor = (Get-Date).Date.AddHours(3).AddMinutes(15)
    if ($auAnchor -lt (Get-Date)) { $auAnchor = $auAnchor.AddHours(6) }
    while ($auAnchor -lt (Get-Date)) { $auAnchor = $auAnchor.AddHours(6) }
    $AutoUpdateTrigger = New-ScheduledTaskTrigger `
        -Once `
        -At $auAnchor `
        -RepetitionInterval (New-TimeSpan -Hours 6)

    $AutoUpdateSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $AutoUpdateTaskName `
        -Action $AutoUpdateAction `
        -Trigger $AutoUpdateTrigger `
        -Principal $Principal `
        -Settings $AutoUpdateSettings `
        -Description "BakAI-II automatic safe git pull (--ff-only) every 6h so robot fixes propagate across all farms" `
        -Force | Out-Null
}

# 10. Hourly AfiFarm Heat-Graph/Rumination export for active DISTRESS + READY_INSEM alert cows
if (Test-Path -LiteralPath $RuminationHourlyScript) {
    $RuminationHourlyLog = Join-Path $LogDir "afimilk_rumination_hourly.log"
    $RuminationHourlyCmd = "& { & '$RuminationHourlyScript' -FromAlerts -ConfigPath '$ConfigPath' *>> '$RuminationHourlyLog'; exit `$LASTEXITCODE }"
    $RuminationHourlyAction = New-SilentPsTaskAction `
        -PsArguments "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$RuminationHourlyCmd`"" `
        -WorkingDirectory (Split-Path -Parent $RuminationHourlyScript)

    $rumAnchor = (Get-Date).Date.AddHours((Get-Date).Hour).AddHours(1).AddMinutes(12)
    $RuminationHourlyTrigger = New-ScheduledTaskTrigger `
        -Once `
        -At $rumAnchor `
        -RepetitionInterval (New-TimeSpan -Hours 1)

    $RuminationHourlySettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
        -MultipleInstances IgnoreNew

    Register-ScheduledTask `
        -TaskName $RuminationHourlyTaskName `
        -Action $RuminationHourlyAction `
        -Trigger $RuminationHourlyTrigger `
        -Principal $Principal `
        -Settings $RuminationHourlySettings `
        -Description "BakAI-II hourly AfiFarm heat-graph export for active distress & heat cows (skips if busy or empty)" `
        -Force | Out-Null
}

# Ensure persistent backend task is running when enabled
if (-not $SkipBackend) {
    Start-ScheduledTask -TaskName $BackendTaskName -ErrorAction SilentlyContinue
}

Write-Host "=== BakAI-II Scheduled Tasks Configured ==="
$allTasks = @($DailyTaskName, $HerdAllTaskName, $EdgeTaskName, $VetWatchTaskName, $MilkReviewTaskName, $CattleEyeTaskName)
if (Test-Path -LiteralPath $EstimatesScript) { $allTasks += $EstimatesTaskName }
if (Test-Path -LiteralPath $RuminationHourlyScript) { $allTasks += $RuminationHourlyTaskName }
if (Test-Path -LiteralPath $JobRunnerScript) { $allTasks += $JobRunnerTaskName }
if (Test-Path -LiteralPath $AutoUpdateScript) { $allTasks += $AutoUpdateTaskName }
if (-not $SkipBackend) { $allTasks += $BackendTaskName }
Get-ScheduledTask -TaskName $allTasks | ForEach-Object {
    $info = Get-ScheduledTaskInfo -TaskName $_.TaskName
    Write-Host ("Task: {0} | State: {1} | NextRunTime: {2}" -f $_.TaskName, $_.State, $info.NextRunTime)
}
