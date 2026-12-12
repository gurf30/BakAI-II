param(
    [int]$YearsBack = 5,
    [int]$ChunkMonths = 6,
    [string[]]$Reports = @('Exits','Calvings','Abortions','DryOff','Insem','DiagTreat','AllEvents'),
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$StateFile = "C:\BakAI2_Data\config\backfill_done.json",
    [string]$LogFile = "C:\BakAI2_Data\logs\historical_backfill.log",
    [switch]$ResetState
)

$ErrorActionPreference = "Stop"
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ExportScript = Join-Path $RunnerDir "Bakai2_Export.ps1"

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
$startDt = $endDt.AddYears(-$YearsBack)

$chunks = New-Object System.Collections.Generic.List[object]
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

Log-Backfill "Starting $YearsBack-year backfill ($($chunks.Count) chunks x $($Reports.Count) reports)"
$failed = 0

foreach ($rep in $Reports) {
    foreach ($c in $chunks) {
        $key = "${rep}|$($c.From)|$($c.To)"
        if ($done.ContainsKey($key)) {
            Log-Backfill "[SKIP DONE] $key ($($c.Label))"
            continue
        }
        Log-Backfill "[RUN] $rep range=$($c.Label) ($($c.From)-$($c.To))"
        $argsList = @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ExportScript,
            '-Report', $rep,
            '-FromDate', $c.From,
            '-ToDate', $c.To,
            '-WaitExcelSeconds', '90',
            '-TitlePollCount', '15'
        )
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
                Log-Backfill "Human input detected (exit 9). Stopping backfill safely; re-run to resume."
                exit 9
            }
        }
    }
}

Log-Backfill "Backfill complete. Failed chunks=$failed"
if ($failed -gt 0) { exit 1 }
exit 0
