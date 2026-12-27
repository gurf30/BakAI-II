param(
    [string]$Table = "",
    [int]$CommandId = 0,
    [string]$SystemTable = "",
    [string]$Prefix = "",
    [switch]$All,
    [string]$CatalogPath = "",
    [string]$ExportDir = "",
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$RobotDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RobotDir "Bakai2_Paths.ps1")
$ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
. (Join-Path $RobotDir "Bakai2_HerdData.ps1") -AsLibrary -ExportDir $ExportDir -ConfigPath $ConfigPath

if ([string]::IsNullOrWhiteSpace($CatalogPath)) {
    $CatalogPath = Join-Path $RobotDir "noa_tables_catalog.json"
}

function Get-CatalogEntries {
    if (-not (Test-Path -LiteralPath $CatalogPath)) {
        throw "Catalog file not found: $CatalogPath"
    }
    $raw = Get-Content -LiteralPath $CatalogPath -Raw -Encoding UTF8 | ConvertFrom-Json
    return @($raw)
}

function Resolve-Targets {
    if ($SystemTable) {
        $p = if ($Prefix) { $Prefix } else { "noa_sys_table" }
        return @([pscustomobject]@{ name = $p; prefix = $p; command_id = 10186; system_table = $SystemTable })
    }
    if ($CommandId -gt 0) {
        $p = if ($Prefix) { $Prefix } else { "noa_cmd_$CommandId" }
        return @([pscustomobject]@{ name = $p; prefix = $p; command_id = $CommandId; system_table = "" })
    }
    $entries = Get-CatalogEntries
    if ($All) { return $entries }
    if ($Table) {
        $hit = @($entries | Where-Object { $_.name -ieq $Table -or $_.prefix -ieq $Table })
        if ($hit.Count -eq 0) { throw "Table '$Table' was not found in $CatalogPath" }
        return $hit
    }
    throw "Specify -Table <name>, -All, -SystemTable <name>, or -CommandId <id> [-Prefix <name>]"
}

function Close-AllInnerWindows($NoaProc) {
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

function Focus-NewestChild($NoaProc) {
    $newest = $null
    if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) {
        foreach ($h in @(Get-NoaInnerList $NoaProc)) { $newest = $h }
    }
    if ($newest) {
        [NoaWin32]::ActivateMdi([IntPtr]$newest)
        Pump 500
    }
    return $newest
}

function Wait-GenericSheetReady($Book) {
    $sheet = $Book.Worksheets.Item(1)
    $prevSig = ""
    $stable = 0
    for ($i = 1; $i -le 120; $i++) {
        $rows = 0
        $cols = 0
        try {
            $rows = [int]$sheet.UsedRange.Rows.Count
            $cols = [int]$sheet.UsedRange.Columns.Count
        } catch {}
        $sig = "${rows}x${cols}"
        Log-Step "Generic sheet poll ${i}: $sig"
        if ($rows -ge 2 -and $cols -ge 1 -and $sig -eq $prevSig) {
            $stable++
            if ($stable -ge 2) { return $sig }
        } else {
            $stable = 0
        }
        $prevSig = $sig
        Pump 1000
    }
    throw "Generic workbook did not stabilize with data ($prevSig)"
}

function Invoke-GenericExport($NoaProc, $ChildHwnd) {
    foreach ($h in @(Get-NoaDialogs $NoaProc)) {
        $title = ""
        try { $title = [string](Get-NoaTitle $h) } catch {}
        if ($title -like "*$HebExport*") {
            if (Confirm-ExportSelector $h) { return }
        }
    }
    if (-not (Dismiss-NoaPrompts $NoaProc)) { throw "A NOA dialog is still open, export was not started" }
    if ($ChildHwnd) {
        [void][NoaWin32]::ActivateMdi([IntPtr]$ChildHwnd)
        Pump 300
        $grid = [NoaWin32]::FocusLargestGrid([IntPtr]$ChildHwnd)
        Log-Step "Generic FocusLargestGrid handle=$grid"
    }
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Pump 250
    Log-Step "Sending Ctrl+E for generic table"
    Ctrl-Phys-Key 0x45
    $selector = $null
    for ($i = 1; $i -le 8; $i++) {
        Pump 500
        $fg = [NOACore]::GetForegroundWindow()
        $title = ""
        $cls = ""
        try { $title = [string](Get-NoaTitle $fg) } catch {}
        try { $cls = [BkNoaWin]::Cls($fg) } catch {}
        Log-Step "Foreground after Ctrl+E cls=$cls title='$title'"
        if ($title -like "*$HebExport*") { $selector = $fg; break }
    }
    if (-not $selector) {
        Log-Step "Export selector not open. Trying Hebrew menu Alt+Kaf, Tsadi"
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
        Send-AltMenu ([string][char]0x05E7) ([string][char]0x05E6) 900
        for ($i = 1; $i -le 6; $i++) {
            Pump 500
            $fg = [NOACore]::GetForegroundWindow()
            $title = ""
            try { $title = [string](Get-NoaTitle $fg) } catch {}
            Log-Step "Foreground after Hebrew menu title='$title'"
            if ($title -like "*$HebExport*") { $selector = $fg; break }
        }
    }
    if (-not $selector) { throw "Export selector did not open" }
    if (-not (Confirm-ExportSelector $selector)) { throw "Export selector buttons were not clicked" }
}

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

function Close-NewExcel($Found, $ExistingPids) {
    try { $Found.Book.Saved = $true; $Found.Book.Close($false) } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($Found.Book) } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($Found.App) } catch {}
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    Pump 600
    foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
        if ($ExistingPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
    }
}

function Send-GridDblClick([IntPtr]$Hwnd, [int]$OffsetY = 36) {
    $rect = New-Object NoaWin32+RECT
    if (-not [NoaWin32]::GetWindowRect($Hwnd, [ref]$rect)) {
        throw "GetWindowRect failed for grid $Hwnd"
    }
    $x = [int](($rect.Left + $rect.Right) / 2)
    $y = [int]($rect.Top + $OffsetY)
    Log-Step "Physical double-click on grid ($($rect.Left),$($rect.Top)-$($rect.Right),$($rect.Bottom)) at ($x,$y)"
    if (Get-Command Mark-OwnInput -ErrorAction SilentlyContinue) { Mark-OwnInput 2500 }
    [NoaMouse]::DoubleClick($x, $y)
    try { $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position } catch {}
}

function Export-SingleTarget($NoaProc, $Target) {
    Close-AllInnerWindows $NoaProc
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Send '{ESC}' 200

    Log-Step "Opening $($Target.name) via WM_COMMAND $($Target.command_id)"
    [void][NoaWin32]::PostMessage($script:NoaHwnd, 0x0111, [IntPtr][int]$Target.command_id, [IntPtr]::Zero)
    Pump 2500
    $child = Focus-NewestChild $NoaProc
    Pump 800

    $name = ""
    if ($Target.system_table) {
        $name = ([string]$Target.system_table).Trim()
        $selectorHwnd = $child
        Log-Step "Filtering system table list for '$name'"
        $field = [NOACore]::FocusedHandle()
        if ($field -eq [IntPtr]::Zero) { throw "The table-name field is not focused in the system table list" }
        if ([string][NOACore]::Text($field)) {
            [void][NOACore]::SetText($field, '')
            Pump 300
            [void][NOACore]::FocusIt($field)
        }
        Mark-OwnInput (1500 + 150 * $name.Length)
        [NoaUniType]::Type($name, 120)
        Pump 1200
        Log-Step "Table-name field holds '$([NOACore]::Text($field))'"
        $listGrid = [NoaWin32]::FocusLargestGrid([IntPtr]$selectorHwnd)
        Log-Step "System table list grid handle=$listGrid"
        Send-GridDblClick ([IntPtr]$listGrid) 36
        $opened = $null
        for ($w = 1; $w -le 30 -and -not $opened; $w++) {
            Pump 1000
            foreach ($h in @(Get-NoaInnerList $NoaProc)) {
                if ([IntPtr]$h -ne [IntPtr]$selectorHwnd) { $opened = $h }
            }
        }
        Pump 1500
        if (-not $opened) { throw "System table '$name' did not open after double-click" }
        $child = $opened
        [void][NoaWin32]::ActivateMdi([IntPtr]$child)
        Pump 800
    }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $knownBooks = Get-ExcelNameMap
    $script:ExportTitleNeedle = ""
    $script:ExportFilePrefix = [string]$Target.prefix

    Invoke-GenericExport $NoaProc $child

    $found = $null
    for ($i = 1; $i -le 150; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
        if ($found) { break }
    }
    if (-not $found) { throw "A new Excel workbook did not open for $($Target.name)" }
    Log-Step "New workbook $($found.Name) A1=$($found.A1)"
    if ($name -and ([string]$found.A1) -notlike "*$name*") {
        Close-NewExcel $found $existingExcelPids
        throw "Wrong table opened: A1='$($found.A1)' does not contain '$name' - nothing was saved"
    }

    $sig = Wait-GenericSheetReady $found.Book
    $outFile = Join-Path $ExportDir "$($Target.prefix)_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel = $found.App
    $wb = $found.Book
    $excel.DisplayAlerts = $false
    $wb.SaveAs($outFile, 51)
    Log-Step "SUCCESS: Saved $outFile ($((Get-Item $outFile).Length) bytes, $sig)"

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
        if ($existingExcelPids -notcontains $ex.Id) {
            Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue
        }
    }
    Close-AllInnerWindows $NoaProc
    Log-Step "DONE: $($Target.name)"
}

$ExitCode = 1
try {
    $targets = @(Resolve-Targets)
    if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
        . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    }
    $BannerForm = Start-Banner
    Log-Step "Bakai2_GenericExport targets=$($targets.Count) - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject "NOA GenericExport ($($targets.Count))" -WaitSeconds 10 -ApproveGraceSeconds 2)) {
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

    $failed = New-Object System.Collections.Generic.List[string]
    foreach ($t in $targets) {
        try {
            Export-SingleTarget $proc $t
        } catch {
            Log-Step "ERROR [$($t.name)]: $($_.Exception.Message)"
            $failed.Add($t.name)
            try { Close-AllInnerWindows $proc } catch {}
        }
    }
    if ($failed.Count -gt 0) {
        Log-Step ("FAILED targets: " + ($failed -join ", "))
        $ExitCode = 1
    } else {
        $ExitCode = 0
    }
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    $ExitCode = 1
} finally {
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
    try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode
