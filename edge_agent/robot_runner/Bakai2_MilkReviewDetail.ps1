param(
    [string]$FromDate = "",
    [string]$ToDate = "",
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [int]$WaitReportSeconds = 90,
    [int]$WaitExcelSeconds = 90,
    [int]$WaitSheetSeconds = 240
)

$ErrorActionPreference = "Stop"

function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }

function Convert-RequestDate([string]$Raw) {
    $t = $Raw.Trim()
    $culture = [System.Globalization.CultureInfo]::InvariantCulture
    foreach ($fmt in @('yyyy-MM-dd', 'dd/MM/yyyy', 'dd-MM-yyyy', 'ddMMyyyy', 'ddMMyy')) {
        try {
            $d = [datetime]::ParseExact($t, $fmt, $culture)
            return [pscustomobject]@{ Date = $d.Date; Digits = $d.ToString('ddMMyy') }
        } catch {}
    }
    throw "Invalid date '$Raw'. Use yyyy-MM-dd, dd/MM/yyyy, or ddMMyy."
}

if (-not $FromDate -and -not $ToDate) {
    $today = Get-Date
    $startMonth = $(if ($today.Month -le 6) { 1 } else { 7 })
    $FromDate = (Get-Date -Year $today.Year -Month $startMonth -Day 1).ToString('yyyy-MM-dd')
    $ToDate = $today.ToString('yyyy-MM-dd')
}
$From = Convert-RequestDate $FromDate
$To = Convert-RequestDate $ToDate
if ($From.Date -gt $To.Date) { throw "FromDate is after ToDate." }
$SpanDays = [int]($To.Date - $From.Date).TotalDays
if ($SpanDays -gt 370) {
    throw "Date range is $SpanDays days. Excel load of a multi-year milk report is too slow. Use a half-year or a single year (Run-MilkReviewSync.ps1 splits history)."
}

$RobotDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RobotDir "Bakai2_Paths.ps1")
$ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
. (Join-Path $RobotDir "Bakai2_HerdData.ps1") -AsLibrary -ExportDir $ExportDir -ConfigPath $ConfigPath
if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
    . (Join-Path $RobotDir "NOA_RobotCore.ps1")
}

if (-not ('NoaUniType' -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class NoaUniType {
    [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit)] public struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public InputUnion u; }
    [DllImport("user32.dll", SetLastError = true)] public static extern uint SendInput(uint n, INPUT[] inputs, int size);
    static void Key(char c, bool up) {
        INPUT[] a = new INPUT[1];
        a[0].type = 1;
        a[0].u.ki.wScan = (ushort)c;
        a[0].u.ki.dwFlags = up ? 0x0006u : 0x0004u;
        SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
    }
    public static void Type(string text, int delayMs) {
        foreach (char c in text) { Key(c, false); Key(c, true); System.Threading.Thread.Sleep(delayMs); }
    }
}
"@
}
if (-not ('NoaMouse' -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class NoaMouse {
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e);
    public static void DoubleClick(int x, int y) {
        SetCursorPos(x, y);
        System.Threading.Thread.Sleep(60);
        mouse_event(2, 0, 0, 0, System.UIntPtr.Zero);
        System.Threading.Thread.Sleep(40);
        mouse_event(4, 0, 0, 0, System.UIntPtr.Zero);
        System.Threading.Thread.Sleep(70);
        mouse_event(2, 0, 0, 0, System.UIntPtr.Zero);
        System.Threading.Thread.Sleep(40);
        mouse_event(4, 0, 0, 0, System.UIntPtr.Zero);
    }
}
"@
}

# Measured on farm 0320013, 13/12/2026, window "previous milk tests per cow".
# Summary-list row pitch is 18px. Row 9 (previous-tests report) is 8 rows under row 1.
# The by-dates radio and the two date boxes sit inside pbdw 1006.
$RowPitch = 18
$Row9Offset = 8 + (8 * $RowPitch)
$RadioDx = 319
$RadioDy = 103
$FromDx = 113
$FromDy = 104
$ToDx = 113
$ToDy = 132

$FilterText = U @(0x05E9,0x05E7,0x05D9,0x05DC,0x05D5,0x05EA,0x0020,0x05D7,0x05DC,0x05D1)
$SummaryWord = U @(0x05E1,0x05D9,0x05DB,0x05D5,0x05DD)
$ParamsWord = U @(0x05E4,0x05E8,0x05DE,0x05D8,0x05E8,0x05D9,0x05DD)
$PreviousWord = U @(0x05E7,0x05D5,0x05D3,0x05DE,0x05D5,0x05EA)
$TitleNeedle = U @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D5,0x05EA,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05E7,0x05D5,0x05D3,0x05DE,0x05D5,0x05EA)
$HeadDate = U @(0x05EA,0x05D0,0x05E8,0x05D9,0x05DA,0x0020,0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05EA)
$HeadFat = U @(0x05D0,0x05D7,0x05D5,0x05D6,0x0020,0x05E9,0x05D5,0x05DE,0x05DF)
$HeadProtein = U @(0x05D0,0x05D7,0x05D5,0x05D6,0x0020,0x05D7,0x05DC,0x05D1,0x05D5,0x05DF)
$HeadScc = U @(0x05EA,0x05D0,0x05D9,0x05DD,0x0020,0x05E1,0x05D5,0x05DE,0x05D8,0x05D9,0x05DD)
$Prefix = "noa_milkreview_detail"

function Assert-FarmIdentity {
    $idPath = if ($ConfigPath) { $ConfigPath } else { "C:\BakAI2_Data\config\farm_identity.json" }
    if (-not (Test-Path -LiteralPath $idPath)) { throw "Farm identity file is missing: $idPath" }
    $id = Get-Content -Raw -Encoding UTF8 -LiteralPath $idPath | ConvertFrom-Json
    $fid = ([string]$id.farm_id).Trim()
    if (-not $fid) { throw "Farm identity is missing farm_id in $idPath" }
    Log-Step "Farm identity $fid ($($id.farm_name))"
}

function Close-EveryInnerWindow($NoaProc) {
    for ($r = 1; $r -le 10; $r++) {
        [void](Dismiss-NoaPrompts $NoaProc)
        $inners = @()
        if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) { $inners = @(Get-NoaInnerList $NoaProc) }
        if ($inners.Count -eq 0) { break }
        Log-Step "Closing inner window (remaining=$($inners.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 500
    }
}

function Open-ReportsList($NoaProc) {
    for ($t = 1; $t -le 3; $t++) {
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
        Send '{ESC}' 200
        Log-Step "Opening the reports list attempt $t"
        Send-AltMenu ([string][char]0x05D6) ([string][char]0x05E8) 1400
        for ($w = 1; $w -le 8; $w++) {
            Pump 400
            $h = Get-NoaReportsListHandle $NoaProc
            if ($h -ne [IntPtr]::Zero) { return $h }
        }
    }
    throw "The NOA reports list did not open"
}

function Find-FilterBox([IntPtr]$ListWin) {
    $best = [IntPtr]::Zero
    foreach ($h in @([BkField]::Kids($ListWin))) {
        try { if (-not [BkField]::Vis($h)) { continue } } catch { continue }
        if ([BkField]::Cls($h) -notmatch '^(Edit|PBEDIT)$') { continue }
        if ([BkField]::W($h) -ge 60 -and [BkField]::H($h) -le 40) { $best = [IntPtr]$h }
    }
    return $best
}

function Get-InnerByNeedle($NoaProc, [string]$Needle, [string]$Exclude) {
    foreach ($h in @(Get-NoaInnerList $NoaProc)) {
        $t = ""
        try { $t = [string](Get-NoaTitle $h) } catch {}
        if ($Needle -and $t -notlike "*$Needle*") { continue }
        if ($Exclude -and $t -like "*$Exclude*") { continue }
        return [pscustomobject]@{ Handle = [IntPtr]$h; Title = $t }
    }
    return $null
}

function Wait-Inner($NoaProc, [string]$Needle, [string]$Exclude, [int]$Seconds) {
    $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) {
        $hit = Get-InnerByNeedle $NoaProc $Needle $Exclude
        if ($hit) { return $hit }
        Pump 500
    }
    return $null
}

function Test-NoaTransferOpen($NoaProc) {
    foreach ($d in @(Get-NoaDialogs $NoaProc)) {
        $dt = ""
        try { $dt = [string](Get-NoaTitle $d) } catch {}
        if ([string]::IsNullOrWhiteSpace($dt) -and [BkBtn]::Find($d, 1000) -ne [IntPtr]::Zero) { return $true }
    }
    return $false
}

function Convert-ExcelDate($Value) {
    $n = 0.0
    if ($Value -is [double] -or $Value -is [int] -or $Value -is [decimal] -or $Value -is [float]) {
        $n = [double]$Value
    } elseif ($Value -is [string] -and $Value -match '^\d+(\.\d+)?$') {
        $n = [double]$Value
    } else {
        return $null
    }
    if ($n -lt 20000 -or $n -gt 80000) { return $null }
    return ([datetime]'1899-12-30').AddDays([math]::Floor($n)).Date
}

$BannerForm = $null
$wb = $null
$proc = $null
$ExitCode = 1
try {
    Assert-FarmIdentity
    if (-not (Test-Path -LiteralPath $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }
    $BannerForm = Start-Banner
    Log-Step "Milk review detail $($From.Digits)-$($To.Digits) ($SpanDays days) - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject "NOA MilkReview ($($From.Digits)-$($To.Digits))" -WaitSeconds 10 -ApproveGraceSeconds 2)) {
            Log-Step "Pre-run confirmation declined or user active (exit 9)"
            try { Hide-Banner } catch {}
            exit 9
        }
    } else { Pump 5000 }
    Enable-HumanGuard

    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 800
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    $script:NoaHwnd = Get-NoaMainHandle $proc
    Log-Step "NOA attached PID=$($proc.Id)"
    Close-EveryInnerWindow $proc

    $listWin = Open-ReportsList $proc
    [void][NoaWin32]::ActivateMdi([IntPtr]$listWin)
    Pump 400
    $filter = Find-FilterBox ([IntPtr]$listWin)
    if ($filter -eq [IntPtr]::Zero) { throw "The reports filter box was not found" }
    if ([string][NOACore]::Text($filter)) {
        [void][NOACore]::SetText($filter, '')
        Pump 250
    }
    [void][NOACore]::FocusIt($filter)
    Pump 200
    Mark-OwnInput 4000
    [NoaUniType]::Type($FilterText, 90)
    Pump 1000
    Log-Step "Filter holds '$([NOACore]::Text($filter))'"
    $listGrid = [NoaWin32]::FocusLargestGrid([IntPtr]$listWin)
    $listBox = [BkField]::Box([IntPtr]$listGrid)
    Mark-OwnInput 2000
    [NoaMouse]::DoubleClick(([int](($listBox.L + $listBox.R) / 2)), ([int]$listBox.T + 28))
    $summary = Wait-Inner $proc $SummaryWord "" 12
    if (-not $summary) { throw "The milk-test summary list did not open" }
    Log-Step "Summary list '$($summary.Title)'"

    [void][NoaWin32]::ActivateMdi($summary.Handle)
    $sumGrid = [NoaWin32]::FocusLargestGrid($summary.Handle)
    $sumBox = [BkField]::Box([IntPtr]$sumGrid)
    $rowX = [int]$sumBox.L + 120
    $rowY = [int]$sumBox.T + $Row9Offset
    Log-Step "Opening previous-tests report at $rowX,$rowY"
    Mark-OwnInput 2000
    [NoaMouse]::DoubleClick($rowX, $rowY)
    $params = Wait-Inner $proc $ParamsWord "" 12
    if (-not $params) { throw "The previous-tests parameter window did not open" }
    Log-Step "Parameters '$($params.Title)'"
    [void][NoaWin32]::ActivateMdi($params.Handle)
    Pump 300

    $dw = [IntPtr]::Zero
    foreach ($k in @([BkField]::Kids($params.Handle))) {
        try { if (-not [BkField]::Vis($k)) { continue } } catch { continue }
        if ([BkField]::Cls($k) -eq "pbdw" -and [BkField]::Id([IntPtr]$k) -eq 1006) { $dw = [IntPtr]$k }
    }
    if ($dw -eq [IntPtr]::Zero) { throw "Parameter datawindow 1006 was not found" }
    $dwBox = [BkField]::Box($dw)
    $dwW = $dwBox.R - $dwBox.L
    $dwH = $dwBox.B - $dwBox.T
    Log-Step "Parameter grid $($dwBox.L),$($dwBox.T) ${dwW}x${dwH}"
    if ($dwW -lt 260 -or $dwW -gt 420 -or $dwH -lt 110 -or $dwH -gt 210) {
        throw "Parameter grid size ${dwW}x${dwH} does not match the measured form"
    }
    $effRadioDx = $RadioDx; $effRadioDy = $RadioDy
    $effFromDx = $FromDx;   $effFromDy = $FromDy
    $effToDx = $ToDx;       $effToDy = $ToDy
    if ($dwW -lt 330 -or $dwW -gt 355 -or $dwH -lt 142 -or $dwH -gt 158) {
        $sx = $dwW / 342.0
        $sy = $dwH / 150.0
        $effRadioDx = [int][math]::Round($RadioDx * $sx)
        $effRadioDy = [int][math]::Round($RadioDy * $sy)
        $effFromDx  = [int][math]::Round($FromDx * $sx)
        $effFromDy  = [int][math]::Round($FromDy * $sy)
        $effToDx    = [int][math]::Round($ToDx * $sx)
        $effToDy    = [int][math]::Round($ToDy * $sy)
        Log-Step "Scaled parameter clicks for ${dwW}x${dwH}: radio=($effRadioDx,$effRadioDy) from=($effFromDx,$effFromDy) to=($effToDx,$effToDy)"
    }

    Mark-OwnInput 1500
    [NoaListClick]::ClickScreen($dw, ([int]$dwBox.L + $effRadioDx), ([int]$dwBox.T + $effRadioDy))
    Pump 800
    Mark-OwnInput 2000
    [NoaListClick]::ClickScreen($dw, ([int]$dwBox.L + $effFromDx), ([int]$dwBox.T + $effFromDy))
    Pump 350
    Send $From.Digits 900
    Pump 400
    Mark-OwnInput 2000
    [NoaListClick]::ClickScreen($dw, ([int]$dwBox.L + $effToDx), ([int]$dwBox.T + $effToDy))
    Pump 350
    Send $To.Digits 900
    Pump 500
    Log-Step "Typed $($From.Digits) .. $($To.Digits)"

    $show = [IntPtr]::Zero
    foreach ($k in @([BkField]::Kids($params.Handle))) {
        try { if (-not [BkField]::Vis($k)) { continue } } catch { continue }
        if ([BkField]::Cls($k) -eq "Button" -and [BkField]::Id([IntPtr]$k) -eq 1005) { $show = [IntPtr]$k }
    }
    if ($show -eq [IntPtr]::Zero) { throw "Show button 1005 was not found" }
    [void][BkBtn]::Click($show)
    Log-Step "Show clicked"
    $result = Wait-Inner $proc $PreviousWord $ParamsWord $WaitReportSeconds
    if (-not $result) { throw "The previous-tests report did not open" }
    Log-Step "Report '$($result.Title)'"

    $knownBooks = Get-ExcelNameMap

    [void][NoaWin32]::ActivateMdi($result.Handle)
    [void][NoaWin32]::FocusLargestGrid($result.Handle)
    Pump 300
    if (-not (Dismiss-NoaPrompts $proc)) { throw "A NOA dialog blocked the export" }
    Log-Step "Sending Ctrl+E"
    Ctrl-Phys-Key 0x45
    $selector = $null
    for ($i = 1; $i -le 8 -and -not $selector; $i++) {
        Pump 400
        $fg = [NOACore]::GetForegroundWindow()
        $title = ""
        try { $title = [string](Get-NoaTitle $fg) } catch {}
        if ($title -like "*$HebExport*") { $selector = $fg }
    }
    if (-not $selector) { throw "Export selector did not open" }
    if (-not (Confirm-ExportSelector $selector)) { throw "Export selector was not confirmed" }

    $excel = $null
    $endExcel = (Get-Date).AddSeconds($WaitExcelSeconds)
    while ((Get-Date) -lt $endExcel -and -not $wb) {
        Pump 800
        foreach ($item in @(Get-LiveExcelBooks)) {
            if ($knownBooks.ContainsKey($item.Name)) { continue }
            if ($item.A1 -like "*$TitleNeedle*") {
                $wb = $item.Book
                $excel = $item.App
                break
            }
        }
        if (-not $wb) {
            try {
                $rotExcel = [Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
                foreach ($b in @($rotExcel.Workbooks)) {
                    if ($knownBooks.ContainsKey($b.Name)) { continue }
                    $a1 = ""
                    try { $a1 = [string]$b.Worksheets.Item(1).Cells.Item(1, 1).Text } catch {}
                    if ($a1 -like "*$TitleNeedle*") { $wb = $b; $excel = $rotExcel; break }
                }
            } catch {}
        }
    }
    if (-not $wb) { throw "The previous-tests workbook did not open" }
    $sheet = $wb.Worksheets.Item(1)
    $prevSig = ""
    $stable = 0
    $rows = 0
    $cols = 0
    $endSheet = (Get-Date).AddSeconds($WaitSheetSeconds)
    $poll = 0
    while ((Get-Date) -lt $endSheet) {
        $poll++
        Pump 1000
        try {
            $rows = [int]$sheet.UsedRange.Rows.Count
            $cols = [int]$sheet.UsedRange.Columns.Count
        } catch {}
        $sig = "${rows}x${cols}"
        $transfer = Test-NoaTransferOpen $proc
        if ($poll % 5 -eq 1 -or -not $transfer) { Log-Step "Sheet poll $poll $sig transfer=$transfer" }
        if ($rows -ge 4 -and $sig -eq $prevSig -and -not $transfer) {
            $stable++
            if ($stable -ge 3) { break }
        } else {
            $stable = 0
        }
        $prevSig = $sig
    }
    if ($stable -lt 3) { throw "Workbook did not stay stable for 3 polls ($prevSig)" }
    if ($cols -lt 17) { throw "Workbook has $cols columns, expected at least 17" }

    $a1 = [string]$sheet.Cells.Item(1, 1).Text
    $h2 = [string]$sheet.Cells.Item(3, 2).Text
    $h14 = [string]$sheet.Cells.Item(3, 14).Text
    $h15 = [string]$sheet.Cells.Item(3, 15).Text
    $h17 = [string]$sheet.Cells.Item(3, 17).Text
    Log-Step "A1=$a1 rows=$rows h2=$h2 h14=$h14 h15=$h15 h17=$h17"
    if ($a1 -notlike "*$TitleNeedle*") { throw "A1 is not the previous-tests report" }
    if ($h2 -ne $HeadDate -or $h14 -ne $HeadFat -or $h15 -ne $HeadProtein -or $h17 -ne $HeadScc) {
        throw "Header row does not match the measured milk-test columns"
    }

    $rawDates = $sheet.Range($sheet.Cells.Item(4, 2), $sheet.Cells.Item($rows, 2)).Value2
    $seen = New-Object System.Collections.Generic.List[datetime]
    $bad = 0
    $values = @()
    if ($rawDates -is [System.Array]) {
        $n = $rawDates.GetLength(0)
        for ($i = 1; $i -le $n; $i++) { $values += $rawDates.GetValue($i, 1) }
    } else {
        $values += $rawDates
    }
    foreach ($v in $values) {
        $d = Convert-ExcelDate $v
        if ($d) { [void]$seen.Add($d) }
    }
    if ($seen.Count -lt 1) { throw "No test dates were found in column 2" }
    $minD = ($seen | Measure-Object -Minimum).Minimum
    $maxD = ($seen | Measure-Object -Maximum).Maximum
    $distinct = @($seen | Select-Object -Unique).Count
    Log-Step "Dates $distinct from $($minD.ToString('yyyy-MM-dd')) to $($maxD.ToString('yyyy-MM-dd')) rows=$($seen.Count)"
    $lo = $From.Date.AddDays(-1)
    $hi = $To.Date.AddDays(1)
    foreach ($d in $seen) {
        if ($d -lt $lo -or $d -gt $hi) { $bad++ }
    }
    if ($bad -gt 0) {
        throw "Excel contains $bad rows outside $($From.Date.ToString('yyyy-MM-dd'))..$($To.Date.ToString('yyyy-MM-dd')) (saw $($minD.ToString('yyyy-MM-dd'))..$($maxD.ToString('yyyy-MM-dd')))"
    }

    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $target = Join-Path $ExportDir "${Prefix}_$($From.Digits)_$($To.Digits)_$stamp.xlsx"
    $excel.DisplayAlerts = $false
    $wb.SaveAs($target, 51)
    $bytes = (Get-Item -LiteralPath $target).Length
    Log-Step "SUCCESS Saved $target ($bytes bytes, $rows rows, $distinct test dates)"
    $wb.Saved = $true
    $wb.Close($false)
    $wb = $null
    try {
        if ([int]$excel.Workbooks.Count -eq 0) { $excel.Quit() }
    } catch {}
    Close-EveryInnerWindow $proc
    $ExitCode = 0
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    if ($wb) {
        try { $wb.Saved = $true; $wb.Close($false) } catch {}
    }
    try { if ($proc) { Close-EveryInnerWindow $proc } } catch {}
    $ExitCode = 1
} finally {
    if ($BannerForm) {
        try { $BannerForm.Close(); $BannerForm.Dispose() } catch {}
    }
}
exit $ExitCode
