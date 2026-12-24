<#
.SYNOPSIS
    Safe launcher for Bakai2_AfimilkLactation.ps1.
    Writes explicit cow lists under exports\afimilk, executes Bakai2_AfimilkLactation.ps1 in STA mode,
    reads manifest.csv + robot log regardless of exit code, uploads saved .xlsx files to BakAI-II,
    and reports structured run results to /api/farms/{farm_id}/afimilk-lactation/report.
#>
param(
    [string[]]$Cows = @(),
    [string]$CowList = "",
    [switch]$AllHerd,
    [int]$Limit = 0,
    [switch]$SkipExisting,
    [switch]$NoUpload,
    [string]$RunId = "",
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"

$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$paths = Resolve-BakaiPaths -ConfigPath $ConfigPath
$farmId = [string]$script:BakaiFarmId
$apiBase = ([string]$script:BakaiApiUrl).TrimEnd("/")
$apiKey = [string]$script:BakaiApiKey
$dataRoot = [string]$script:BakaiDataRoot
$afimilkDir = [string]$script:BakaiAfimilkExport
if ([string]::IsNullOrWhiteSpace($afimilkDir)) { $afimilkDir = Join-Path $dataRoot "exports\afimilk" }
$logRoot = Join-Path $dataRoot "logs\_robot_test"

if ([string]::IsNullOrWhiteSpace($farmId)) {
    Write-Error "Missing farm_id in farm_identity.json"
    exit 8
}

$robotScript = Join-Path $here "Bakai2_AfimilkLactation.ps1"
if (-not (Test-Path -LiteralPath $robotScript)) {
    Write-Error "Missing installed robot script: $robotScript"
    exit 1
}

if (-not (Test-Path -LiteralPath $afimilkDir)) {
    New-Item -ItemType Directory -Path $afimilkDir -Force | Out-Null
}

# Parse normalized cow tags if provided inline via -Cows
$normalizedCows = New-Object System.Collections.Generic.List[string]
foreach ($c in $Cows) {
    foreach ($tok in ($c -split "[,;\s]+")) {
        $t = $tok.Trim()
        if ($t -match "^\d+$" -and -not $normalizedCows.Contains($t)) {
            $normalizedCows.Add($t)
        }
    }
}

$effectiveCowList = $CowList
if ($normalizedCows.Count -gt 0 -and [string]::IsNullOrWhiteSpace($effectiveCowList)) {
    $tsReq = Get-Date -Format "yyyyMMdd_HHmmss"
    $effectiveCowList = Join-Path $afimilkDir ("lactation_cows_" + $tsReq + ".txt")
    [System.IO.File]::WriteAllLines($effectiveCowList, $normalizedCows, [System.Text.UTF8Encoding]::new($false))
    Write-Host "[RUN] Wrote $($normalizedCows.Count) cows to $effectiveCowList"
}

if ([string]::IsNullOrWhiteSpace($effectiveCowList) -and -not $AllHerd) {
    Write-Error "Refusing to export entire herd without explicit -Cows / -CowList or -AllHerd switch."
    exit 2
}

$runStartedAt = Get-Date
$argList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $robotScript)
if (-not [string]::IsNullOrWhiteSpace($effectiveCowList)) {
    $argList += @("-CowList", $effectiveCowList)
}
if ($Limit -gt 0) {
    $argList += @("-Limit", "$Limit")
}
if ($SkipExisting) {
    $argList += "-SkipExisting"
}
if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) {
    $argList += @("-ConfigPath", $ConfigPath)
}

Write-Host "[RUN] Launching Bakai2_AfimilkLactation.ps1 (STA) farm=$farmId..."
$robotExit = 1
try {
    & powershell.exe @argList
    $robotExit = $LASTEXITCODE
} catch {
    Write-Warning "[RUN] Invocation error: $($_.Exception.Message)"
    $robotExit = 1
}

$todayTag = (Get-Date).ToString("yyyyMMdd")
$outDir = Join-Path $afimilkDir ("lactation_" + $farmId + "_" + $todayTag)
$manifestPath = Join-Path $outDir "manifest.csv"

$latestLog = ""
$logTail = ""
if (Test-Path -LiteralPath $logRoot) {
    $logItem = Get-ChildItem -LiteralPath $logRoot -Filter "afimilk_lactation_*.log" -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge $runStartedAt.AddSeconds(-5) } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $logItem) {
        $logItem = Get-ChildItem -LiteralPath $logRoot -Filter "afimilk_lactation_*.log" -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
    }
    if ($logItem) {
        $latestLog = $logItem.FullName
        $logTail = ((Get-Content -LiteralPath $latestLog -Tail 40 -ErrorAction SilentlyContinue) -join "`n")
    }
}

$manifestRows = @()
$savedFiles = New-Object System.Collections.Generic.List[string]
$savedCount = 0
$skippedCount = 0
$failedCows = New-Object System.Collections.Generic.List[object]

if (Test-Path -LiteralPath $manifestPath) {
    $imported = Import-Csv -LiteralPath $manifestPath -Encoding UTF8
    foreach ($r in $imported) {
        $st = ([string]$r.Status).Trim()
        $cow = ([string]$r.Cow).Trim()
        $fpath = ([string]$r.File).Trim()
        $manifestRows += [ordered]@{
            cow        = $cow
            group      = ([string]$r.Group).Trim()
            rows       = if ([string]$r.Rows -match "^\d+$") { [int]$r.Rows } else { 0 }
            first_date = ([string]$r.FirstDate).Trim()
            last_date  = ([string]$r.LastDate).Trim()
            file       = $fpath
            status     = $st
            error      = ([string]$r.Error).Trim()
        }
        if ($st -eq "saved") {
            $savedCount++
            if ($fpath -and (Test-Path -LiteralPath $fpath)) { [void]$savedFiles.Add($fpath) }
        } elseif ($st -eq "skipped_existing") {
            $skippedCount++
            if ($fpath -and (Test-Path -LiteralPath $fpath)) { [void]$savedFiles.Add($fpath) }
        } else {
            [void]$failedCows.Add(@{ cow = $cow; status = $st; error = ([string]$r.Error).Trim() })
        }
    }
}

# Upload saved workbooks via /api/farms/{farm_id}/ingest (verified SHA-256)
$uploadedCount = 0
$uploadErrors = New-Object System.Collections.Generic.List[string]
if ($apiBase) {
    Add-Type -AssemblyName System.Net.Http
    $http = New-Object System.Net.Http.HttpClient
    $http.Timeout = [TimeSpan]::FromSeconds(60)
    if ($apiKey) {
        $http.DefaultRequestHeaders.Add("X-API-Key", $apiKey)
    }

    if (-not $NoUpload -and $savedFiles.Count -gt 0) {
        $ingestUrl = "$apiBase/api/farms/$farmId/ingest"
        foreach ($fp in $savedFiles) {
            try {
                $sha = (Get-FileHash -LiteralPath $fp -Algorithm SHA256).Hash.ToLower()
                $form = [System.Net.Http.MultipartFormDataContent]::new()
                $form.Add([System.Net.Http.StringContent]::new("afimilk_lactation"), "report_type")
                $form.Add([System.Net.Http.StringContent]::new($sha), "expected_sha256")
                $bytes = [System.IO.File]::ReadAllBytes($fp)
                $fileContent = [System.Net.Http.ByteArrayContent]::new($bytes)
                $fileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse("application/octet-stream")
                $form.Add($fileContent, "file", [System.IO.Path]::GetFileName($fp))
                $resp = $http.PostAsync($ingestUrl, $form).GetAwaiter().GetResult()
                if ($resp.IsSuccessStatusCode) {
                    $uploadedCount++
                } else {
                    $errBody = $resp.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                    [void]$uploadErrors.Add("$([System.IO.Path]::GetFileName($fp)): HTTP $([int]$resp.StatusCode) $errBody")
                }
                $form.Dispose()
            } catch {
                [void]$uploadErrors.Add("$([System.IO.Path]::GetFileName($fp)): $($_.Exception.Message)")
            }
        }
    }

    # Report structured manifest result to BakAI-II backend
    try {
        $reportPayload = [ordered]@{
            run_id         = [string]$RunId
            exit_code      = [int]$robotExit
            cow_list_file  = [string]$effectiveCowList
            output_dir     = [string]$outDir
            manifest_path  = [string]$manifestPath
            log_path       = [string]$latestLog
            saved_count    = [int]$savedCount
            skipped_count  = [int]$skippedCount
            failed_cows    = @($failedCows.ToArray())
            uploaded_count = [int]$uploadedCount
            upload_errors  = @($uploadErrors.ToArray())
            manifest_rows  = @($manifestRows)
            log_tail       = [string]$logTail
        } | ConvertTo-Json -Depth 6 -Compress
        $sc = [System.Net.Http.StringContent]::new($reportPayload, [System.Text.Encoding]::UTF8, "application/json")
        $rRep = $http.PostAsync("$apiBase/api/farms/$farmId/afimilk-lactation/report", $sc).GetAwaiter().GetResult()
        if (-not $rRep.IsSuccessStatusCode) {
            Write-Warning "[REPORT] HTTP $([int]$rRep.StatusCode): $($rRep.Content.ReadAsStringAsync().GetAwaiter().GetResult())"
        }
    } catch {
        Write-Warning "[REPORT] Failed posting run report: $($_.Exception.Message)"
    }
    $http.Dispose()
}

$completedOrSkipped = New-Object 'System.Collections.Generic.HashSet[string]'
foreach ($mr in $manifestRows) {
    if ($mr.status -eq "saved" -or $mr.status -eq "skipped_existing") {
        [void]$completedOrSkipped.Add([string]$mr.cow)
    }
}

$resumeTaskName = "BakAI2-Resume-AfimilkLactation"
if ($robotExit -eq 0) {
    Unregister-BakaiResumeTask -TaskName $resumeTaskName
} elseif ($robotExit -eq 9) {
    $resumeArgs = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($effectiveCowList) -and (Test-Path -LiteralPath $effectiveCowList)) {
        $remaining = New-Object System.Collections.Generic.List[string]
        foreach ($ln in (Get-Content -LiteralPath $effectiveCowList -Encoding UTF8)) {
            foreach ($tok in ($ln -split "[,;\s]+")) {
                $t = $tok.Trim()
                if ($t -match "^\d+$" -and -not $completedOrSkipped.Contains($t) -and -not $remaining.Contains($t)) {
                    [void]$remaining.Add($t)
                }
            }
        }
        if ($remaining.Count -gt 0) {
            $resumeFile = Join-Path $afimilkDir ("lactation_resume_" + $farmId + "_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".txt")
            [System.IO.File]::WriteAllLines($resumeFile, $remaining, [System.Text.UTF8Encoding]::new($false))
            [void]$resumeArgs.Add("-CowList")
            [void]$resumeArgs.Add($resumeFile)
        } else {
            [void]$resumeArgs.Add("-CowList")
            [void]$resumeArgs.Add($effectiveCowList)
            [void]$resumeArgs.Add("-SkipExisting")
        }
    } else {
        [void]$resumeArgs.Add("-AllHerd")
        [void]$resumeArgs.Add("-SkipExisting")
    }
    if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) {
        [void]$resumeArgs.Add("-ConfigPath")
        [void]$resumeArgs.Add($ConfigPath)
    }
    [void](Register-BakaiResumeTask -TaskName $resumeTaskName -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs @($resumeArgs) -DelayMinutes 15 -UseSTA)
}

Write-Output "=== AFIMILK LACTATION RUN SUMMARY ==="
Write-Output "[EXITCODE=$robotExit] Farm=$farmId OutDir=$outDir Saved=$savedCount Skipped=$skippedCount Failed=$($failedCows.Count) Uploaded=$uploadedCount"
if ($latestLog) { Write-Output "Log=$latestLog" }
if (Test-Path -LiteralPath $manifestPath) {
    Write-Output "--- manifest.csv ---"
    Get-Content -LiteralPath $manifestPath -Encoding UTF8 | ForEach-Object { Write-Output $_ }
}

exit $robotExit
