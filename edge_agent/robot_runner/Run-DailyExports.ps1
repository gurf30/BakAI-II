param(
    [string]$ExportDir = "",
    [string]$ConfigPath = ""
)

$reports = @(
    @{ Name = "HerdData"; Script = "Bakai2_HerdData.ps1"; Args = @() },
    @{ Name = "AllEvents"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "AllEvents") },
    @{ Name = "DiagTreat"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "DiagTreat") },
    @{ Name = "Insem"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "Insem") },
    @{ Name = "Calvings"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "Calvings") },
    @{ Name = "Abortions"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "Abortions") },
    @{ Name = "DryOff"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "DryOff") },
    @{ Name = "Exits"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "Exits") },
    @{ Name = "MilkReviews"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "MilkReviews") },
    @{ Name = "VetVisits"; Script = "Bakai2_Export.ps1"; Args = @("-Report", "VetVisits") },
    @{ Name = "MilkDaily"; Script = "Bakai2_MilkDaily.ps1"; Args = @(
        "-FromDate", (Get-Date).AddDays(-7).ToString("yyyy-MM-dd"),
        "-ToDate", (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
    ) },
    @{ Name = "ProductionPlan"; Script = "Bakai2_ProductionPlan.ps1"; Args = @(
        "-Years", "$((Get-Date).Year),$(((Get-Date).Year + 1))"
    ) }
)

$runner = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $runner "Bakai2_Paths.ps1")
$__batchFlag = Enter-BakaiBatchApprovalScope
$summary = New-Object System.Collections.Generic.List[string]
$humanAbort = $false
foreach ($item in $reports) {
    $path = Join-Path $runner $item.Script
    Write-Host "=== $($item.Name) ==="
    $argsForChild = @($item.Args)
    if ($ExportDir) { $argsForChild += @("-ExportDir", $ExportDir) }
    if ($ConfigPath) { $argsForChild += @("-ConfigPath", $ConfigPath) }
    & powershell -NoProfile -ExecutionPolicy Bypass -File $path @argsForChild
    $code = $LASTEXITCODE
    $summary.Add("$($item.Name)=$code")
    Write-Host "=== $($item.Name) exit $code ==="
    if ($code -eq 9) {
        $humanAbort = $true
        break
    }
}
Write-Host ("DAILY " + ($summary -join " "))
if ($humanAbort) {
    Exit-BakaiBatchApprovalScope $__batchFlag
    $resArgs = @()
    if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
    if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
    [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-DailyExports" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
    exit 9
}
$autoBfScript = Join-Path $runner "Run-AutoHistoryBackfill.ps1"
if (Test-Path -LiteralPath $autoBfScript) {
    Write-Host "=== AutoHistoryBackfill ==="
    $bfArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $autoBfScript)
    if ($ExportDir) { $bfArgs += @("-ExportDir", $ExportDir) }
    if ($ConfigPath) { $bfArgs += @("-ConfigPath", $ConfigPath) }
    & powershell @bfArgs
    $bfCode = $LASTEXITCODE
    $summary.Add("AutoHistoryBackfill=$bfCode")
    Write-Host "=== AutoHistoryBackfill exit $bfCode ==="
    if ($bfCode -eq 9) { Exit-BakaiBatchApprovalScope $__batchFlag; exit 9 }
}
Exit-BakaiBatchApprovalScope $__batchFlag
Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-DailyExports"
if (@($summary | Where-Object { $_ -notlike "*=0" }).Count -gt 0) { exit 1 }
exit 0
