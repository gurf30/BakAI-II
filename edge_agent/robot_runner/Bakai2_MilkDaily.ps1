param(
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [string]$FromDate = "",
    [string]$ToDate = "",
    [int]$WaitReportSeconds = 90,
    [int]$WaitExcelSeconds = 150,
    [int]$WaitSheetSeconds = 1200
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

function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }

$ReportName = U @(0x05D7,0x05DC,0x05D1,0x0020,0x05D9,0x05D5,0x05DE,0x05D9,0x0020,0x05DC,0x05E4,0x05E8,0x05D4)
$TitleNeedle = U @(0x05D7,0x05DC,0x05D1,0x0020,0x05D9,0x05D5,0x05DE,0x05D9)
$GroupWord = U @(0x05D1,0x05E7,0x05D1,0x05D5,0x05E6,0x05D4)
$MenuReports = [string][char]0x05D6
$MenuReportsList = [string][char]0x05E8
$Prefix = "noa_milkdaily"

$FromDigits = if ($FromDate) { Format-NoaDateDdMmYy $FromDate } else { (Get-Date).AddMonths(-3).ToString('ddMMyy') }
$ToDigits = if ($ToDate) { Format-NoaDateDdMmYy $ToDate } else { (Get-Date).AddDays(-1).ToString('ddMMyy') }

if (-not ('NoaMouse' -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class NoaMouse {
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
    public static void DoubleClick(int x, int y) {
        SetCursorPos(x, y);
        System.Threading.Thread.Sleep(60);
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(60);
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    }
}
"@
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
        if (c == ' ') {
            a[0].u.ki.wVk = 0x20;
            a[0].u.ki.dwFlags = up ? 0x0002u : 0u;
        } else {
            a[0].u.ki.wScan = (ushort)c;
            a[0].u.ki.dwFlags = up ? 0x0006u : 0x0004u;
        }
        SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
    }
    public static void Type(string text, int delayMs) {
        foreach (char c in text) {
            Key(c, false);
            Key(c, true);
            System.Threading.Thread.Sleep(delayMs);
        }
    }
}
"@
}

function Close-EveryInnerWindow($NoaProc) {
    for ($r = 1; $r -le 6; $r++) {
        [void](Dismiss-NoaPrompts $NoaProc)
        $inners = @()
        if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) { $inners = @(Get-NoaInnerList $NoaProc) }
        if ($inners.Count -eq 0) { break }
        Log-Step "Closing inner window (remaining=$($inners.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 800
    }
}

function Get-InnerTitles($NoaProc) {
    $out = @()
    foreach ($h in @(Get-NoaInnerList $NoaProc)) {
        $t = ""
        try { $t = [string](Get-NoaTitle $h) } catch {}
        $out += [pscustomobject]@{ Handle = $h; Title = $t }
    }
    return $out
}

function Open-ReportsList($NoaProc) {
    for ($t = 1; $t -le 3; $t++) {
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
        Send '{ESC}' 250
        Log-Step "Opening the reports list (menu Alt+Zayin, Resh) attempt $t"
        Send-AltMenu $MenuReports $MenuReportsList 1200
        for ($w = 1; $w -le 8; $w++) {
            Pump 500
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
        $cls = [BkField]::Cls($h)
        if ($cls -notmatch '^(Edit|PBEDIT)$') { continue }
        $w = [BkField]::W($h); $hh = [BkField]::H($h)
        Log-Step "Reports list edit: class=$cls id=$([BkField]::Id($h)) size=${w}x${hh}"
        if ($w -ge 60 -and $hh -le 40) { $best = $h }
    }
    return $best
}

function Send-GridDblClick([IntPtr]$Hwnd, [int]$OffsetY = 30) {
    $rect = New-Object NoaWin32+RECT
    if (-not [NoaWin32]::GetWindowRect($Hwnd, [ref]$rect)) { throw "GetWindowRect failed for grid $Hwnd" }
    $x = [int](($rect.Left + $rect.Right) / 2)
    $y = [int]($rect.Top + $OffsetY)
    Log-Step "Physical double-click on grid ($($rect.Left),$($rect.Top)-$($rect.Right),$($rect.Bottom)) at ($x,$y)"
    Mark-OwnInput 2500
    [NoaMouse]::DoubleClick($x, $y)
    try { $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position } catch {}
}

function Set-DateRange($Dlg) {
    $fields = @(Get-NoaDateFields $Dlg)
    foreach ($f in $fields) { Log-Step "Date field id=$($f.Id) class=$($f.Class) rect=$($f.Rect) holds '$($f.Digits)'" }
    if ($fields.Count -lt 1) { throw "No date field was found in the report parameter window" }
    $start = @($fields | Where-Object { $_.Id -eq 17 } | Select-Object -First 1)
    if ($start.Count -eq 0) { $start = @($fields | Sort-Object Id | Select-Object -First 1) }
    $startBox = [IntPtr]$start[0].Handle
    [void][NOACore]::FocusIt($startBox)
    Pump 400
    Send $FromDigits 1200
    $capStart = Read-NoaDateBox $Dlg $startBox 'start'
    Log-Step "Typed start $FromDigits into box id=$($capStart.Id); it holds '$($capStart.Digits)'"
    $endBox = [IntPtr]::Zero
    $adv = Read-NoaFocusedDigits $Dlg
    if ($adv.IsEdit -and $adv.Handle -ne $startBox) {
        $endBox = $adv.Handle
        Log-Step "Caret auto-advanced to box id=$($adv.Id)"
    } else {
        Send '{TAB}' 700
        $adv2 = Read-NoaFocusedDigits $Dlg
        if ($adv2.IsEdit -and $adv2.Handle -ne $startBox) {
            $endBox = $adv2.Handle
            Log-Step "TAB reached box id=$($adv2.Id)"
        }
    }
    Send $ToDigits 1200
    if ($endBox -eq [IntPtr]::Zero) { $endBox = Get-NoaOtherDateBox $Dlg $startBox }
    $pair = Capture-NoaDatePair $Dlg $startBox $endBox $capStart.Digits
    if (-not (Assert-NoaDateRoles $pair $FromDigits $ToDigits 'W257')) { throw "The date range was not accepted by the parameter window" }
    $observed = if ($pair.Start.Length -eq 12) { @($pair.Start) } else { @(@($pair.Start, $pair.End) | Where-Object { $_ }) }
    if (-not (Assert-NoaDateRange $Dlg $FromDigits $ToDigits 'W257' -Observed $observed)) { throw "The date range readback failed" }
    Log-Step "Date range confirmed $FromDigits-$ToDigits"
}

function Wait-MilkReportWindow($NoaProc, [IntPtr]$Dlg) {
    $end = (Get-Date).AddSeconds($WaitReportSeconds)
    $lastLog = Get-Date
    while ((Get-Date) -lt $end) {
        Pump 1000
        $items = @(Get-InnerTitles $NoaProc)
        foreach ($d in @(Get-NoaDialogs $NoaProc)) {
            $dt = ""
            try { $dt = [string](Get-NoaTitle $d) } catch {}
            if ($dt -like "*GBL*") { throw "NOA rejected the report parameters ($dt)" }
        }
        foreach ($it in $items) {
            if ([IntPtr]$it.Handle -eq $Dlg) { continue }
            if ($it.Title -like "*$TitleNeedle*" -and $it.Title -notlike "*$GroupWord*") { return $it }
        }
        if (((Get-Date) - $lastLog).TotalSeconds -ge 10) {
            Log-Step ("Waiting for the report window; inner titles: " + (($items | ForEach-Object { $_.Title }) -join ' | '))
            $lastLog = Get-Date
        }
    }
    throw "The daily-milk report window did not open within $WaitReportSeconds s"
}

function Invoke-ReportExport($NoaProc, [IntPtr]$ChildHwnd) {
    if (-not (Dismiss-NoaPrompts $NoaProc)) { throw "A NOA dialog is still open, export was not started" }
    [void][NoaWin32]::ActivateMdi($ChildHwnd)
    Pump 300
    $grid = [NoaWin32]::FocusLargestGrid($ChildHwnd)
    Log-Step "Report grid handle=$grid"
    Pump 250
    Log-Step "Sending Ctrl+E"
    Ctrl-Phys-Key 0x45
    $selector = $null
    for ($i = 1; $i -le 8 -and -not $selector; $i++) {
        Pump 500
        $fg = [NOACore]::GetForegroundWindow()
        $title = ""
        try { $title = [string](Get-NoaTitle $fg) } catch {}
        if ($title -like "*$HebExport*") { $selector = $fg }
    }
    if (-not $selector) {
        Log-Step "Export selector not open. Trying Hebrew menu Alt+Kaf, Tsadi"
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
        Send-AltMenu ([string][char]0x05E7) ([string][char]0x05E6) 900
        for ($i = 1; $i -le 6 -and -not $selector; $i++) {
            Pump 500
            $fg = [NOACore]::GetForegroundWindow()
            $title = ""
            try { $title = [string](Get-NoaTitle $fg) } catch {}
            if ($title -like "*$HebExport*") { $selector = $fg }
        }
    }
    if (-not $selector) { throw "Export selector did not open" }
    if (-not (Confirm-ExportSelector $selector)) { throw "Export selector buttons were not clicked" }
}

function Test-NoaTransferOpen($NoaProc) {
    foreach ($d in @(Get-NoaDialogs $NoaProc)) {
        $dt = ""
        try { $dt = [string](Get-NoaTitle $d) } catch {}
        if ([string]::IsNullOrWhiteSpace($dt) -and [BkBtn]::Find($d, 1000) -ne [IntPtr]::Zero) { return $true }
    }
    return $false
}

function Wait-SheetStable($Book, $NoaProc) {
    $sheet = $Book.Worksheets.Item(1)
    $prevSig = ""
    $stable = 0
    $end = (Get-Date).AddSeconds($WaitSheetSeconds)
    $i = 0
    while ((Get-Date) -lt $end) {
        $i++
        $rows = 0; $cols = 0
        try {
            $rows = [int]$sheet.UsedRange.Rows.Count
            $cols = [int]$sheet.UsedRange.Columns.Count
        } catch {}
        $sig = "${rows}x${cols}"
        $transfer = Test-NoaTransferOpen $NoaProc
        if ($i % 15 -eq 1 -or -not $transfer) { Log-Step "Sheet poll ${i}: $sig transfer=$transfer" }
        if ($rows -ge 2 -and $sig -eq $prevSig -and -not $transfer) {
            $stable++
            if ($stable -ge 2) { return $sig }
        } else {
            $stable = 0
        }
        $prevSig = $sig
        Pump 1000
    }
    throw "The workbook did not stabilize within $WaitSheetSeconds s ($prevSig)"
}

$ExitCode = 1
try {
    if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
        . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    }
    $BannerForm = Start-Banner
    Log-Step "Bakai2_MilkDaily W257 range $FromDigits-$ToDigits - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject "NOA MilkDaily ($FromDigits-$ToDigits)" -WaitSeconds 10 -ApproveGraceSeconds 2)) {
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

    $listWin = Open-ReportsList $proc
    Log-Step "Reports list window=$listWin"
    [void][NoaWin32]::ActivateMdi([IntPtr]$listWin)
    Pump 600

    $filter = Find-FilterBox ([IntPtr]$listWin)
    if ($filter -eq [IntPtr]::Zero) { throw "The reports list filter box was not found" }
    if ([string][NOACore]::Text($filter)) {
        [void][NOACore]::SetText($filter, '')
        Pump 300
    }
    [void][NOACore]::FocusIt($filter)
    Pump 300
    Mark-OwnInput (1500 + 150 * $ReportName.Length)
    [NoaUniType]::Type($ReportName, 120)
    Pump 1500
    Log-Step "Filter box holds '$([NOACore]::Text($filter))'"

    $listGrid = [NoaWin32]::FocusLargestGrid([IntPtr]$listWin)
    if (-not $listGrid -or [IntPtr]$listGrid -eq [IntPtr]::Zero) { throw "The reports list grid was not found" }
    $before = @(Get-NoaInnerList $proc)
    Send-GridDblClick ([IntPtr]$listGrid) 30

    $dlg = [IntPtr]::Zero
    for ($w = 1; $w -le 15 -and $dlg -eq [IntPtr]::Zero; $w++) {
        Pump 1000
        foreach ($it in @(Get-InnerTitles $proc)) {
            if ([IntPtr]$it.Handle -ne [IntPtr]$listWin -and ($before -notcontains $it.Handle)) { $dlg = [IntPtr]$it.Handle }
        }
    }
    if ($dlg -eq [IntPtr]::Zero) { throw "The report parameter window did not open after the double-click" }
    $dlgTitle = [string](Get-NoaTitle $dlg)
    Log-Step "Parameter window: '$dlgTitle'"
    if ($dlgTitle -like "*$GroupWord*") { throw "The group variant (W264) opened instead of W257" }
    [void][NoaWin32]::ActivateMdi($dlg)
    Pump 600

    Set-DateRange $dlg
    Send '{TAB}' 900
    Send '{ENTER}' 1200
    Log-Step "Show sent (TAB + ENTER)"

    $report = Wait-MilkReportWindow $proc $dlg
    Log-Step "Report window confirmed: '$($report.Title)'"

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $knownBooks = Get-ExcelNameMap
    $script:ExportTitleNeedle = ""
    $script:ExportFilePrefix = $Prefix
    Invoke-ReportExport $proc ([IntPtr]$report.Handle)

    $found = $null
    for ($i = 1; $i -le $WaitExcelSeconds -and -not $found; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
    }
    if (-not $found) { throw "A new Excel workbook did not open" }
    Log-Step "New workbook $($found.Name) A1=$($found.A1)"
    $excel = $found.App
    $wb = $found.Book
    if (([string]$found.A1) -notlike "*$TitleNeedle*" -or ([string]$found.A1) -like "*$GroupWord*") {
        try { $wb.Saved = $true; $wb.Close($false) } catch {}
        foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
            if ($existingExcelPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
        }
        throw "Wrong report in Excel: A1='$($found.A1)' - nothing was saved"
    }

    $sig = Wait-SheetStable $wb $proc
    $sheet = $wb.Worksheets.Item(1)
    for ($r = 1; $r -le 6; $r++) {
        $cells = @()
        for ($c = 1; $c -le 8; $c++) { $cells += [string]$sheet.Cells.Item($r, $c).Text }
        Log-Step ("Row ${r}: " + ($cells -join ' | '))
    }
    $target = Join-Path $ExportDir "${Prefix}_${FromDigits}_${ToDigits}_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel.DisplayAlerts = $false
    $wb.SaveAs($target, 51)
    Log-Step "SUCCESS: Saved $target ($((Get-Item $target).Length) bytes, $sig)"

    $wb.Saved = $true
    $wb.Close($false)
    $remaining = 0
    try { $remaining = [int]$excel.Workbooks.Count } catch { $remaining = -1 }
    if ($remaining -eq 0) { $excel.Quit() }
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    Pump 600
    foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
        if ($existingExcelPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
    }
    Close-EveryInnerWindow $proc
    Log-Step "DONE: MilkDaily"
    $ExitCode = 0
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    if ($null -ne $existingExcelPids) {
        try { if ($wb) { $wb.Saved = $true; $wb.Close($false) } } catch {}
        foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
            if ($existingExcelPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
        }
    }
    try { if ($proc) { Close-EveryInnerWindow $proc } } catch {}
    $ExitCode = 1
} finally {
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
    try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode
