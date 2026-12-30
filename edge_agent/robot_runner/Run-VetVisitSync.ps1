param(
    [switch]$AllLastYear,
    [int]$WatchTopRows = 8,
    [int]$MaxExports = 0,
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$StateFile = "C:\BakAI2_Data\config\vetvisit_detail_done.json",
    [string]$LogFile = "C:\BakAI2_Data\logs\vetvisit_sync.log"
)

$ErrorActionPreference = "Stop"
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ExportScript = Join-Path $RunnerDir "Bakai2_Export.ps1"
$RepoRoot = (Resolve-Path (Join-Path $RunnerDir "..\..")).Path
. (Join-Path $RunnerDir "Bakai2_Paths.ps1")
$ResolvedExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$stateDir = Split-Path -Parent $StateFile
if ($stateDir -and -not (Test-Path -LiteralPath $stateDir)) { New-Item -ItemType Directory -Path $stateDir -Force | Out-Null }

function Log-Vet([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

$done = @{}
if (Test-Path -LiteralPath $StateFile) {
    try {
        $raw = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $raw.PSObject.Properties) { $done[$p.Name] = $p.Value }
    } catch {}
}

function Save-VetState {
    ($done | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

Log-Vet "Step 1: Exporting VetVisitsList (AllLastYear=$AllLastYear WatchTopRows=$WatchTopRows MaxExports=$MaxExports)"
$listArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ExportScript, '-Report', 'VetVisitsList')
if ($ExportDir) { $listArgs += @('-ExportDir', $ExportDir) }
if ($ConfigPath) { $listArgs += @('-ConfigPath', $ConfigPath) }
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& powershell.exe @listArgs 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
$listCode = $LASTEXITCODE
$ErrorActionPreference = $prevEap
if ($listCode -ne 0) {
    Log-Vet "ERROR: VetVisitsList failed with exit=$listCode"
    exit $listCode
}

$fid = [string]$script:BakaiFarmId
if ([string]::IsNullOrWhiteSpace($fid)) { throw "Missing farm_id in farm_identity.json (Run-VetVisitSync)" }
$dataRoot = if ($script:BakaiDataRoot) { $script:BakaiDataRoot } else { "C:\BakAI2_Data" }
$searchDirs = @(
    $ResolvedExportDir,
    (Join-Path $dataRoot "queue\pending"),
    (Join-Path $dataRoot "queue\verified"),
    (Join-Path $RepoRoot "backend\received_files\$fid\noa_vetvisits_list")
)
$listFile = foreach ($d in $searchDirs) {
    if (Test-Path -LiteralPath $d) {
        Get-ChildItem -LiteralPath $d -Filter "*noa_vetvisits_list_*.xlsx" -File -ErrorAction SilentlyContinue
    }
}
$latestList = $listFile | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
if (-not $latestList) {
    Log-Vet "ERROR: Could not locate exported noa_vetvisits_list_*.xlsx"
    exit 1
}
Log-Vet "Parsing planned visits list: $($latestList.FullName)"

$env:VET_LIST_PATH = $latestList.FullName
$py = @'
import json, os, polars as pl
from datetime import datetime
df = pl.read_excel(os.environ['VET_LIST_PATH'], has_header=False)
out = []
row_idx = 0
for i in range(2, df.height):
    raw = list(df.row(i))
    if not any(v is not None and str(v).strip() for v in raw):
        continue
    row_idx += 1
    d_val = str(raw[0] or '').strip()[:10]
    dt = None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d/%m/%y'):
        try:
            dt = datetime.strptime(d_val, fmt).date()
            break
        except ValueError:
            pass
    if dt is None:
        continue
    cnt_raw = str(raw[4] or '0').strip()
    try:
        cow_count = int(float(cnt_raw))
    except Exception:
        cow_count = 0
    out.append({
        'row': row_idx,
        'date_iso': dt.isoformat(),
        'ddmmyyyy': dt.strftime('%d%m%Y'),
        'visit_type': str(raw[2] or '').strip(),
        'cow_count': cow_count,
    })
print(json.dumps(out, ensure_ascii=True))
'@
$rowsJson = $py | python -
$parsedJson = ConvertFrom-Json -InputObject ($rowsJson -join "`n")
$visits = if ($null -eq $parsedJson) { @() } elseif ($parsedJson -is [System.Array]) { $parsedJson } else { @($parsedJson) }
Log-Vet "Parsed $($visits.Count) planned visits from list"

$cutoffIso = (Get-Date).Date.AddDays(-370).ToString('yyyy-MM-dd')
$todayIso = (Get-Date).Date.ToString('yyyy-MM-dd')
$toExport = New-Object System.Collections.Generic.List[object]

foreach ($v in $visits) {
    if ($AllLastYear) {
        if ($v.date_iso -lt $cutoffIso) { continue }
    } else {
        if ($v.row -gt $WatchTopRows) { break }
    }
    $prev = $done[$v.date_iso]
    if ($v.cow_count -le 0) {
        if ($prev -and [int]$prev.cow_count -gt 0) {
            Log-Vet "[CLEAR] date=$($v.date_iso) NOA cow_count dropped from $($prev.cow_count) to 0"
            $done[$v.date_iso] = @{ cow_count = 0; visit_type = $v.visit_type; row = [int]$v.row; synced_at = (Get-Date).ToString('s') }
            Save-VetState
        }
        continue
    }

    $reason = ""
    if (-not $prev) {
        $reason = "new_visit"
    } elseif ([int]$prev.cow_count -ne [int]$v.cow_count) {
        $reason = "count_changed($($prev.cow_count)->$($v.cow_count))"
    } elseif ($v.date_iso -ge $todayIso -and $prev.synced_at) {
        try {
            $lastDt = [datetime]::Parse($prev.synced_at)
            if (((Get-Date) - $lastDt).TotalMinutes -ge 30) { $reason = "upcoming_refresh" }
        } catch {}
    }

    if ($reason) {
        $toExport.Add([pscustomobject]@{ Visit = $v; Reason = $reason })
    }
}

Log-Vet "Selected $($toExport.Count) visits to export"
if ($toExport.Count -eq 0) {
    Log-Vet "No new or updated vet visits detected. Done."
    exit 0
}

$ran = 0
$failed = 0
$__batchFlag = Enter-BakaiBatchApprovalScope
foreach ($item in $toExport) {
    if ($MaxExports -gt 0 -and $ran -ge $MaxExports) { break }
    $v = $item.Visit
    $ran++
    Log-Vet "[EXPORT] row=$($v.row) date=$($v.date_iso) cows=$($v.cow_count) reason=$($item.Reason)"
    $detArgs = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ExportScript,
        '-Report', 'VetVisitDetail',
        '-VisitRow', [string]$v.row,
        '-VisitDate', $v.ddmmyyyy
    )
    if ($ExportDir) { $detArgs += @('-ExportDir', $ExportDir) }
    if ($ConfigPath) { $detArgs += @('-ConfigPath', $ConfigPath) }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & powershell.exe @detArgs 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($code -eq 0) {
        $done[$v.date_iso] = @{
            cow_count  = [int]$v.cow_count
            visit_type = $v.visit_type
            row        = [int]$v.row
            synced_at  = (Get-Date).ToString('s')
        }
        Save-VetState
        Log-Vet "[OK] row=$($v.row) date=$($v.date_iso)"
    } else {
        $failed++
        Log-Vet "[FAIL exit=$code] row=$($v.row) date=$($v.date_iso)"
        if ($code -eq 9) {
            Exit-BakaiBatchApprovalScope $__batchFlag
            Log-Vet "Human input detected (exit 9). Stopping safely and scheduling idle resume in +5m."
            $resArgs = @()
            if ($AllLastYear) { $resArgs += "-AllLastYear" }
            if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
            if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
            [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-VetVisitSync" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
            exit 9
        }
    }
    Start-Sleep -Seconds 1
}

Exit-BakaiBatchApprovalScope $__batchFlag
Log-Vet "VetVisitSync complete. Exported=$ran Failed=$failed TotalDone=$($done.Count)"
Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-VetVisitSync"
if ($failed -gt 0) { exit 1 }
exit 0
