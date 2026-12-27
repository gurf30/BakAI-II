param(
    [string]$ConfigPath = "",
    [string]$ExportDir = "",
    [string]$FarmId = "",
    [string]$BackendUrl = "",
    [string]$AgentApiKey = "",
    [string]$LogFile = "C:\BakAI2_Data\logs\auto_history_backfill.log",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RunnerDir "Bakai2_Paths.ps1")
$ResolvedExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }

function Log-Auto([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

$cfg = $null
if ($script:BakaiConfigPath -and (Test-Path -LiteralPath $script:BakaiConfigPath)) {
    $cfg = Get-Content -LiteralPath $script:BakaiConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
}
if ([string]::IsNullOrWhiteSpace($FarmId) -and $cfg) { $FarmId = [string]$cfg.farm_id }
if ([string]::IsNullOrWhiteSpace($BackendUrl) -and $cfg) { $BackendUrl = [string]$cfg.backend_url }
if ([string]::IsNullOrWhiteSpace($AgentApiKey) -and $cfg) { $AgentApiKey = [string]$cfg.agent_api_key }
if ([string]::IsNullOrWhiteSpace($AgentApiKey) -and $env:BAKAI_AGENT_API_KEY) { $AgentApiKey = $env:BAKAI_AGENT_API_KEY }

if ([string]::IsNullOrWhiteSpace($FarmId) -or [string]::IsNullOrWhiteSpace($BackendUrl)) {
    Log-Auto "SKIP: Missing farm_id or backend_url (ConfigPath=$($script:BakaiConfigPath))"
    exit 0
}

$base = $BackendUrl.TrimEnd('/')
$headers = @{}
if (-not [string]::IsNullOrWhiteSpace($AgentApiKey)) { $headers["X-API-Key"] = $AgentApiKey.Trim() }

try {
    $pendingUrl = "$base/api/farms/$FarmId/backfill-jobs/pending"
    Log-Auto "Checking auto history backfill queue for farm=$FarmId ($pendingUrl)"
    $resp = Invoke-RestMethod -Method Get -Uri $pendingUrl -Headers $headers -TimeoutSec 25
} catch {
    Log-Auto "WARN: Could not query server backfill queue for farm=${FarmId}: $($_.Exception.Message)"
    exit 0
}

if (-not $resp.has_pending -or $null -eq $resp.job) {
    Log-Auto "OK: No pending newcomer/pension history backfill jobs for farm=$FarmId"
    exit 0
}

$job = $resp.job
$cowTags = ($job.cows | ForEach-Object { $_.farm_tag }) -join ", "
Log-Auto "FOUND $($job.cow_count) cow(s) needing full history [$cowTags] range=$($job.from_date)..$($job.to_date) reports=$($job.reports -join ',')"

if ($DryRun) {
    Log-Auto "DRY RUN: stopping before claiming/running NOA exports."
    exit 0
}

$jobIds = @($job.job_ids)
try {
    $claimBody = (@{ job_ids = $jobIds } | ConvertTo-Json -Compress)
    $null = Invoke-RestMethod -Method Post -Uri "$base/api/farms/$FarmId/backfill-jobs/claim" -Headers $headers -ContentType "application/json" -Body $claimBody -TimeoutSec 20
} catch {
    Log-Auto "WARN: Failed to claim backfill jobs: $($_.Exception.Message)"
}

$backfillScript = Join-Path $RunnerDir "Run-HistoricalBackfill.ps1"
$stateFile = "C:\BakAI2_Data\config\auto_backfill_${FarmId}.json"
$repList = @($job.reports)

$bfArgs = @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $backfillScript,
    "-StartDate", $job.from_date,
    "-EndDate", $job.to_date,
    "-ChunkMonths", "6",
    "-Reports", ($repList -join ","),
    "-FarmId", $FarmId,
    "-StateFile", $stateFile,
    "-ResetState"
)
if ($ResolvedExportDir) { $bfArgs += @("-ExportDir", $ResolvedExportDir) }
if ($script:BakaiConfigPath) { $bfArgs += @("-ConfigPath", $script:BakaiConfigPath) }

Log-Auto "Running Run-HistoricalBackfill.ps1 for farm=$FarmId from=$($job.from_date) to=$($job.to_date)..."
$prevParentResume = $env:BAKAI_PARENT_RESUME
$env:BAKAI_PARENT_RESUME = "1"
try {
    & powershell.exe @bfArgs 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
    $bfCode = $LASTEXITCODE
} finally {
    $env:BAKAI_PARENT_RESUME = $prevParentResume
}
Log-Auto "Run-HistoricalBackfill exited with code=$bfCode"

# Upload freshly exported historical workbooks using bakai_edge_agent.py if available
$repoRoot = (Resolve-Path (Join-Path $RunnerDir "..\..")).Path
$edgePy = Join-Path $repoRoot "edge_agent\bakai_edge_agent.py"
$uploadOk = $true
if ($bfCode -eq 0 -and (Test-Path -LiteralPath $edgePy)) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        Log-Auto "Uploading newly exported workbooks via bakai_edge_agent.py for farm=$FarmId..."
        & $pyCmd.Source $edgePy 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
        if ($LASTEXITCODE -ne 0) { $uploadOk = $false }
    }
}

if ($bfCode -eq 9) {
    $resArgs = @()
    if ($script:BakaiConfigPath) { $resArgs += @("-ConfigPath", $script:BakaiConfigPath) }
    if ($ResolvedExportDir) { $resArgs += @("-ExportDir", $ResolvedExportDir) }
    [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-AutoBackfill" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 10)
    Log-Auto "Human input detected (exit 9). Auto-scheduled idle resume (10m no PC activity); keeping job pending."
    exit 9
}

$finalStatus = if ($bfCode -eq 0 -and $uploadOk) { "done" } else { "failed" }
if ($finalStatus -eq "done") { Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-AutoBackfill" }
try {
    $completeBody = (@{
        job_ids = $jobIds
        status = $finalStatus
        log_output = "farm=$FarmId range=$($job.from_date)..$($job.to_date) bfExit=$bfCode uploadOk=$uploadOk"
    } | ConvertTo-Json -Compress)
    $null = Invoke-RestMethod -Method Post -Uri "$base/api/farms/$FarmId/backfill-jobs/complete" -Headers $headers -ContentType "application/json" -Body $completeBody -TimeoutSec 25
    Log-Auto "Marked backfill job_ids=$($jobIds -join ',') as $finalStatus"
} catch {
    Log-Auto "WARN: Failed to post completion status ($finalStatus): $($_.Exception.Message)"
}

if ($finalStatus -eq "done") { exit 0 } else { exit 1 }
