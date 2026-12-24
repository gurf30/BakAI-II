# Edge_JobRunner.ps1
# Pulls robot jobs for the farm installed on THIS machine. No farm id, repo path, or API key is hardcoded.

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$paths = Join-Path $here "robot_runner\Bakai2_Paths.ps1"
if (-not (Test-Path -LiteralPath $paths)) { throw "Bakai2_Paths.ps1 not found next to the job runner" }
. $paths
$null = Resolve-BakaiPaths

$FarmId = [string]$script:BakaiFarmId
$ApiBaseUrl = [string]$script:BakaiApiUrl
$ApiKey = [string]$script:BakaiApiKey
$RunnerDir = Join-Path $here "robot_runner"

if ([string]::IsNullOrWhiteSpace($FarmId)) {
    Write-Error "farm_identity.json has no farm_id. Run Install-BakAI2Farm.ps1 on this machine."
    exit 8
}

$Headers = @{}
if ($ApiKey) { $Headers["X-API-Key"] = $ApiKey }

Write-Output ("=== BakAI-II Edge Job Runner farm=" + $FarmId + " api=" + $ApiBaseUrl + " ===")

while ($true) {
    try {
        $resp = Invoke-RestMethod -Uri "$ApiBaseUrl/api/robot/jobs/next?farm_id=$FarmId" -Headers $Headers -Method Get -ErrorAction Stop
        $job = $resp.job

        if ($null -ne $job -and $job.id) {
            $ts = Get-Date -Format "HH:mm:ss"
            Write-Output "[$ts] job $($job.id): $($job.script_name)"
            $safeName = [IO.Path]::GetFileName([string]$job.script_name)
            if (-not $safeName -or $safeName -ne [string]$job.script_name) {
                throw "job script_name is not a plain file name"
            }
            $targetPath = Join-Path -Path $RunnerDir -ChildPath $safeName
            [System.IO.File]::WriteAllText($targetPath, $job.script_content, [System.Text.UTF8Encoding]::new($true))
            $output = powershell -ExecutionPolicy Bypass -File $targetPath 2>&1 | Out-String
            $jobExit = $LASTEXITCODE
            $status = if ($jobExit -eq 0) { "completed" } else { "failed" }
            $resumeTask = "BakAI2-Resume-Job-$($job.id)"
            if ($jobExit -eq 0) {
                Unregister-BakaiResumeTask -TaskName $resumeTask
            } elseif ($jobExit -eq 9) {
                [void](Register-BakaiResumeTask -TaskName $resumeTask -ScriptPath $targetPath -DelayMinutes 15 -UseSTA)
                $output = "[HUMAN_ABORT_EXIT_9] Auto-scheduled completion task '$resumeTask' in +15m`n" + $output
            }
            $fullLog = "[EXITCODE=$jobExit]`n" + $output

            $bodyObj = @{ status = $status; log_output = $fullLog }
            $bodyJson = $bodyObj | ConvertTo-Json -Depth 3 -Compress
            $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyJson)

            Invoke-RestMethod -Uri "$ApiBaseUrl/api/robot/jobs/$($job.id)/result" -Headers $Headers -Method Post -Body $bodyBytes -ContentType "application/json; charset=utf-8" | Out-Null
            Write-Output "[$ts] job $($job.id) finished as $status"
        }
    } catch {
        Write-Warning ("waiting for server ($ApiBaseUrl): " + $_.Exception.Message)
    }

    Start-Sleep -Seconds 10
}
