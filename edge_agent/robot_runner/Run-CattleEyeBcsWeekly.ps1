<#
.SYNOPSIS
    Weekly off-hours launcher for CattleEye BCS -> NOA 10031 (`עצמאי` / `קאטלאיי`).
    Skips safely if another NOA/AfiFarm desktop robot is active or the desktop is currently busy.
#>
param(
    [string]$ConfigPath = "",
    [int]$WaitIdleSeconds = 180,
    [switch]$DryRun,
    [switch]$TestOne
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath

$bcsScript = Join-Path $here "Bakai2_BcsEntry.ps1"
if (-not (Test-Path -LiteralPath $bcsScript)) {
    [Console]::Error.WriteLine("Missing BCS entry robot script: $bcsScript")
    exit 1
}

$argsList = @(
    "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
    "-File", $bcsScript,
    "-AutoSync",
    "-SourceKind", "cattleeye",
    "-ConfigPath", $script:BakaiConfigPath
)
if ($WaitIdleSeconds -gt 0 -and -not $DryRun) {
    $argsList += @("-WaitIdleSeconds", [string]$WaitIdleSeconds)
}
if ($DryRun) { $argsList += "-DryRun" }
if ($TestOne) { $argsList += "-TestOne" }

& powershell.exe @argsList
$code = $LASTEXITCODE
if ($code -eq 9) {
    Write-Host "[BCS-WEEKLY] Deferred cleanly because user was active on desktop (exit 9)."
    $resArgs = @("-ConfigPath", $script:BakaiConfigPath, "-WaitIdleSeconds", [string]$WaitIdleSeconds)
    [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-CattleEyeBcsWeekly" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 15)
    exit 9
}
if ($code -eq 0) {
    Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-CattleEyeBcsWeekly"
}
exit $code
