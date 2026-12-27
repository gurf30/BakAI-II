param(
    [string]$StartDate = "2021-01-01",
    [string]$EndDate = "",
    [int]$YearsBack = 0,
    [int]$ChunkMonths = 1,
    [string[]]$Reports = @('Exits','Calvings','Abortions','DryOff','Insem','DiagTreat','AllEvents'),
    [string[]]$Months = @(),
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$FarmId = "",
    [string]$StateFile = "",
    [string]$LogFile = "C:\BakAI2_Data\logs\historical_backfill.log",
    [int]$MaxChunks = 0,
    [switch]$ResetState
)

$ErrorActionPreference = "Stop"
$Reports = @($Reports | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$Months = @($Months | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^\d{4}-\d{2}$' } | Select-Object -Unique)
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ExportScript = Join-Path $RunnerDir "Bakai2_Export.ps1"
$MilkDailyScript = Join-Path $RunnerDir "Bakai2_MilkDaily.ps1"
. (Join-Path $RunnerDir "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
if ([string]::IsNullOrWhiteSpace($FarmId) -and $script:BakaiConfigPath -and (Test-Path -LiteralPath $script:BakaiConfigPath)) {
    try {
        $ident = Get-Content -LiteralPath $script:BakaiConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($ident.farm_id) { $FarmId = [string]$ident.farm_id }
    } catch {}
}
if ([string]::IsNullOrWhiteSpace($StateFile)) {
    $suffix = if ($FarmId) { "_$($FarmId.Trim())" } else { "" }
    $StateFile = "C:\BakAI2_Data\config\backfill_done${suffix}.json"
}

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$stateDir = Split-Path -Parent $StateFile
if ($stateDir -and -not (Test-Path -LiteralPath $stateDir)) { New-Item -ItemType Directory -Path $stateDir -Force | Out-Null }

$done = @{}
if (-not $ResetState -and (Test-Path -LiteralPath $StateFile)) {
    try {
        $raw = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $raw.PSObject.Properties) { $done[$p.Name] = $p.Value }
    } catch {}
}

function Save-DoneState {
    ($done | ConvertTo-Json -Depth 3) | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

function Log-Backfill([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

$endDt = (Get-Date).Date
if ($EndDate) {
    $parsedEnd = $null
    foreach ($fmt in @('yyyy-MM-dd', 'dd/MM/yyyy', 'dd-MM-yyyy')) {
        try {
            $parsedEnd = [datetime]::ParseExact($EndDate.Trim(), $fmt, [System.Globalization.CultureInfo]::InvariantCulture).Date
            break
        } catch {}
    }
    if (-not $parsedEnd) { throw "Invalid -EndDate '$EndDate'. Use yyyy-MM-dd or dd/MM/yyyy." }
    $endDt = $parsedEnd
}
if ($YearsBack -gt 0) {
    $startDt = $endDt.AddYears(-$YearsBack)
} else {
    $startDt = $null
    foreach ($fmt in @('yyyy-MM-dd', 'dd/MM/yyyy', 'dd-MM-yyyy')) {
        try {
            $startDt = [datetime]::ParseExact($StartDate.Trim(), $fmt, [System.Globalization.CultureInfo]::InvariantCulture).Date
            break
        } catch {}
    }
    if (-not $startDt) { throw "Invalid -StartDate '$StartDate'. Use yyyy-MM-dd or dd/MM/yyyy." }
}

$chunks = New-Object System.Collections.Generic.List[object]
if ($Months.Count -gt 0) {
    foreach ($ym in $Months) {
        $mStart = [datetime]::ParseExact("$ym-01", 'yyyy-MM-dd', [System.Globalization.CultureInfo]::InvariantCulture).Date
        $mEnd = $mStart.AddMonths(1).AddDays(-1)
        if ($mEnd -gt $endDt) { $mEnd = $endDt }
        if ($mStart -le $mEnd) {
            $chunks.Add([pscustomobject]@{
                From  = $mStart.ToString('ddMMyy')
                To    = $mEnd.ToString('ddMMyy')
                Label = "$($mStart.ToString('yyyy-MM-dd'))..$($mEnd.ToString('yyyy-MM-dd'))"
            })
        }
    }
    Log-Backfill "Starting targeted month backfill ($($chunks.Count) months x $($Reports.Count) reports, maxChunks=$MaxChunks)"
} else {
    $cursor = $startDt
    while ($cursor -lt $endDt) {
        $next = $cursor.AddMonths($ChunkMonths).AddDays(-1)
        if ($next -gt $endDt) { $next = $endDt }
        $chunks.Add([pscustomobject]@{
            From = $cursor.ToString('ddMMyy')
            To   = $next.ToString('ddMMyy')
            Label = "$($cursor.ToString('yyyy-MM-dd'))..$($next.ToString('yyyy-MM-dd'))"
        })
        $cursor = $next.AddDays(1)
    }
    Log-Backfill "Starting historical backfill from $($startDt.ToString('yyyy-MM-dd')) ($($chunks.Count) chunks x $($Reports.Count) reports, maxChunks=$MaxChunks)"
}
$ran = 0
$failed = 0
$__batchFlag = Enter-BakaiBatchApprovalScope

foreach ($rep in $Reports) {
    foreach ($c in $chunks) {
        if ($MaxChunks -gt 0 -and $ran -ge $MaxChunks) { break }
        $key = "${rep}|$($c.From)|$($c.To)"
        if ($done.ContainsKey($key)) {
            Log-Backfill "[SKIP DONE] $key ($($c.Label))"
            continue
        }
        $ran++
        Log-Backfill "[RUN] $rep range=$($c.Label) ($($c.From)-$($c.To))"
        if ($rep -eq 'MilkDaily') {
            $argsList = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $MilkDailyScript,
                '-FromDate', $c.From,
                '-ToDate', $c.To,
                '-WaitReportSeconds', '300',
                '-WaitExcelSeconds', '180',
                '-WaitSheetSeconds', '1200'
            )
        } else {
            $argsList = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ExportScript,
                '-Report', $rep,
                '-FromDate', $c.From,
                '-ToDate', $c.To,
                '-WaitExcelSeconds', '90',
                '-TitlePollCount', '15'
            )
        }
        if ($ExportDir) { $argsList += @('-ExportDir', $ExportDir) }
        if ($ConfigPath) { $argsList += @('-ConfigPath', $ConfigPath) }

        & powershell.exe @argsList *>> $LogFile
        $code = $LASTEXITCODE
        if ($code -eq 0) {
            $done[$key] = (Get-Date).ToString('s')
            Save-DoneState
            Log-Backfill "[OK] $key"
        } else {
            $failed++
            Log-Backfill "[FAIL exit=$code] $key"
            if ($code -eq 9) {
                Exit-BakaiBatchApprovalScope $__batchFlag
                if ($env:BAKAI_PARENT_RESUME -ne "1") {
                    $resArgs = @(
                        "-StartDate", $startDt.ToString('yyyy-MM-dd'),
                        "-ChunkMonths", [string]$ChunkMonths,
                        "-Reports", ($Reports -join ","),
                        "-StateFile", $StateFile
                    )
                    if ($Months.Count -gt 0) { $resArgs += @("-Months", ($Months -join ",")) }
                    if ($EndDate) { $resArgs += @("-EndDate", $EndDate) }
                    if ($FarmId) { $resArgs += @("-FarmId", $FarmId) }
                    if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
                    if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
                    if ($MaxChunks -gt 0) { $resArgs += @("-MaxChunks", [string]$MaxChunks) }
                    [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-HistoricalBackfill" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
                    Log-Backfill "Human input detected (exit 9). Scheduled idle resume after 5m no PC activity."
                } else {
                    Log-Backfill "Human input detected (exit 9). Stopping backfill safely; parent handles resume."
                }
                exit 9
            }
        }
    }
    if ($MaxChunks -gt 0 -and $ran -ge $MaxChunks) { break }
}

Exit-BakaiBatchApprovalScope $__batchFlag
Log-Backfill "Backfill complete. Failed chunks=$failed"
if ($failed -gt 0) { exit 1 }
if ($env:BAKAI_PARENT_RESUME -ne "1") { Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-HistoricalBackfill" }
exit 0
