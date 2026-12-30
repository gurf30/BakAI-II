<#
.SYNOPSIS
    Safe launcher for Bakai2_AfimilkRumination.ps1 (STA).
    Supports explicit -Cows / -CowList or hourly -FromAlerts mode (DISTESS + READY_INSEM),
    refuses empty/all-herd runs, skips safely when another AfiFarm/NOA robot is busy on desktop,
    resolves run output folder even across minute boundaries, uploads ONLY Status=saved CSVs
    to /api/farms/{farm_id}/ingest, and reports structured run results to /api/farms/{farm_id}/afimilk-rumination/report.
#>
param(
    [string[]]$Cows = @(),
    [string]$CowList = "",
    [switch]$FromAlerts,
    [int]$Limit = 0,
    [switch]$SkipExisting,
    [switch]$NoUpload,
    [string]$RunId = "",
    [string]$ConfigPath = "",
    [int]$SettleMs = 5000,
    [int]$GraphTimeoutSec = 22
)

$ErrorActionPreference = "Stop"

$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath
$farmId = [string]$script:BakaiFarmId
$apiBase = ([string]$script:BakaiApiUrl).TrimEnd("/")
$apiKey = [string]$script:BakaiApiKey
$dataRoot = [string]$script:BakaiDataRoot
$afimilkDir = [string]$script:BakaiAfimilkExport
if ([string]::IsNullOrWhiteSpace($afimilkDir)) { $afimilkDir = Join-Path $dataRoot "exports\afimilk" }
$logRoot = Join-Path $dataRoot "logs\_robot_test"

if ([string]::IsNullOrWhiteSpace($farmId)) {
    [Console]::Error.WriteLine("Missing farm_id in farm_identity.json")
    exit 8
}

$robotScript = Join-Path $here "Bakai2_AfimilkRumination.ps1"
if (-not (Test-Path -LiteralPath $robotScript)) {
    [Console]::Error.WriteLine("Missing installed robot script: $robotScript")
    exit 1
}

if (-not (Test-Path -LiteralPath $afimilkDir)) {
    New-Item -ItemType Directory -Path $afimilkDir -Force | Out-Null
}

function Get-AncestorProcessIds {
    $ancestors = New-Object 'System.Collections.Generic.HashSet[int]'
    [void]$ancestors.Add($PID)
    try {
        $procs = @{}
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
            $procs[[int]$_.ProcessId] = [int]$_.ParentProcessId
        }
        $cur = $PID
        for ($i = 0; $i -lt 12; $i++) {
            if (-not $procs.ContainsKey($cur)) { break }
            $p = $procs[$cur]
            if ($p -le 0 -or $ancestors.Contains($p)) { break }
            [void]$ancestors.Add($p)
            $cur = $p
        }
    } catch {}
    return $ancestors
}

function Test-DesktopRobotBusy {
    param([string]$DataRootPath)
    $configDir = Join-Path $DataRootPath "config"
    foreach ($lockName in @("afimilk_lactation.lock", "afimilk_rumination.lock")) {
        $lp = Join-Path $configDir $lockName
        if (Test-Path -LiteralPath $lp) {
            $rawLock = (Get-Content -LiteralPath $lp -ErrorAction SilentlyContinue | Select-Object -First 1)
            if ([string]$rawLock -match '^(\d+)\b') {
                $lpid = [int]$Matches[1]
                if ($lpid -gt 0 -and $lpid -ne $PID -and (Get-Process -Id $lpid -ErrorAction SilentlyContinue)) {
                    return "Active robot lock $lockName (PID=$lpid)"
                }
            }
        }
    }

    $ancestors = Get-AncestorProcessIds
    $busyPattern = 'Bakai2_(AfimilkLactation|AfimilkRumination|Export|HerdData|HerdDataAll|MilkDaily|MilkReviewDetail|InsemEntry|GenericExport)|Run-(AfimilkLactation|DailyExports|VetVisitSync|MilkReviewSync|HistoricalBackfill|FarmOnboarding)|NOA_RobotCore|AutoTest_Loop|job_\d+_(?!Job_AfimilkRumination)'
    try {
        $psProcs = Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue
        foreach ($proc in $psProcs) {
            $procId = [int]$proc.ProcessId
            if ($ancestors.Contains($procId)) { continue }
            $cmd = [string]$proc.CommandLine
            if (-not [string]::IsNullOrWhiteSpace($cmd) -and $cmd -match $busyPattern) {
                return "Active desktop robot process PID=$procId ($($Matches[0]))"
            }
        }
    } catch {}
    return ""
}

function New-BakaiHttpClient {
    Add-Type -AssemblyName System.Net.Http
    $http = New-Object System.Net.Http.HttpClient
    $http.Timeout = [TimeSpan]::FromSeconds(60)
    if ($apiKey) {
        $http.DefaultRequestHeaders.Add("X-API-Key", $apiKey)
    }
    return $http
}

function Send-RuminationRunReport {
    param(
        [string]$BaseUrl,
        [string]$Farm,
        [hashtable]$PayloadObj
    )
    if ([string]::IsNullOrWhiteSpace($BaseUrl)) { return }
    $http = $null
    try {
        $http = New-BakaiHttpClient
        $json = $PayloadObj | ConvertTo-Json -Depth 6 -Compress
        $sc = [System.Net.Http.StringContent]::new($json, [System.Text.Encoding]::UTF8, "application/json")
        $rRep = $http.PostAsync("$BaseUrl/api/farms/$Farm/afimilk-rumination/report", $sc).GetAwaiter().GetResult()
        if (-not $rRep.IsSuccessStatusCode) {
            Write-Warning "[REPORT] HTTP $([int]$rRep.StatusCode): $($rRep.Content.ReadAsStringAsync().GetAwaiter().GetResult())"
        }
    } catch {
        Write-Warning "[REPORT] Failed posting run report: $($_.Exception.Message)"
    } finally {
        if ($http) { $http.Dispose() }
    }
}

# Enforce explicit cow list or -FromAlerts (no full-herd mode)
$normalized = New-Object System.Collections.Generic.List[string]
foreach ($c in $Cows) {
    foreach ($tok in ($c -split "[,;\s]+")) {
        $t = $tok.Trim().TrimStart("#")
        if ($t -match '^\d+$' -and -not $normalized.Contains($t)) {
            [void]$normalized.Add($t)
        }
    }
}

$sourceMode = "manual"
$alertFeedKeys = New-Object System.Collections.Generic.List[string]
$effectiveCowList = $CowList
if ($normalized.Count -eq 0 -and [string]::IsNullOrWhiteSpace($effectiveCowList)) {
    if (-not $FromAlerts) {
        [Console]::Error.WriteLine("Refusing to run without explicit -Cows, -CowList, or -FromAlerts.")
        exit 2
    }
    $sourceMode = "hourly"
    if ([string]::IsNullOrWhiteSpace($apiBase)) {
        [Console]::Error.WriteLine("Cannot fetch alert cows: backend_url missing in farm_identity.json.")
        exit 1
    }
    $headers = @{}
    if ($apiKey) { $headers["X-API-Key"] = $apiKey }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $alertResp = Invoke-RestMethod -Uri "$apiBase/api/farms/$farmId/afimilk-rumination/alert-cows?scheduled=1" -Headers $headers -Method Get -TimeoutSec 30
    foreach ($fk in @($alertResp.due_feeds)) {
        $fks = ([string]$fk).Trim().ToUpper()
        if ($fks -and -not $alertFeedKeys.Contains($fks)) {
            [void]$alertFeedKeys.Add($fks)
        }
    }
    foreach ($ac in @($alertResp.cows)) {
        $t = ([string]$ac).Trim()
        if ($t -match '^\d+$' -and -not $normalized.Contains($t)) {
            [void]$normalized.Add($t)
        }
    }
    if ($normalized.Count -eq 0) {
        Write-Host "[SKIP] No active cows in due feeds ($($alertFeedKeys -join ',')) for farm=$farmId; skipping robot run."
        exit 0
    }
    Write-Host "[ALERTS] Fetched $($normalized.Count) active cow(s) from due feeds [$($alertFeedKeys -join ',')]: $($normalized -join ',')"
} elseif (-not [string]::IsNullOrWhiteSpace($effectiveCowList) -and (Test-Path -LiteralPath $effectiveCowList)) {
    foreach ($ln in (Get-Content -LiteralPath $effectiveCowList -Encoding UTF8)) {
        foreach ($tok in ([string]$ln -split "[,;\s]+")) {
            $t = $tok.Trim().TrimStart("#")
            if ($t -match '^\d+$' -and -not $normalized.Contains($t)) {
                [void]$normalized.Add($t)
            }
        }
    }
    if ($normalized.Count -eq 0) {
        [Console]::Error.WriteLine("CowList file '$effectiveCowList' contains no valid numeric cows.")
        exit 2
    }
}

# Desktop collision check: never run concurrently with Run-AfimilkLactation or NOA exports
$busyReason = Test-DesktopRobotBusy -DataRootPath $dataRoot
if ($busyReason) {
    Write-Host "[SKIP_BUSY] $busyReason -- deferring without interrupting running robot."
    if (-not [string]::IsNullOrWhiteSpace($RunId) -or $FromAlerts) {
        Send-RuminationRunReport -BaseUrl $apiBase -Farm $farmId -PayloadObj @{
            run_id          = [string]$RunId
            mode            = if ($FromAlerts) { "hourly_task" } else { "agent_report" }
            source_mode     = $sourceMode
            requested_cows  = @($normalized.ToArray())
            exit_code       = 10
            status_override = "skipped_busy"
            log_tail        = "[SKIP_BUSY] $busyReason"
        }
    }
    if ($FromAlerts) { exit 0 }
    exit 10
}

if ($normalized.Count -gt 0 -and [string]::IsNullOrWhiteSpace($effectiveCowList)) {
    $tsReq = Get-Date -Format "yyyyMMdd_HHmmss"
    $effectiveCowList = Join-Path $afimilkDir ("rumination_cows_" + $tsReq + ".txt")
    [System.IO.File]::WriteAllLines($effectiveCowList, $normalized, [System.Text.UTF8Encoding]::new($false))
    Write-Host "[RUN] Wrote $($normalized.Count) cow(s) to $effectiveCowList"
}

$runStartedAt = Get-Date
$argList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $robotScript)
if ($effectiveCowList) { $argList += @("-CowList", $effectiveCowList) }
if ($Limit -gt 0) { $argList += @("-Limit", "$Limit") }
if ($SkipExisting) { $argList += "-SkipExisting" }
if ($ConfigPath) { $argList += @("-ConfigPath", $ConfigPath) }
if ($SettleMs -gt 0) { $argList += @("-SettleMs", "$SettleMs") }
if ($GraphTimeoutSec -gt 0) { $argList += @("-GraphTimeoutSec", "$GraphTimeoutSec") }

Write-Host "[RUN] Launching Bakai2_AfimilkRumination.ps1 (STA) farm=$farmId cows=$($normalized.Count)..."
$robotExit = 1
try {
    & powershell.exe @argList
    $robotExit = $LASTEXITCODE
} catch {
    Write-Warning "[RUN] Invocation error: $($_.Exception.Message)"
    $robotExit = 1
}

# Locate exact output directory created by Bakai2_AfimilkRumination.ps1 (safe across minute boundaries)
$outDir = ""
$startFloor = $runStartedAt.AddSeconds(-10)
$candidates = Get-ChildItem -LiteralPath $afimilkDir -Directory -Filter ("rumination_" + $farmId + "_*") -ErrorAction SilentlyContinue |
    Where-Object {
        $dirOk = ($_.CreationTime -ge $startFloor -or $_.LastWriteTime -ge $runStartedAt.AddSeconds(-5))
        if (-not $dirOk -and $_.Name -match "^rumination_$([regex]::Escape($farmId))_(\d{8}_\d{4})$") {
            try {
                $parsed = [datetime]::ParseExact($Matches[1], "yyyyMMdd_HHmm", [System.Globalization.CultureInfo]::InvariantCulture)
                $dirOk = ($parsed -ge $runStartedAt.AddMinutes(-1))
            } catch {}
        }
        $dirOk
    } |
    Sort-Object @{ Expression = { Test-Path -LiteralPath (Join-Path $_.FullName "manifest.csv") }; Descending = $true }, @{ Expression = { $_.LastWriteTime }; Descending = $true }

if ($candidates) {
    $outDir = ($candidates | Select-Object -First 1).FullName
} else {
    $outDir = Join-Path $afimilkDir ("rumination_" + $farmId + "_" + $runStartedAt.ToString("yyyyMMdd_HHmm"))
}
$manifestPath = Join-Path $outDir "manifest.csv"

# Locate latest rumination robot log from this run
$latestLog = ""
$logTail = ""
if (Test-Path -LiteralPath $logRoot) {
    $logItem = Get-ChildItem -LiteralPath $logRoot -Filter "afimilk_rumination_*.log" -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge $runStartedAt.AddSeconds(-5) } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($logItem) {
        $latestLog = $logItem.FullName
        $logTail = ((Get-Content -LiteralPath $latestLog -Tail 40 -ErrorAction SilentlyContinue) -join "`n")
    }
}

$manifestRows = @()
$savedFiles = New-Object System.Collections.Generic.List[string]
$savedCount = 0
$skippedCount = 0
$noGraphCount = 0
$failedCows = New-Object System.Collections.Generic.List[object]

if (Test-Path -LiteralPath $manifestPath) {
    $imported = Import-Csv -LiteralPath $manifestPath -Encoding UTF8
    foreach ($r in $imported) {
        $st = ([string]$r.Status).Trim()
        $cow = ([string]$r.Cow).Trim()
        $fpath = ([string]$r.File).Trim()
        $manifestRows += [ordered]@{
            cow          = $cow
            group        = ([string]$r.Group).Trim()
            series_count = if ([string]$r.SeriesCount -match '^\d+$') { [int]$r.SeriesCount } else { 0 }
            rows         = if ([string]$r.Rows -match '^\d+$') { [int]$r.Rows } else { 0 }
            first_ts     = ([string]$r.FirstTimestamp).Trim()
            last_ts      = ([string]$r.LastTimestamp).Trim()
            file         = $fpath
            status       = $st
            error        = ([string]$r.Error).Trim()
        }
        if ($st -eq "saved") {
            $savedCount++
            if ($fpath -and (Test-Path -LiteralPath $fpath)) {
                [void]$savedFiles.Add($fpath)
            }
        } elseif ($st -eq "skipped_existing") {
            $skippedCount++
        } else {
            if ($st -eq "no_graph_data") { $noGraphCount++ }
            [void]$failedCows.Add(@{ cow = $cow; status = $st; error = ([string]$r.Error).Trim() })
        }
    }
}

# Upload strictly Status=saved CSV files via /api/farms/{farm_id}/ingest (verified SHA-256)
$uploadedCount = 0
$uploadErrors = New-Object System.Collections.Generic.List[string]
if (-not $NoUpload -and $apiBase -and $savedFiles.Count -gt 0) {
    $http = New-BakaiHttpClient
    try {
        $ingestUrl = "$apiBase/api/farms/$farmId/ingest"
        foreach ($fp in $savedFiles) {
            try {
                $sha = (Get-FileHash -LiteralPath $fp -Algorithm SHA256).Hash.ToLower()
                $form = [System.Net.Http.MultipartFormDataContent]::new()
                $form.Add([System.Net.Http.StringContent]::new("afimilk_rumination"), "report_type")
                $form.Add([System.Net.Http.StringContent]::new($sha), "expected_sha256")
                $bytes = [System.IO.File]::ReadAllBytes($fp)
                $fileContent = [System.Net.Http.ByteArrayContent]::new($bytes)
                $fileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse("text/csv")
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
    } finally {
        $http.Dispose()
    }
}

# Always post structured run report to BakAI-II API (unless NoUpload test without RunId)
if (-not $NoUpload -or -not [string]::IsNullOrWhiteSpace($RunId)) {
    Send-RuminationRunReport -BaseUrl $apiBase -Farm $farmId -PayloadObj @{
        run_id         = [string]$RunId
        mode           = if ($FromAlerts) { "hourly_task" } else { "agent_report" }
        source_mode    = $sourceMode
        feed_keys      = @($alertFeedKeys.ToArray())
        requested_cows = @($normalized.ToArray())
        exit_code      = [int]$robotExit
        cow_list_file  = [string]$effectiveCowList
        output_dir     = [string]$outDir
        manifest_path  = [string]$manifestPath
        log_path       = [string]$latestLog
        saved_count    = [int]$savedCount
        skipped_count  = [int]$skippedCount
        no_graph_count = [int]$noGraphCount
        failed_cows    = @($failedCows.ToArray())
        uploaded_count = [int]$uploadedCount
        upload_errors  = @($uploadErrors.ToArray())
        manifest_rows  = @($manifestRows)
        log_tail       = [string]$logTail
    }
}

Write-Output "=== AFIMILK RUMINATION RUN SUMMARY ==="
Write-Output "[EXITCODE=$robotExit] Farm=$farmId OutDir=$outDir Saved=$savedCount Skipped=$skippedCount NoGraph=$noGraphCount Failed=$($failedCows.Count) Uploaded=$uploadedCount"
if ($latestLog) { Write-Output "Log=$latestLog" }
if (Test-Path -LiteralPath $manifestPath) {
    Write-Output "--- manifest.csv ---"
    Get-Content -LiteralPath $manifestPath -Encoding UTF8 | ForEach-Object { Write-Output $_ }
}

exit $robotExit
