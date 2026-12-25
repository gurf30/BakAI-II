param(
    [string]$FarmId = "",
    [string]$BackendUrl = "",
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$StateFile = "",
    [string]$LogFile = "",
    [string]$PythonExe = "",
    [switch]$IncludeReferenceTables,
    [switch]$IncludeAfimilkHistory
)

$ErrorActionPreference = "Stop"
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $RunnerDir "..\..")).Path
$HerdAllScript = Join-Path $RunnerDir "Bakai2_HerdDataAll.ps1"
$GenericExportScript = Join-Path $RunnerDir "Bakai2_GenericExport.ps1"
$AfimilkLactScript = Join-Path $RunnerDir "Run-AfimilkLactation.ps1"
$EdgeScript = Join-Path $RepoRoot "edge_agent\bakai_edge_agent.py"
. (Join-Path $RunnerDir "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath

if ([string]::IsNullOrWhiteSpace($FarmId)) { $FarmId = [string]$script:BakaiFarmId }
if ([string]::IsNullOrWhiteSpace($FarmId)) { throw "Missing FarmId: configure farm_identity.json or pass -FarmId explicitly" }
if ([string]::IsNullOrWhiteSpace($BackendUrl)) { $BackendUrl = [string]$script:BakaiApiUrl }
if ([string]::IsNullOrWhiteSpace($BackendUrl)) { $BackendUrl = "http://127.0.0.1:8000" }
$ApiKey = [string]$script:BakaiApiKey
$Headers = @{}
if ($ApiKey) { $Headers["X-API-Key"] = $ApiKey }

$dataRoot = if ($script:BakaiDataRoot) { $script:BakaiDataRoot } else { "C:\BakAI2_Data" }
if ([string]::IsNullOrWhiteSpace($StateFile)) { $StateFile = Join-Path $dataRoot "config\farm_onboarding.json" }
if ([string]::IsNullOrWhiteSpace($LogFile)) { $LogFile = Join-Path $dataRoot "logs\farm_onboarding.log" }

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$stateDir = Split-Path -Parent $StateFile
if ($stateDir -and -not (Test-Path -LiteralPath $stateDir)) { New-Item -ItemType Directory -Path $stateDir -Force | Out-Null }

function Log-Onboard([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) { throw "python executable not found in PATH" }
    $PythonExe = $pyCmd.Source
}

$statusUrl = "$($BackendUrl.TrimEnd('/'))/api/farms/$FarmId/onboarding-status"
$bootstrapDone = $false
try {
    $resp = Invoke-RestMethod -Uri $statusUrl -Headers $Headers -Method Get -TimeoutSec 15
    if ($resp.herd_all_bootstrap_done -eq $true) { $bootstrapDone = $true }
} catch {
    Log-Onboard "WARN: Backend status check failed ($($_.Exception.Message)); checking local state file"
}

if (-not $bootstrapDone -and (Test-Path -LiteralPath $StateFile)) {
    try {
        $local = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($local.herd_all_bootstrap_done -eq $true) { $bootstrapDone = $true }
    } catch {}
}

if ($bootstrapDone) {
    Log-Onboard "herd_all_bootstrap_done=true for farm $FarmId. Farm is READY."
    exit 0
}

Log-Onboard "Bootstrap step 1: running Bakai2_HerdDataAll.ps1 for farm $FarmId"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $HerdAllScript -ConfigPath $ConfigPath *>> $LogFile
$expCode = $LASTEXITCODE
if ($expCode -ne 0) {
    Log-Onboard "ERROR: Bakai2_HerdDataAll.ps1 failed with exit=$expCode"
    exit $expCode
}

if ($IncludeReferenceTables -and (Test-Path -LiteralPath $GenericExportScript)) {
    Log-Onboard "Bootstrap step 1b: exporting NOA reference tables (Bakai2_GenericExport.ps1 -All)"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $GenericExportScript -All -ConfigPath $ConfigPath *>> $LogFile
    Log-Onboard "Reference tables export exit=$LASTEXITCODE"
}

Log-Onboard "Bootstrap step 2: uploading via edge agent"
& $PythonExe $EdgeScript *>> $LogFile
if ($LASTEXITCODE -ne 0) {
    Log-Onboard "ERROR: Edge agent upload failed"
    exit 1
}

Log-Onboard "Bootstrap step 3: waiting for NOA_HERD_ALL VERIFIED in backend/Neon"
$verified = $false
for ($i = 1; $i -le 30; $i++) {
    Start-Sleep -Seconds 2
    try {
        $check = Invoke-RestMethod -Uri $statusUrl -Headers $Headers -Method Get -TimeoutSec 15
        if ($check.herd_all_bootstrap_done -eq $true) {
            $verified = $true
            Log-Onboard "VERIFIED: NOA_HERD_ALL ingested ($($check.herd_all_last_file))"
            break
        }
    } catch {}
}

if (-not $verified) {
    Log-Onboard "ERROR: Timed out waiting for herd_all_bootstrap_done=true; farm NOT marked ready."
    exit 1
}

$stateObj = @{
    farm_id = $FarmId
    herd_all_bootstrap_done = $true
    farm_ready = $true
    verified_at = (Get-Date).ToString("s")
}

if ($IncludeAfimilkHistory -and (Test-Path -LiteralPath $AfimilkLactScript)) {
    Log-Onboard "Bootstrap step 4: running full-herd AfiFarm lactation & rumination history export for farm $FarmId"
    & powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $AfimilkLactScript -AllHerd -SkipExisting -ConfigPath $ConfigPath *>> $LogFile
    $afiExit = $LASTEXITCODE
    Log-Onboard "AfiFarm lactation history export exited with code=$afiExit"
    $stateObj["afimilk_history_exit_code"] = $afiExit
    $stateObj["afimilk_history_ran_at"] = (Get-Date).ToString("s")
}

($stateObj | ConvertTo-Json -Depth 3) | Set-Content -LiteralPath $StateFile -Encoding UTF8
Log-Onboard "SUCCESS: Farm $FarmId onboarding complete (herd_all_bootstrap_done=true)."
exit 0
