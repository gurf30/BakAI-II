param(
    [switch]$AllHistory,
    [ValidateSet(6, 12)]
    [int]$ChunkMonths = 6,
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$StateFile = "C:\BakAI2_Data\config\milkreviews_done.json",
    [string]$LogFile = "C:\BakAI2_Data\logs\milkreview_sync.log",
    [switch]$RefreshList,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$RunnerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DetailScript = Join-Path $RunnerDir "Bakai2_MilkReviewDetail.ps1"
$ListScript = Join-Path $RunnerDir "Bakai2_Export.ps1"
$RepoRoot = (Resolve-Path (Join-Path $RunnerDir "..\..")).Path
. (Join-Path $RunnerDir "Bakai2_Paths.ps1")
$ResolvedExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
$__batchFlag = Enter-BakaiBatchApprovalScope

$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$stateDir = Split-Path -Parent $StateFile
if ($stateDir -and -not (Test-Path -LiteralPath $stateDir)) { New-Item -ItemType Directory -Path $stateDir -Force | Out-Null }

function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }
$ResultsStatus = U @(0x05D4,0x05D2,0x05D9,0x05E2,0x05D5,0x0020,0x05EA,0x05D5,0x05E6,0x05D0,0x05D5,0x05EA)

function Log-Milk([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Msg"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

function Test-QuietSlot {
    $now = Get-Date
    if ($now.Minute -ge 25 -and $now.Minute -le 35) { return $false }
    if ($now.Hour -eq 5 -and $now.Minute -ge 50) { return $false }
    if ($now.Hour -eq 6 -and $now.Minute -le 20) { return $false }
    return $true
}

if (-not $Force -and -not (Test-QuietSlot)) {
    Log-Milk "Skip: this minute belongs to the morning export (06:00) or VetVisitWatch (:30)."
    exit 0
}

$done = @{}
if (Test-Path -LiteralPath $StateFile) {
    try {
        $raw = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $raw.PSObject.Properties) { $done[$p.Name] = $p.Value }
    } catch {}
}

function Save-MilkState {
    ($done | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

function Find-LatestList {
    $fid = [string]$script:BakaiFarmId
    if ([string]::IsNullOrWhiteSpace($fid)) { throw "Missing farm_id in farm_identity.json (Run-MilkReviewSync)" }
    $dataRoot = if ($script:BakaiDataRoot) { $script:BakaiDataRoot } else { "C:\BakAI2_Data" }
    $dirs = @(
        $ResolvedExportDir,
        (Join-Path $dataRoot "queue\verified"),
        (Join-Path $RepoRoot "backend\received_files\$fid\noa_milkreviews")
    )
    $files = foreach ($d in $dirs) {
        if (Test-Path -LiteralPath $d) {
            Get-ChildItem -LiteralPath $d -Filter "noa_milkreviews_*.xlsx" -File -ErrorAction SilentlyContinue
        }
    }
    return $files | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
}

$list = Find-LatestList
$needList = $RefreshList -or (-not $list) -or ((-not $AllHistory) -and (((Get-Date) - $list.LastWriteTime).TotalHours -gt 20))
if ($needList) {
    Log-Milk "Exporting the milk-review list"
    $listArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ListScript, '-Report', 'MilkReviews')
    if ($ExportDir) { $listArgs += @('-ExportDir', $ExportDir) }
    if ($ConfigPath) { $listArgs += @('-ConfigPath', $ConfigPath) }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & powershell.exe @listArgs 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
    $listCode = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($listCode -ne 0) {
        Log-Milk "ERROR: MilkReviews list failed with exit=$listCode"
        if ($listCode -eq 9) {
            Exit-BakaiBatchApprovalScope $__batchFlag
            $resArgs = @("-Force")
            if ($AllHistory) { $resArgs += "-AllHistory" }
            if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
            if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
            [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-MilkReviewSync" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
        }
        Exit-BakaiBatchApprovalScope $__batchFlag
        exit $listCode
    }
    $list = Find-LatestList
}
if (-not $list) {
    Log-Milk "ERROR: no noa_milkreviews_ workbook was found"
    exit 1
}
Log-Milk "List file $($list.FullName)"

$env:MILK_LIST_PATH = $list.FullName
$env:MILK_STATUS = $ResultsStatus
$pyList = @'
import json, os, polars as pl
from datetime import datetime
df = pl.read_excel(os.environ["MILK_LIST_PATH"], has_header=False)
want = os.environ.get("MILK_STATUS", "")
out = []
row_idx = 0
for i in range(2, df.height):
    raw = list(df.row(i))
    if not any(v is not None and str(v).strip() for v in raw):
        continue
    row_idx += 1
    d_val = str(raw[1] or "").strip()[:10]
    dt = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            dt = datetime.strptime(d_val, fmt).date()
            break
        except ValueError:
            pass
    if dt is None:
        continue
    status = str(raw[3] or "").strip()
    out.append({
        "row": row_idx,
        "date_iso": dt.isoformat(),
        "status": status,
        "kind": str(raw[4] or "").strip(),
        "results": status == want,
    })
print(json.dumps(out, ensure_ascii=True))
'@
$rowsJson = $pyList | python -
$parsed = ConvertFrom-Json -InputObject ($rowsJson -join "`n")
$reviews = if ($null -eq $parsed) { @() } elseif ($parsed -is [System.Array]) { $parsed } else { @($parsed) }
$ready = @($reviews | Where-Object { $_.results })
Log-Milk "Parsed $($reviews.Count) reviews, $($ready.Count) with results"

if ($ready.Count -eq 0) {
    Log-Milk "No milk reviews with results. Done."
    exit 0
}

$earliest = ($ready | ForEach-Object { [datetime]$_.date_iso } | Measure-Object -Minimum).Minimum
$latest = ($ready | ForEach-Object { [datetime]$_.date_iso } | Measure-Object -Maximum).Maximum
$today = (Get-Date).Date
if ($latest -gt $today) { $latest = $today }
$horizon = $today
if ($latest -gt $horizon) { $horizon = $latest }

function Get-ChunkWindows([datetime]$From, [datetime]$To, [int]$Months) {
    $alignedMonth = [int]([math]::Floor(($From.Month - 1) / $Months) * $Months) + 1
    $cursor = Get-Date -Year $From.Year -Month $alignedMonth -Day 1
    $out = @()
    while ($cursor.Date -le $To.Date) {
        $end = $cursor.AddMonths($Months).AddDays(-1).Date
        $start = $cursor.Date
        if ($start -lt $From.Date) { $start = $From.Date }
        if ($end -gt $To.Date) { $end = $To.Date }
        if ($start -le $end) {
            $out += [pscustomobject]@{ From = $start; To = $end }
        }
        $cursor = $cursor.AddMonths($Months)
    }
    return $out
}

$windows = @(Get-ChunkWindows $earliest $horizon $ChunkMonths)
if (-not $AllHistory) {
    $recentFrom = $today.AddDays(-200)
    $windows = @($windows | Where-Object { $_.To -ge $recentFrom })
}

$pending = @()
foreach ($w in $windows) {
    $inside = @($ready | Where-Object {
        $d = [datetime]$_.date_iso
        $d -ge $w.From -and $d -le $w.To -and -not $done.ContainsKey($_.date_iso)
    })
    if ($inside.Count -gt 0) { $pending += [pscustomobject]@{ Window = $w; Missing = $inside.Count } }
}
Log-Milk "Chunks=$($windows.Count) pending=$($pending.Count) chunkMonths=$ChunkMonths allHistory=$AllHistory"
if ($pending.Count -eq 0) {
    Log-Milk "No new milk-review chunks. Done."
    exit 0
}

function Get-FileDates([string]$Path) {
    $env:MILK_XLSX = $Path
    $py = @'
import json, os, polars as pl
df = pl.read_excel(os.environ["MILK_XLSX"], has_header=False)
counts = {}
for v in df.get_column("column_1").to_list():
    if v is None:
        continue
    if hasattr(v, "strftime"):
        key = v.strftime("%Y-%m-%d")
    else:
        s = str(v).strip()
        if len(s) >= 10 and s[4] == "-" and s[0].isdigit():
            key = s[:10]
        else:
            continue
    counts[key] = counts.get(key, 0) + 1
print(json.dumps(counts, ensure_ascii=True))
'@
    $json = $py | python -
    return (ConvertFrom-Json -InputObject ($json -join "`n"))
}

$ran = 0
$failed = 0
foreach ($item in $pending) {
    $w = $item.Window
    $fromS = $w.From.ToString('yyyy-MM-dd')
    $toS = $w.To.ToString('yyyy-MM-dd')
    $ran++
    Log-Milk "[EXPORT] $fromS .. $toS missing=$($item.Missing)"
    $args = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $DetailScript,
        '-FromDate', $fromS, '-ToDate', $toS
    )
    if ($ExportDir) { $args += @('-ExportDir', $ExportDir) }
    if ($ConfigPath) { $args += @('-ConfigPath', $ConfigPath) }
    $before = Get-Date
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & powershell.exe @args 2>&1 | ForEach-Object { Add-Content -LiteralPath $LogFile -Value "$_" -Encoding UTF8 }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) {
        $failed++
        Log-Milk "[FAIL exit=$code] $fromS .. $toS"
        if ($code -eq 9) {
            Exit-BakaiBatchApprovalScope $__batchFlag
            Log-Milk "Human input detected (exit 9). Stopping and scheduling idle resume (5m no PC activity)."
            $resArgs = @("-Force")
            if ($AllHistory) { $resArgs += "-AllHistory" }
            if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
            if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
            [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-MilkReviewSync" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
            exit 9
        }
        Exit-BakaiBatchApprovalScope $__batchFlag
        exit 1
    }
    $newFile = Get-ChildItem -LiteralPath $ResolvedExportDir -Filter "noa_milkreview_detail_*.xlsx" -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge $before.AddSeconds(-5) } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $newFile) {
        Log-Milk "ERROR: export reported success but no new workbook was found"
        exit 1
    }
    $counts = Get-FileDates $newFile.FullName
    $stamp = (Get-Date).ToString('s')
    if ($counts) {
        foreach ($p in $counts.PSObject.Properties) {
            $done[$p.Name] = @{
                rows = [int]$p.Value
                file = $newFile.Name
                synced_at = $stamp
                in_file = $true
            }
        }
    }
    foreach ($rev in $ready) {
        $d = [datetime]$rev.date_iso
        if ($d -lt $w.From -or $d -gt $w.To) { continue }
        if ($done.ContainsKey($rev.date_iso) -and $done[$rev.date_iso].in_file) { continue }
        $done[$rev.date_iso] = @{
            rows = 0
            file = $newFile.Name
            synced_at = $stamp
            in_file = $false
            reason = "not_in_routine_export"
        }
    }
    Save-MilkState
    Log-Milk "[OK] $fromS .. $toS file=$($newFile.Name)"
}

Log-Milk "MilkReviewSync complete. Chunks=$ran Failed=$failed Tracked=$($done.Count)"
Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-MilkReviewSync"
Exit-BakaiBatchApprovalScope $__batchFlag
if ($failed -gt 0) { exit 1 }
exit 0
