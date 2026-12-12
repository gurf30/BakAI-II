param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('AllEvents','DiagTreat','Insem','Calvings','Abortions','DryOff','Exits','MilkReviews','VetVisits')]
    [string]$Report,
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$FromDate = "",
    [string]$ToDate = "",
    [int]$WaitExcelSeconds = 25,
    [int]$TitlePollCount = 8
)

function Format-NoaDateDdMmYy([string]$Raw) {
    $t = $Raw.Trim()
    if ($t -match '^\d{6}$') { return $t }
    foreach ($fmt in @('yyyy-MM-dd', 'dd/MM/yyyy', 'dd-MM-yyyy', 'ddMMyyyy')) {
        try {
            return [datetime]::ParseExact($t, $fmt, [System.Globalization.CultureInfo]::InvariantCulture).ToString('ddMMyy')
        } catch {}
    }
    throw "Invalid date '$Raw'. Use ddMMyy, yyyy-MM-dd, or dd/MM/yyyy."
}

$ErrorActionPreference = "Stop"
$RobotDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RobotDir "Bakai2_Paths.ps1")
$ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
. (Join-Path $RobotDir "Bakai2_HerdData.ps1") -AsLibrary -ExportDir $ExportDir -ConfigPath $ConfigPath

function Get-BakaiExitsDown {
    param(
        [string]$ConfigPath = "",
        [int]$Default = 14
    )

    $candidates = @()
    if ($ConfigPath) {
        $candidates += $ConfigPath
        $cfgDir = Split-Path -Parent $ConfigPath
        if ($cfgDir) { $candidates += (Join-Path $cfgDir "BakaiFarm.json") }
    }
    if ($script:BakaiConfigPath) {
        $resolvedDir = Split-Path -Parent $script:BakaiConfigPath
        if ($resolvedDir) { $candidates += (Join-Path $resolvedDir "BakaiFarm.json") }
    }
    $candidates += @(
        "C:\BakAI2_Data\config\BakaiFarm.json",
        "C:\AIShare\BakaiFarm.json",
        "C:\AIShare\AutoCopy\BakaiFarm.json"
    )
    if ($env:OneDrive) { $candidates += (Join-Path (Join-Path $env:OneDrive "AIShare") "BakaiFarm.json") }
    if ($env:USERPROFILE) { $candidates += (Join-Path $env:USERPROFILE "OneDrive\AIShare\BakaiFarm.json") }

    foreach ($path in ($candidates | Where-Object { $_ } | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            $cfg = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -ne $cfg -and $null -ne $cfg.noa -and $null -ne $cfg.noa.exits_down) {
                $parsed = 0
                if ([int]::TryParse(([string]$cfg.noa.exits_down).Trim(), [ref]$parsed) -and $parsed -ge 0 -and $parsed -le 40) {
                    $script:ExitsDownSource = $path
                    return $parsed
                }
            }
        } catch {}
    }

    $script:ExitsDownSource = "default"
    return $Default
}

$ExitsDown = Get-BakaiExitsDown -ConfigPath $ConfigPath -Default 14
$Down = @{
    AllEvents = 0; DiagTreat = 1; Insem = 6; Calvings = 7
    Abortions = 8; DryOff = 13; Exits = $ExitsDown
}
function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }
$WantedTitle = @{
    AllEvents = @( (U @(0x05DB,0x05DC,0x0020,0x05D4,0x05D0,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD)), (U @(0x05DB,0x05DC,0x0020,0x05D4,0x05D0,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD)) )
    DiagTreat = @( (U @(0x05D0,0x05D1,0x05D7,0x05E0,0x05D5,0x05EA,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x05D9,0x05DD)) )
    Insem = @( (U @(0x05D4,0x05D6,0x05E8,0x05E2,0x05D5,0x05EA)) )
    Calvings = @( (U @(0x05D4,0x05DE,0x05DC,0x05D8,0x05D5,0x05EA)) )
    Abortions = @( (U @(0x05D4,0x05E4,0x05DC,0x05D5,0x05EA)) )
    DryOff = @( (U @(0x05D9,0x05D1,0x05D5,0x05E9,0x05D9,0x05DD)) )
    Exits = @( (U @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D5,0x05EA)) )
}
# AllEvents is accepted with either spelling. The first entry above was duplicated; set both spellings.
$WantedTitle['AllEvents'] = @(
    (U @(0x05DB,0x05DC,0x0020,0x05D4,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD)),
    (U @(0x05DB,0x05DC,0x0020,0x05D4,0x05D0,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD))
)
$ReportListMark = U @(0x05E8,0x05E9,0x05D9,0x05DE,0x05EA,0x0020,0x05D0,0x05E8,0x05D5,0x05E2,0x05D9)
$Prefix = @{
    AllEvents = "noa_allevents"; DiagTreat = "noa_diagtreat"; Insem = "noa_insem"
    Calvings = "noa_calvings"; Abortions = "noa_abortions"; DryOff = "noa_dryoff"
    Exits = "noa_exits"; MilkReviews = "noa_milkreviews"; VetVisits = "noa_vetvisits"
}

function Close-EveryInnerWindow($NoaProc) {
    for ($r = 1; $r -le 6; $r++) {
        [void](Dismiss-NoaPrompts $NoaProc)
        $inners = @()
        if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) { $inners = @(Get-NoaInnerList $NoaProc) }
        if ($inners.Count -eq 0) { break }
        Log-Step "Closing inner window before $Report (remaining=$($inners.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 800
    }
}

function Focus-NewestInner($proc) {
    $newest = $null
    foreach ($h in @(Get-NoaInnerList $proc)) { $newest = $h }
    if ($newest) {
        [NoaWin32]::ActivateMdi([IntPtr]$newest)
        Pump 500
    }
}

function Post-NoaCommand([int]$CommandId) {
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Log-Step "Posting NOA command $CommandId"
    [void][NoaWin32]::PostMessage($script:NoaHwnd, 0x0111, [IntPtr]$CommandId, [IntPtr]::Zero)
    Pump 1500
}

function Open-EventList($proc, $DownCount) {
    Post-NoaCommand 10073
    $dialog = $null
    foreach ($h in @(Get-NoaInnerList $proc)) {
        $title = ""
        try { $title = [string](Get-NoaTitle $h) } catch {}
        if ($title -like ("*" + (U @(0x05D0,0x05E8,0x05D5,0x05E2)) + "*")) { $dialog = $h }
    }
    if (-not $dialog) { throw "The event-list selector did not open" }
    [NoaWin32]::ActivateMdi([IntPtr]$dialog)
    Pump 400
    Log-Step "Event-list selector focused, down=$DownCount"
    1..3 | ForEach-Object { Send '{TAB}' 120 }
    1..20 | ForEach-Object { Send '{UP}' 60 }
    if ($DownCount -gt 0) { 1..$DownCount | ForEach-Object { Send '{DOWN}' 80 } }
    Pump 400
    $from = if ($FromDate) { Format-NoaDateDdMmYy $FromDate } else { (Get-Date).AddDays(-30).ToString('ddMMyy') }
    $to = if ($ToDate) { Format-NoaDateDdMmYy $ToDate } else { (Get-Date).ToString('ddMMyy') }
    Log-Step "Event range $from-$to"
    Send '{TAB}' 200
    Send $from 150
    Send '{TAB}' 200
    Send $to 150
    Send '{TAB}' 200
    Send '{ENTER}' 500
    $matched = Wait-ReportTitle
    if (-not $matched) { throw "The $Report window did not open" }
    Log-Step "Report window confirmed: $matched"
}

function Wait-ReportTitle {
    $wanted = @($WantedTitle[$Report])
    for ($poll = 1; $poll -le $TitlePollCount; $poll++) {
        Pump 3000
        $titles = @()
        $noa = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
        if ($noa -and (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue)) {
            foreach ($h in @(Get-NoaInnerList $noa)) {
                try { $titles += [string](Get-NoaTitle $h) } catch {}
            }
        }
        if ($noa) {
            foreach ($h in @([BkNoaWin]::TopWindows([uint32]$noa.Id))) {
                try {
                    $topTitle = [string](Get-NoaTitle $h)
                    if ($topTitle) { $titles += $topTitle }
                } catch {}
            }
        }
        $shown = @($titles | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -Unique)
        if ($poll -eq 1 -or $poll -eq 8) { Log-Step ("Visible titles: " + ($shown -join " | ")) }
        if (@($shown | Where-Object { $_ -like "*GBL*" }).Count -gt 0) {
            throw "NOA rejected the event parameters"
        }
        $reportTitles = @($shown | Where-Object { $_ -like "*$ReportListMark*" })
        if ($reportTitles.Count -eq 0) {
            Log-Step "Title poll $poll/8: report window not visible yet"
            continue
        }
        foreach ($title in $reportTitles) {
            foreach ($name in $wanted) {
                if ($title -like "*$name*") { return $title }
            }
        }
        throw "Wrong report on screen: $($reportTitles -join ' | ')"
    }
    return $null
}

$ExitCode = 1
try {
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    $BannerForm = Start-Banner
    Log-Step "Bakai2_Export $Report"
    Pump 1500
    . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    if (-not (Test-Path $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1200
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    $script:NoaHwnd = Get-NoaMainHandle $proc
    Log-Step "NOA attached (PID=$($proc.Id)) frame=$script:NoaHwnd"
    Close-EveryInnerWindow $proc
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Send '{ESC}' 200

    if ($Down.ContainsKey($Report)) {
        if ($Report -eq 'Exits') {
            Log-Step "Exits down count=$ExitsDown (source=$script:ExitsDownSource)"
        }
        Open-EventList $proc ([int]$Down[$Report])
    } elseif ($Report -eq 'VetVisits') {
        Log-Step "Opening planned veterinary visits"
        Post-NoaCommand 10052
        Focus-NewestInner $proc
        Pump 3000
    } else {
        Log-Step "Opening milk-review list"
        Post-NoaCommand 10128
        Focus-NewestInner $proc
        Pump 3000
    }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $knownBooks = Get-ExcelNameMap
    $script:ExportTitleNeedle = ""
    $script:ExportFilePrefix = $Prefix[$Report]
    Log-Step ("Export file prefix " + $script:ExportFilePrefix)

    Invoke-ProvenHerdExport $proc
    $found = $null
    for ($i = 1; $i -le $WaitExcelSeconds; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
        if ($found) { break }
    }
    if (-not $found) { throw "A new Excel workbook did not open" }
    Log-Step "New workbook $($found.Name) A1=$($found.A1)"

    $sheetMark = Wait-NoaSheetReady $found.Book $script:ExportFilePrefix
    Log-Step "Sheet accepted: $sheetMark"

    $rangeTag = if ($FromDate -or $ToDate) {
        $fTag = if ($FromDate) { Format-NoaDateDdMmYy $FromDate } else { "30d" }
        $tTag = if ($ToDate) { Format-NoaDateDdMmYy $ToDate } else { "now" }
        "_hist_${fTag}_${tTag}"
    } else { "" }
    $target = Join-Path $ExportDir "$($script:ExportFilePrefix)${rangeTag}_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel = $found.App
    $wb = $found.Book
    $excel.DisplayAlerts = $false
    $wb.SaveAs($target, 51)
    Log-Step "SUCCESS: Saved $target ($((Get-Item $target).Length) bytes)"
    $wb.Saved = $true
    $wb.Close($false)
    $remaining = 0
    try { $remaining = [int]$excel.Workbooks.Count } catch { $remaining = -1 }
    if ($remaining -eq 0) { $excel.Quit() }
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
    Pump 600
    foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
        if ($existingExcelPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
    }
    Close-EveryInnerWindow $proc
    Log-Step "DONE: $Report"
    $ExitCode = 0
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    $ExitCode = 1
} finally {
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
    try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode
