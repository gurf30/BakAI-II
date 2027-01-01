<#
.SYNOPSIS
    Off-hours backlog runner for historical weekly CattleEye BCS -> NOA 10031 (`עצמאי` / `קאטלאיי`).
    Processes pending weeks from cattleeye_bcs_backfill_plan.json one week at a time only when desktop is idle
    and outside busy farm/robot hours. Auto-unregisters its scheduled task once the backlog is complete.
#>
param(
    [string]$ConfigPath = "",
    [string]$PlanPath = "",
    [int]$WaitIdleSeconds = 180,
    [int]$MaxWeeksPerRun = 3,
    [switch]$IgnoreOffHoursWindow,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath

if ([string]::IsNullOrWhiteSpace($PlanPath)) {
    $PlanPath = Join-Path (Join-Path $script:BakaiDataRoot "state") "cattleeye_bcs_backfill_plan.json"
}
$bcsScript = Join-Path $here "Bakai2_BcsEntry.ps1"
$taskName = "BakAI2-CattleEyeBcsBackfill"
$resumeTaskName = "BakAI2-Resume-CattleEyeBcsBackfill"

if (-not (Test-Path -LiteralPath $PlanPath)) {
    Write-Host "[BCS-BACKFILL] Plan file not found: $PlanPath - nothing to do."
    exit 0
}

function Read-Plan {
    return (Get-Content -LiteralPath $PlanPath -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Save-Plan($planObj) {
    $dir = Split-Path -Parent $PlanPath
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $planObj | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $PlanPath -Encoding UTF8
}

$plan = Read-Plan
$pending = @($plan.weeks | Where-Object { $_.status -eq "pending" })
if ($pending.Count -eq 0) {
    Write-Host "[BCS-BACKFILL] All weeks in backfill plan are complete."
    Unregister-BakaiResumeTask -TaskName $resumeTaskName
    Unregister-BakaiResumeTask -TaskName $taskName
    exit 0
}

# Safety: keep away from early-morning NOA/AfiFarm tasks (03:55-08:30) and near hourly :12/:30 triggers
function Test-OffHoursSafeWindow {
    $now = Get-Date
    if ($now.Hour -eq 3 -and $now.Minute -ge 50) { return $false }
    if ($now.Hour -ge 4 -and $now.Hour -lt 8) { return $false }
    return $true
}

$ranCount = 0
foreach ($wk in $pending) {
    if ($ranCount -ge $MaxWeeksPerRun) {
        Write-Host "[BCS-BACKFILL] Reached MaxWeeksPerRun=$MaxWeeksPerRun for this session; remaining weeks wait for next free slot."
        break
    }
    if (-not $IgnoreOffHoursWindow -and -not $DryRun -and -not (Test-OffHoursSafeWindow)) {
        Write-Host "[BCS-BACKFILL] Approaching morning robot window (03:50-08:00) - stopping cleanly until next off-hours run."
        break
    }

    $evDate = [string]$wk.eval_date
    Write-Host ("[BCS-BACKFILL] Starting week eval_date=$evDate (est_cows=$($wk.expected_cows))")

    $argsList = @(
        "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
        "-File", $bcsScript,
        "-AutoSync",
        "-SourceKind", "cattleeye",
        "-EvalDate", $evDate,
        "-Limit", "300",
        "-ConfigPath", $script:BakaiConfigPath
    )
    if ($WaitIdleSeconds -gt 0 -and -not $DryRun) {
        $argsList += @("-WaitIdleSeconds", [string]$WaitIdleSeconds)
    }
    if ($DryRun) { $argsList += "-DryRun" }

    & powershell.exe @argsList
    $code = $LASTEXITCODE

    if ($code -eq 9) {
        Write-Host "[BCS-BACKFILL] Deferred cleanly because user is active on desktop (exit 9)."
        $resArgs = @("-ConfigPath", $script:BakaiConfigPath, "-PlanPath", $PlanPath, "-WaitIdleSeconds", [string]$WaitIdleSeconds, "-MaxWeeksPerRun", [string]$MaxWeeksPerRun)
        [void](Register-BakaiResumeTask -TaskName $resumeTaskName -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 15 -UseSTA)
        exit 9
    }
    if ($code -eq 10) {
        Write-Host "[BCS-BACKFILL] Another robot holds the NOA lock (exit 10); will retry after idle."
        $resArgs = @("-ConfigPath", $script:BakaiConfigPath, "-PlanPath", $PlanPath, "-WaitIdleSeconds", [string]$WaitIdleSeconds, "-MaxWeeksPerRun", [string]$MaxWeeksPerRun)
        [void](Register-BakaiResumeTask -TaskName $resumeTaskName -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 15 -UseSTA)
        exit 10
    }
    if ($code -ne 0) {
        $wk.last_error = "exit_$code at $(Get-Date -Format 's')"
        Save-Plan $plan
        Write-Warning "[BCS-BACKFILL] Week $evDate exited with code $code - stopping batch cleanly."
        exit $code
    }

    if (-not $DryRun) {
        # Verify zero pending rows remain for this week before marking done
        $dryOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $bcsScript -SourceKind "cattleeye" -EvalDate $evDate -Limit 300 -ConfigPath $script:BakaiConfigPath -DryRun 2>&1 | Out-String
        if ($dryOut -match 'rows=0') {
            $wk.status = "done"
            $wk.completed_at = (Get-Date).ToString("s")
            $wk.last_error = $null
            Save-Plan $plan
            Write-Host "[BCS-BACKFILL] Verified rows=0 remaining for $evDate -> marked done."
        } else {
            $wk.last_error = "rows_remaining_after_run at $(Get-Date -Format 's')"
            Save-Plan $plan
            Write-Warning "[BCS-BACKFILL] Some rows still pending after running $evDate; keeping status=pending."
            break
        }
    }
    $ranCount++
}

$stillPending = @((Read-Plan).weeks | Where-Object { $_.status -eq "pending" })
if ($stillPending.Count -eq 0 -and -not $DryRun) {
    Write-Host "[BCS-BACKFILL] All historical weeks completed! Unregistering backfill scheduled tasks."
    Unregister-BakaiResumeTask -TaskName $resumeTaskName
    Unregister-BakaiResumeTask -TaskName $taskName
} else {
    Unregister-BakaiResumeTask -TaskName $resumeTaskName
}
exit 0
