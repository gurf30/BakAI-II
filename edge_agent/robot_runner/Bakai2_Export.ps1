param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('AllEvents','DiagTreat','Insem','Calvings','Abortions','DryOff','Exits','MilkReviews','VetVisits','VetVisitsList','VetVisitDetail')]
    [string]$Report,
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$FromDate = "",
    [string]$ToDate = "",
    [int]$VisitRow = 0,
    [string]$VisitDate = "",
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

function Get-BakaiReportDownMap {
    param(
        [string]$ConfigPath = "",
        [int]$DefaultExits = 14
    )

    $down = @{
        AllEvents = 0; DiagTreat = 1; Insem = 6; Calvings = 7
        Abortions = 8; DryOff = 13; Exits = $DefaultExits
    }
    $script:ReportDownSource = "default"
    $script:ExitsDownSource = "default"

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
        "C:\AIShare\BakaiFarm.json"
    )
    if ($env:OneDrive) { $candidates += (Join-Path (Join-Path $env:OneDrive "AIShare") "BakaiFarm.json") }
    if ($env:USERPROFILE) { $candidates += (Join-Path $env:USERPROFILE "OneDrive\AIShare\BakaiFarm.json") }

    foreach ($path in ($candidates | Where-Object { $_ } | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            $cfg = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -eq $cfg -or $null -eq $cfg.noa) { continue }
            $loaded = $false
            if ($null -ne $cfg.noa.exits_down) {
                $parsed = 0
                if ([int]::TryParse(([string]$cfg.noa.exits_down).Trim(), [ref]$parsed) -and $parsed -ge 0 -and $parsed -le 40) {
                    $down["Exits"] = $parsed
                    $loaded = $true
                }
            }
            if ($null -ne $cfg.noa.report_down) {
                foreach ($prop in $cfg.noa.report_down.PSObject.Properties) {
                    $k = [string]$prop.Name
                    if ($down.ContainsKey($k) -and $null -ne $prop.Value) {
                        $parsed = 0
                        if ([int]::TryParse(([string]$prop.Value).Trim(), [ref]$parsed) -and $parsed -ge 0 -and $parsed -le 40) {
                            $down[$k] = $parsed
                            $loaded = $true
                        }
                    }
                }
            }
            if ($loaded) {
                $script:ReportDownSource = $path
                $script:ExitsDownSource = $path
                return $down
            }
        } catch {}
    }

    return $down
}

$Down = Get-BakaiReportDownMap -ConfigPath $ConfigPath -DefaultExits 14
$ExitsDown = $Down["Exits"]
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
    VetVisitsList = "noa_vetvisits_list"; VetVisitDetail = "noa_vetvisit_detail"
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
    if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
        . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    }
    $BannerForm = Start-Banner
    Log-Step "Bakai2_Export $Report - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject "NOA Export: $Report" -WaitSeconds 10 -ApproveGraceSeconds 2)) {
            Log-Step "Pre-run confirmation declined or user active (exit 9)"
            try { Hide-Banner } catch {}
            exit 9
        }
    } else { Pump 5000 }
    Enable-HumanGuard
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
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
        Log-Step "Opening planned veterinary callups (10052)"
        Post-NoaCommand 10052
        Focus-NewestInner $proc
        Pump 3000
    } elseif ($Report -eq 'VetVisitsList') {
        Log-Step "Opening planned veterinary visits list (10042)"
        Post-NoaCommand 10042
        Focus-NewestInner $proc
        Pump 2500
    } elseif ($Report -eq 'VetVisitDetail') {
        if ($VisitRow -lt 1) { throw "VetVisitDetail requires -VisitRow >= 1" }
        Log-Step "Opening planned visits list (10042) for VetVisitDetail row=$VisitRow"
        Post-NoaCommand 10042
        Focus-NewestInner $proc
        Pump 2500
        $inners = @(Get-NoaInnerList $proc)
        if ($inners.Count -gt 0) { [void][NoaWin32]::FocusLargestGrid([IntPtr]$inners[-1]); Pump 250 }
        1..5 | ForEach-Object { Send '{UP}' 40 }
        if ($VisitRow -gt 1) {
            1..($VisitRow - 1) | ForEach-Object { Send '{DOWN}' 65 }
        }
        Pump 800
        Log-Step "Opening VetVisitDetail row=$VisitRow via command 10244"
        Post-NoaCommand 10244
        Pump 2500
        $detailNeedle = U @(0x05D1,0x05E0,0x05D9,0x002D,0x05D1,0x05E7,0x05E8,0x0020,0x05DC,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05E8,0x05D5,0x05E4,0x05D0)
        $detailWin = $null
        for ($w = 1; $w -le 8; $w++) {
            foreach ($inH in @(Get-NoaInnerList $proc)) {
                $wt = ""
                try { $wt = [string](Get-NoaTitle $inH) } catch {}
                if ($wt -like "*$detailNeedle*") { $detailWin = $inH; break }
            }
            if ($detailWin) { break }
            Pump 500
        }
        if (-not $detailWin) { throw "VetVisitDetail window did not open for row=$VisitRow" }
        $detailTitle = [string](Get-NoaTitle $detailWin)
        if ($VisitDate -match '^(\d{2})(\d{2})\d{2}(\d{2})$') {
            $expectedShort = "$($Matches[1])/$($Matches[2])/$($Matches[3])"
            if ($detailTitle -notlike "*$expectedShort*") {
                throw "VetVisitDetail date mismatch for row=${VisitRow}: expected '$expectedShort', got '$detailTitle'"
            }
        }
        [void][NoaWin32]::ActivateMdi([IntPtr]$detailWin)
        Log-Step "VetVisitDetail window: $detailTitle"
        Pump 1200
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

    if (@('VetVisitsList', 'VetVisitDetail') -contains $Report) {
        if (-not (Dismiss-NoaPrompts $proc)) { throw "A NOA dialog is still open, export was not started" }
        $grids = @(Get-NoaGrids $script:NoaHwnd)
        if ($grids.Count -le 0) { throw "No pbdw grid found for $Report" }
        $expCmd = if ($Report -eq 'VetVisitDetail') { 10306 } else { 10223 }
        Post-NoaCommand $expCmd
        $selector = $null
        for ($s = 1; $s -le 10; $s++) {
            Pump 500
            $fg = [NOACore]::GetForegroundWindow()
            $t = ""
            try { $t = [string](Get-NoaTitle $fg) } catch {}
            if ($t -like "*$HebExport*") { $selector = $fg; break }
            foreach ($dlg in @(Get-NoaDialogs $proc)) {
                $dt = ""
                try { $dt = [string](Get-NoaTitle $dlg) } catch {}
                if ($dt -like "*$HebExport*") { $selector = $dlg; break }
            }
            if ($selector) { break }
        }
        if (-not $selector) { throw "Export selector did not open after WM_COMMAND 10223" }
        if (-not (Confirm-ExportSelector $selector)) { throw "Export selector buttons were not clicked" }
    } else {
        Invoke-ProvenHerdExport $proc
    }
    $found = $null
    for ($i = 1; $i -le $WaitExcelSeconds; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
        if ($found) { break }
    }
    if (-not $found) { throw "A new Excel workbook did not open" }
    Log-Step "New workbook $($found.Name) A1=$($found.A1)"

    $sheetMark = Wait-NoaSheetReady $found.Book $script:ExportFilePrefix
    $excel = $found.App
    $wb = $found.Book
    if ($sheetMark -eq 'EMPTY_SHEET') {
        Log-Step "EMPTY_OK: 0 data rows for $Report ($FromDate..$ToDate); skipping file save"
    } else {
        Log-Step "Sheet accepted: $sheetMark"
        $rangeTag = if ($Report -eq 'VetVisitDetail') {
            $vTag = ($VisitDate -replace '[^0-9]', '')
            if (-not $vTag) { $vTag = (Get-Date -Format 'ddMMyyyy') }
            "_${vTag}_r${VisitRow}"
        } elseif ($FromDate -or $ToDate) {
            $fTag = if ($FromDate) { Format-NoaDateDdMmYy $FromDate } else { "30d" }
            $tTag = if ($ToDate) { Format-NoaDateDdMmYy $ToDate } else { "now" }
            "_hist_${fTag}_${tTag}"
        } else { "" }
        $target = Join-Path $ExportDir "$($script:ExportFilePrefix)${rangeTag}_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
        $excel.DisplayAlerts = $false
        $wb.SaveAs($target, 51)
        Log-Step "SUCCESS: Saved $target ($((Get-Item $target).Length) bytes)"
    }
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
