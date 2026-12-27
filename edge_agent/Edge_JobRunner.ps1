# Edge_JobRunner.ps1
# Interactive desktop remote job runner for BakAI-II.
# Polls /api/robot/jobs/next for this machine's farm_id, executes scripts in C:\BakAI2_Data\jobs
# (never overwriting git-tracked robot files), and posts full logs + exit codes back to the server.

param(
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$RepoRoot = Split-Path -Parent $here
$paths = Join-Path $here "robot_runner\Bakai2_Paths.ps1"
if (-not (Test-Path -LiteralPath $paths)) { throw "Bakai2_Paths.ps1 not found next to the job runner" }
. $paths
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath

$FarmId = [string]$script:BakaiFarmId
$ApiBaseUrl = [string]$script:BakaiApiUrl
$ApiKey = [string]$script:BakaiApiKey
$DataRoot = if ($script:BakaiDataRoot) { [string]$script:BakaiDataRoot } else { "C:\BakAI2_Data" }
$env:BAKAI_REPO_ROOT = $RepoRoot
$env:BAKAI_DATA_ROOT = $DataRoot
$JobsDir = Join-Path $DataRoot "jobs"
$PendingResDir = Join-Path $JobsDir "pending_results"
$LogDir = Join-Path $DataRoot "logs"
$RunnerLog = Join-Path $LogDir "job_runner.log"

if ([string]::IsNullOrWhiteSpace($FarmId)) {
    Write-Error "farm_identity.json has no farm_id. Run Install-BakAI2Farm.ps1 on this machine."
    exit 8
}

New-Item -ItemType Directory -Path $JobsDir -Force | Out-Null
New-Item -ItemType Directory -Path $PendingResDir -Force | Out-Null
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

# Single-instance mutex per farm so scheduled/manual launches never collide
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Global\BakAI2_EdgeJobRunner_$FarmId", [ref]$createdNew)
if (-not $createdNew) {
    Write-Output "BakAI2 Edge JobRunner is already running for farm $FarmId. Exiting duplicate instance."
    exit 0
}

function Write-RunnerLog([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Output $line
    try { Add-Content -LiteralPath $RunnerLog -Value $line -Encoding UTF8 } catch {}
}

$Headers = @{}
if ($ApiKey) { $Headers["X-API-Key"] = $ApiKey }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Refresh-RunnerConfig {
    try {
        $prevApi = $script:ApiBaseUrl
        $null = Resolve-BakaiPaths -ConfigPath $ConfigPath
        $newApi = [string]$script:BakaiApiUrl
        $newKey = [string]$script:BakaiApiKey
        $newFarm = [string]$script:BakaiFarmId
        if (-not [string]::IsNullOrWhiteSpace($newFarm)) { $script:FarmId = $newFarm }
        if (-not [string]::IsNullOrWhiteSpace($newApi) -and $newApi -ne $prevApi) {
            $script:ApiBaseUrl = $newApi
            Write-RunnerLog "Config reloaded: api switched $prevApi -> $newApi"
        }
        $h = @{}
        if ($newKey) { $h["X-API-Key"] = $newKey }
        $script:Headers = $h
    } catch {}
}

function Post-JobResult([string]$JobId, [byte[]]$BodyBytes) {
    $uri = "$ApiBaseUrl/api/robot/jobs/$JobId/result"
    $lastErr = $null
    foreach ($waitSec in @(0, 2, 5)) {
        if ($waitSec -gt 0) { Start-Sleep -Seconds $waitSec }
        try {
            Invoke-RestMethod -Uri $uri -Headers $Headers -Method Post -Body $BodyBytes -ContentType "application/json; charset=utf-8" -TimeoutSec 30 | Out-Null
            return $true
        } catch {
            $lastErr = $_.Exception.Message
            if ($lastErr -like "*(404)*") { return $true }
        }
    }
    Write-RunnerLog "WARN failed posting result for job ${JobId}: $lastErr"
    return $false
}

function Flush-PendingResults {
    Get-ChildItem -LiteralPath $PendingResDir -Filter "job_*.json" -File -ErrorAction SilentlyContinue | Sort-Object CreationTime | ForEach-Object {
        $f = $_
        if ($f.BaseName -match '^job_(\d+)$') {
            $jid = $Matches[1]
            try {
                $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
                if (Post-JobResult -JobId $jid -BodyBytes $bytes) {
                    Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
                    Write-RunnerLog "Flushed buffered result for job $jid"
                }
            } catch {
                Write-RunnerLog "WARN flushing $($f.Name): $($_.Exception.Message)"
            }
        }
    }
}

Write-RunnerLog "=== BakAI-II Edge Job Runner started farm=$FarmId api=$ApiBaseUrl session=$([System.Diagnostics.Process]::GetCurrentProcess().SessionId) ==="
$pollIter = 0

try {
    while ($true) {
        $pollIter++
        if (($pollIter % 30) -eq 0) { Refresh-RunnerConfig }
        try {
            Flush-PendingResults
            $resp = Invoke-RestMethod -Uri "$ApiBaseUrl/api/robot/jobs/next?farm_id=$FarmId" -Headers $Headers -Method Get -TimeoutSec 20 -ErrorAction Stop
            $job = $resp.job

            if ($null -ne $job -and $job.id) {
                $safeName = [IO.Path]::GetFileName([string]$job.script_name)
                if (-not $safeName -or $safeName -ne [string]$job.script_name) {
                    throw "job script_name is not a plain file name"
                }
                if (-not $safeName.ToLower().EndsWith(".ps1")) { $safeName = "$safeName.ps1" }

                Write-RunnerLog "Starting job $($job.id): $safeName"
                $targetPath = Join-Path -Path $JobsDir -ChildPath ("job_" + $job.id + "_" + $safeName)
                [System.IO.File]::WriteAllText($targetPath, [string]$job.script_content, [System.Text.UTF8Encoding]::new($true))

                $jobExit = 1
                $output = ""
                $prevEap = $ErrorActionPreference
                $ErrorActionPreference = "Continue"
                $env:BAKAI_CLOUD_JOB_ID = [string]$job.id
                try {
                    $output = (& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $targetPath 2>&1 | Out-String)
                    $jobExit = $LASTEXITCODE
                } catch {
                    $output = "RUNNER_EXEC_ERROR: $($_.Exception.Message)`n$output"
                    $jobExit = 1
                } finally {
                    $env:BAKAI_CLOUD_JOB_ID = $null
                    $ErrorActionPreference = $prevEap
                }

                $status = switch ($jobExit) {
                    0 { "completed" }
                    2 { "completed_partial" }
                    9 { "human_aborted" }
                    default { "failed" }
                }

                $fullLog = "[EXITCODE=$jobExit]`n[STATION=$env:COMPUTERNAME SESSION=$([System.Diagnostics.Process]::GetCurrentProcess().SessionId) REPO=$RepoRoot]`n" + $output
                $fullLog = $fullLog -replace "`0", ""
                if ($fullLog.Length -gt 65000) {
                    $fullLog = "...[TRUNCATED HEADER]...`n" + $fullLog.Substring($fullLog.Length - 64000)
                }

                $bodyObj = @{ status = $status; log_output = $fullLog }
                $bodyJson = $bodyObj | ConvertTo-Json -Depth 3 -Compress
                $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyJson)
                $pendingFile = Join-Path $PendingResDir ("job_" + $job.id + ".json")
                [System.IO.File]::WriteAllBytes($pendingFile, $bodyBytes)

                if (Post-JobResult -JobId ([string]$job.id) -BodyBytes $bodyBytes) {
                    Remove-Item -LiteralPath $pendingFile -Force -ErrorAction SilentlyContinue
                }
                Write-RunnerLog "Finished job $($job.id): status=$status exit=$jobExit"
            }
        } catch {
            Write-RunnerLog "WARN polling/reporting ($ApiBaseUrl): $($_.Exception.Message)"
            Refresh-RunnerConfig
        }

        Start-Sleep -Seconds 10
    }
} finally {
    try { $mutex.ReleaseMutex() } catch {}
    try { $mutex.Dispose() } catch {}
}
