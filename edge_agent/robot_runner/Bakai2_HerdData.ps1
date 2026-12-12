param(
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [switch]$AsLibrary
)

if (-not (Get-Command Resolve-BakaiPaths -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot "Bakai2_Paths.ps1")
}
if (-not $script:BakaiNoaExe) {
    $ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes

Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;

public class NoaWin32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr hwndParent, EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Auto)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern IntPtr GetKeyboardLayout(uint idThread);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowEx(IntPtr parent, IntPtr child, string cls, string window);
    [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwObjectID, ref Guid riid, ref IntPtr ppvObject);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    public static int LayoutLang(IntPtr hwnd) {
        uint pid;
        uint tid = GetWindowThreadProcessId(hwnd, out pid);
        long hkl = GetKeyboardLayout(tid).ToInt64();
        return (int)(hkl & 0xFFFF);
    }

    [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern IntPtr GetParent(IntPtr hWnd);

    public static void ActivateMdi(IntPtr child) {
        IntPtr parent = GetParent(child);
        if (parent != IntPtr.Zero) SendMessage(parent, 0x0222, child, IntPtr.Zero);
        SetForegroundWindow(child);
    }

    public static object WorkbookFromHwnd(IntPtr mainHwnd) {
        IntPtr desk = FindWindowEx(mainHwnd, IntPtr.Zero, "XLDESK", null);
        IntPtr book = FindWindowEx(desk, IntPtr.Zero, "EXCEL7", null);
        if (book == IntPtr.Zero) return null;
        Guid iid = new Guid("00020400-0000-0000-C000-000000000046");
        IntPtr unk = IntPtr.Zero;
        int hr = AccessibleObjectFromWindow(book, 0xFFFFFFF0, ref iid, ref unk);
        if (hr != 0 || unk == IntPtr.Zero) return null;
        object obj = Marshal.GetObjectForIUnknown(unk);
        Marshal.Release(unk);
        return obj;
    }

    public static IntPtr FocusLargestGrid(IntPtr mainHwnd) {
        IntPtr bestHwnd = IntPtr.Zero;
        int maxArea = 0;
        EnumChildWindows(mainHwnd, (hWnd, lParam) => {
            if (!IsWindowVisible(hWnd)) return true;
            StringBuilder sb = new StringBuilder(256);
            GetClassName(hWnd, sb, 256);
            if (sb.ToString() == "pbdw") {
                RECT r;
                GetWindowRect(hWnd, out r);
                int area = (r.Right - r.Left) * (r.Bottom - r.Top);
                if (area > maxArea) { maxArea = area; bestHwnd = hWnd; }
            }
            return true;
        }, IntPtr.Zero);

        if (bestHwnd != IntPtr.Zero) {
            uint pid;
            uint targetThread = GetWindowThreadProcessId(bestHwnd, out pid);
            uint curThread = GetCurrentThreadId();
            AttachThreadInput(curThread, targetThread, true);
            SetForegroundWindow(mainHwnd);
            SetFocus(bestHwnd);
            AttachThreadInput(curThread, targetThread, false);
        }
        return bestHwnd;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    public static bool ClickButtonExact(IntPtr root, string exact) {
        bool done = false;
        EnumChildWindows(root, (hWnd, lParam) => {
            if (done || !IsWindowVisible(hWnd)) return true;
            StringBuilder cls = new StringBuilder(64);
            GetClassName(hWnd, cls, 64);
            if (cls.ToString().IndexOf("Button") < 0) return true;
            StringBuilder tx = new StringBuilder(240);
            GetWindowText(hWnd, tx, 240);
            if (tx.ToString().Replace("&", "") == exact) {
                SendMessage(hWnd, 0x00F5, IntPtr.Zero, IntPtr.Zero);
                done = true;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return done;
    }

    public static void SendCtrlE() {
        keybd_event(0x11, 0, 0, UIntPtr.Zero); keybd_event(0x45, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(80);
        keybd_event(0x45, 0, 2, UIntPtr.Zero); keybd_event(0x11, 0, 2, UIntPtr.Zero);
    }

    public static void SendKey(byte vk) {
        keybd_event(vk, 0, 0, UIntPtr.Zero); System.Threading.Thread.Sleep(80); keybd_event(vk, 0, 2, UIntPtr.Zero);
    }
}
"@

function Decode-HexStr([string]$hex) {
    $chars = for ($i = 0; $i -lt $hex.Length; $i += 4) { [char][Convert]::ToInt32($hex.Substring($i, 4), 16) }
    return -join $chars
}

$HebBanner = Decode-HexStr "05E805D505D105D505D8002000420061006B00410049002D00490049002005E405D505E205DC002005DB05E205EA0020002D002005E005D0002005DC05D0002005DC05D205E205EA002005D105DE05E705DC05D305EA002005D505D105E205DB05D105E80021"
$HebBackup = Decode-HexStr "05D405D005DD002005DC05D205D105D505EA"
$HebAutoBackup = Decode-HexStr "05D205D905D105D505D9002005D005D505D805D505DE05D805D9"
$HebSave   = Decode-HexStr "05D405D005DD002005DC05E905DE05D505E8"
$HebHerd   = Decode-HexStr "05D405E605D205EA002005E005EA05D505E005D905DD"
$HebNo     = Decode-HexStr "05DC05D0"
$HebOk     = Decode-HexStr "05D005D905E905D505E8"
$HebCancel = Decode-HexStr "05D105D905D805D505DC"
$HebExport = Decode-HexStr "05D905E605D505D0"
$HebToExcel = (Decode-HexStr "05D405E205D105E805EA002005D405E005EA05D505E005D905DD002005DC") + "-Excel"
$HebApprove = Decode-HexStr "05D005E905E8"

$ReportLines = New-Object System.Collections.Generic.List[string]
$ExitCode = 1
$BannerForm = $null

function Log-Step([string]$Msg) {
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Msg"
    $ReportLines.Add($line)
    Write-Host $line
}
function Start-Banner {
    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $f = New-Object System.Windows.Forms.Form
    $f.Text = "BakAI-II Robot"; $f.Size = New-Object System.Drawing.Size(980, 110)
    $f.StartPosition = "Manual"; $f.Location = New-Object System.Drawing.Point(([int](($screen.Width - 980) / 2)), 8)
    $f.FormBorderStyle = "FixedDialog"; $f.ControlBox = $false; $f.TopMost = $true; $f.BackColor = [System.Drawing.Color]::DarkRed
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $HebBanner; $l.ForeColor = [System.Drawing.Color]::White
    $l.Font = New-Object System.Drawing.Font("Arial", 14, [System.Drawing.FontStyle]::Bold)
    $l.TextAlign = "MiddleCenter"; $l.Dock = "Fill"; $l.RightToLeft = "Yes"
    $f.Controls.Add($l); $f.Show(); $f.Refresh(); [System.Windows.Forms.Application]::DoEvents()
    return $f
}

function Pump([int]$Ms = 300) {
    $end = (Get-Date).AddMilliseconds($Ms)
    while ((Get-Date) -lt $end) { if ($BannerForm) { [System.Windows.Forms.Application]::DoEvents() }; Start-Sleep -Milliseconds 50 }
}

function Send-Escape {
    if (Get-Command Phys-Key -ErrorAction SilentlyContinue) { Phys-Key 0x1B } else { [NoaWin32]::SendKey(0x1B) }
}

function Dismiss-NoaPrompts($NoaProc) {
    if (-not (Get-Command Get-NoaDialogs -ErrorAction SilentlyContinue)) { return $true }
    for ($pass = 1; $pass -le 4; $pass++) {
        $dialogs = @(Get-NoaDialogs $NoaProc)
        if ($dialogs.Count -eq 0) { return $true }
        foreach ($h in $dialogs) {
            $title = ""
            try { $title = [string](Get-NoaTitle $h) } catch {}
            $btns = ""
            try { $btns = [BkBtn]::Texts($h) } catch {}
            Log-Step "Dialog '$title' buttons=$btns"
            if ($title -like "*$HebExport*") { Log-Step "Leaving the export selector for the transfer button"; continue }
            if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $h }
            if ($title -like "*$HebAutoBackup*") {
                # Never send Enter here: it may trigger the "start backup" button. Cancel (1002), else Wait (1005).
                $pressed = $false
                foreach ($id in @(1002, 1005)) {
                    $b = [BkBtn]::Find($h, $id)
                    if ($b -ne [IntPtr]::Zero) {
                        Log-Step "Auto-backup prompt: pressing button id=$id"
                        [BkBtn]::Click($b)
                        $pressed = $true
                        break
                    }
                }
                if (-not $pressed) {
                    Log-Step "Auto-backup prompt: posting WM_COMMAND id=1002"
                    [void][NoaWin32]::PostMessage([IntPtr]$h, 0x0111, [IntPtr]1002, [IntPtr]::Zero)
                }
                Pump 900
                continue
            }
            $needles = @($HebOk)
            if ($title -like "*$HebBackup*" -or $title -like "*$HebSave*") { $needles = @($HebNo, $HebCancel) }
            $clicked = $false
            foreach ($needle in $needles) {
                $b = [BkBtn]::FindByText($h, $needle)
                if ($b -ne [IntPtr]::Zero) { [BkBtn]::Click($b); $clicked = $true; break }
            }
            if ($title -like "*$HebBackup*" -or $title -like "*$HebSave*") {
                if (-not $clicked) { Send-Escape }
            } else {
                try { [BkBtn]::PostEnter($h) } catch { Send-Escape }
            }
            Pump 600
        }
    }
    $left = @()
    foreach ($h in @(Get-NoaDialogs $NoaProc)) {
        $title = ""
        try { $title = [string](Get-NoaTitle $h) } catch {}
        if ($title -notlike "*$HebExport*") { $left += $h }
    }
    Log-Step "Dialogs still open=$($left.Count)"
    return ($left.Count -eq 0)
}

function Confirm-ExportSelector($hwnd) {
    $excel = [NoaWin32]::ClickButtonExact([IntPtr]$hwnd, $HebToExcel)
    Pump 400
    $approve = [NoaWin32]::ClickButtonExact([IntPtr]$hwnd, $HebApprove)
    Log-Step "Export selector excel=$excel approve=$approve"
    return ($excel -or $approve)
}

function Invoke-ProvenHerdExport($proc) {
    foreach ($h in @(Get-NoaDialogs $proc)) {
        $title = ""
        try { $title = [string](Get-NoaTitle $h) } catch {}
        if ($title -like "*$HebExport*") {
            if (Confirm-ExportSelector $h) { return }
        }
    }
    if (-not (Dismiss-NoaPrompts $proc)) { throw "A NOA dialog is still open, export was not started" }
    if (-not (Assert-NoaGridFocus $proc 8)) { throw "Herd grid focus was not confirmed" }
    Log-Step "Grid focus confirmed. Sending Ctrl+E"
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
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $proc.MainWindowHandle }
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

function Clear-NoaStartState($NoaProc) {
    for ($r = 1; $r -le 5; $r++) {
        [void](Dismiss-NoaPrompts $NoaProc)
        $extra = @()
        if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) {
            foreach ($h in @(Get-NoaInnerList $NoaProc)) {
                $title = ""
                try { $title = [string](Get-NoaTitle $h) } catch {}
                if ($title -notlike "*$HebHerd*") {
                    Log-Step "Extra inner window '$title'"
                    $extra += $h
                }
            }
        }
        if ($extra.Count -eq 0) { break }
        Log-Step "WM_CLOSE extra window (round $r of $($extra.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$extra[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 900
    }
    [void](Dismiss-NoaPrompts $NoaProc)
    $left = 0
    if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) { $left = @(Get-NoaInnerList $NoaProc).Count }
    Log-Step "Start-state clear finished. Inner windows left=$left"
}

function Get-LiveExcelBooks {
    $list = @()
    $seen = @{}
    $procs = @(Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })
    foreach ($p in $procs) {
        try {
            $window = [NoaWin32]::WorkbookFromHwnd($p.MainWindowHandle)
            if (-not $window) { continue }
            $app = $window.Application
            foreach ($wb in @($app.Workbooks)) {
                $name = [string]$wb.Name
                if (-not $name -or $seen.ContainsKey($name)) { continue }
                $seen[$name] = $true
                $a1 = ""
                try { $a1 = [string]$wb.Worksheets.Item(1).Cells.Item(1,1).Text } catch {}
                $list += [pscustomobject]@{ Name = $name; Pid = $p.Id; App = $app; Book = $wb; A1 = $a1 }
            }
        } catch {
            Log-Step "Excel window probe failed for PID=$($p.Id): $($_.Exception.Message)"
        }
    }
    try {
        $app = [Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
        foreach ($wb in @($app.Workbooks)) {
            $name = [string]$wb.Name
            if (-not $name -or $seen.ContainsKey($name)) { continue }
            $seen[$name] = $true
            $a1 = ""
            try { $a1 = [string]$wb.Worksheets.Item(1).Cells.Item(1,1).Text } catch {}
            $list += [pscustomobject]@{ Name = $name; Pid = 0; App = $app; Book = $wb; A1 = $a1 }
        }
    } catch {}
    return $list
}

function Get-ExcelNameMap {
    $map = @{}
    foreach ($item in @(Get-LiveExcelBooks)) { $map[$item.Name] = $true }
    return $map
}

function Find-NewHerdWorkbook($known) {
    $needle = $HebHerd
    if ($null -ne $script:ExportTitleNeedle) { $needle = [string]$script:ExportTitleNeedle }
    foreach ($item in @(Get-LiveExcelBooks)) {
        if ($known.ContainsKey($item.Name)) { continue }
        if ($needle -and $item.A1 -like "*$needle*") { return $item }
        if (-not $needle -and -not [string]::IsNullOrWhiteSpace($item.A1)) { return $item }
        if ([string]::IsNullOrWhiteSpace($item.A1)) { continue }
        Log-Step "Ignoring new workbook '$($item.Name)' because A1 is not the herd list"
        try {
            $item.App.DisplayAlerts = $false
            $item.Book.Close($false)
            Log-Step "Closed unrelated workbook '$($item.Name)'"
        } catch {
            Log-Step "Could not close unrelated workbook '$($item.Name)'"
        }
    }
    return $null
}

function Convert-HexWord([string]$Hex) {
    return -join ($Hex.Split(',') | ForEach-Object { [char]([Convert]::ToInt32($_.Trim(), 16)) })
}

function Get-SheetCellText($Sheet, [int]$Row, [int]$Col) {
    $text = ''
    try { $text = [string]$Sheet.Cells.Item($Row, $Col).Text } catch {}
    return $text.Trim()
}

function Test-SheetDate($Sheet, [int]$Row, [int]$Col) {
    $text = Get-SheetCellText $Sheet $Row $Col
    if ($text -match '\d{4}-\d{2}-\d{2}') { return $true }
    if ($text -match '\d{1,2}[./-]\d{1,2}[./-]\d{2,4}') { return $true }
    $raw = $null
    try { $raw = $Sheet.Cells.Item($Row, $Col).Value2 } catch {}
    if ($raw -is [datetime]) { return $true }
    $number = 0.0
    if ([double]::TryParse(([string]$raw), [ref]$number) -and $number -ge 30000 -and $number -le 80000) { return $true }
    return $false
}

function Test-SheetTag($Sheet, [int]$Row, [int]$Col) {
    $text = (Get-SheetCellText $Sheet $Row $Col) -replace '\s', ''
    return $text -match '^\d{1,8}$'
}

function Test-SheetGovId($Sheet, [int]$Row, [int]$Col) {
    $text = (Get-SheetCellText $Sheet $Row $Col) -replace '\s', ''
    if ($text -match '^\d{6,20}$') { return $true }
    if ($text -match '^\d(\.\d+)?[eE]\+\d+$') { return $true }
    $raw = $null
    try { $raw = $Sheet.Cells.Item($Row, $Col).Value2 } catch {}
    $number = 0.0
    if ([double]::TryParse(([string]$raw), [ref]$number) -and $number -ge 100000000000) { return $true }
    return $false
}

function Get-NoaSheetProfile([string]$Prefix) {
    switch ($Prefix) {
        'noa_herd' {
            return @{ Headers = @('0023', '05DE,05E1,05E4,05E8,0020,05E7,05D1,05D5,05E6,05D4', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05DE,05DE,05E9,05DC,05EA,05D9', '05DE,05D9,05DF', '05EA,05D7,05DC,05D5,05D1,05D4', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05DE,05E1,05E4,05E8,0020,05EA,05D2', '05D9,05DE,05D9,0020,05D7,05DC,05D9,05D1,05D4', '05D4,05E4,05E1,05E7,05EA,0020,05D4,05D6,05E8,05E2,05D4', '05DE,05E1,05D5,05DE,05E0,05EA,0020,05DC,05D9,05E6,05D9,05D0,05D4', '05DE,05E1,0020,05D4,05D6,05E8,0020,05D0,05D7,05E8,05D5,05E0,05D4', '05D9,05DE,05D9,05DD,0020,05DE,05D4,05D6,05E8,05E2,05D4', '05D9,05DE,05D9,05DD,0020,05D1,05D4,05E8,05D9,05D5,05DF', '05D9,05DE,05D9,05DD,0020,05DE,05D3,05E8,05D9,05E9,05D4', '05E8,05EA,0022,05E1,0020,05D0,05D7,05E8,05D5,05DF', '05DE,05DE,05D5,05E6,05E2,0020,05D7,05DC,05D1,0020,05D9,05D5,05DE,05D9', '05D7,05DC,05D1,0020,05D9,05D5,05DE,05D9,0020,05D0,05D7,05E8,05D5,05DF', '05D7,05DE,0022,05DE,0020,05E9,05D1,05D5,05E2,05D9', '05D7,05DE,0022,05DE,0020,05DE,05D5,05D0,05E8,05DA', '05D2,05D9,05DC,0020,05D1,05D7,05D5,05D3,05E9', '05DE,05D7,05DC,05D5,05EA,0020,05DE,05D3,05D1,05E7,05D5,05EA'); TagCol = 3; GovCol = 4 }
        }
        'noa_allevents' {
            return @{ Headers = @('05EA,05D0,05E8,05D9,05DA', '05D6,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05E1,05D5,05D2,0020,05D0,05E8,05D5,05E2', '05EA,05D0,05D5,05E8,0020,05D4,05D0,05E8,05D5,05E2', '05E7,05D1,05D5,05E6,05D5,05EA,0020,05E9,05D9,05D5,05DA'); TagCol = 2; DateCol = 1 }
        }
        'noa_diagtreat' {
            return @{ Headers = @('0023', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,0020,05D1,05E7,05E8', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05EA,05D7', '05EA,05D0,05E8,05D9,05DA,0020,05D0,05D9,05E8,05D5,05E2', '05D0,05D1,05D7,05E0,05D4', '05D8,05D9,05E4,05D5,05DC', '05EA,05E8,05D5,05E4,05D4', '05E8,05D5,05E4,05D0', '05E1,05D9,05D1,05EA,0020,05D6,05D9,05DE,05D5,05DF', '05D2,05D9,05DC,002F,05D9,05DE,05D9,0020,05D7,05DC,05D9,05D1,05D4', '05DE,05E6,05D1,0020,05D2,05D5,05E4,05E0,05D9', '05E1,05D5,05D2,0020,05DE,05E6,05D1,0020,05D2,05D5,05E4,05E0,05D9', '05D4,05E2,05E8,05D5,05EA', '05EA,05D0,05E8,05D9,05DA,0020,05D9,05E6,05D9,05D0,05D4'); TagCol = 2; DateCol = 5 }
        }
        'noa_insem' {
            return @{ Headers = @('05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,0020,05D1,05E7,05E8', '05EA,05D7', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05EA,05D0,05E8,05D9,05DA,0020,05D4,05D6,05E8,05E2,05D4', '05E9,05E2,05EA,0020,05D4,05D6,05E8,05E2,05D4', '05DE,05E1,0020,05D4,05D6,05E8', '05D9,05DE,05D9,05DD,0020,05DE,05D3,05E8,05D9,05E9,05D4,0020,05D0,05D5,0020,05D4,05D6,05E8,0020,05E7,05D5,05D3,05DE,05EA', '05D2,05D9,05DC,0020,002F,0020,05D9,05DE,05D9,0020,05D7,05DC,05D9,05D1,05D4', '05D1,05D3,0020,05D4,05E8,05D9,05D5,05DF', '05EA,05D0,05E8,05D9,05DA,0020,05DE,0022,05D2,0020,05E9,05D9,05D0,0020,05D7,05DC,05D1', '05DE,0022,05D2,0020,05E9,05D9,05D0,0020,05D7,05DC,05D1', '05E1,05D9,05D1,05EA,0020,05D4,05D2,05E9,05D4', '05E9,05DD,0020,05DE,05D6,05E8,05D9,05E2', '05E7,05D5,05D3,0020,05DE,05D6,05E8,05D9,05E2', '05DE,05E1,05E4,05E8,0020,05E4,05E8', '05E9,05DD,0020,05E4,05E8', '05D6,05E8,05DE,05D4,0020,05DE,05DE,05D5,05D9,05E0,05EA', '05E7,05E8,05D1,05D4,0020,05D1,05E9,05D0,05E8,05D5,05EA,0020,0025', '05D2,05D6,05E2', '05D2,05D9,05DC,0020,05D7,05D5,05D3,05E9,0020,05D4,05D6,0020,0031', '05E9,05DD,0020,05E4,05E8,05D5,05D8,05D5,05E7,05D5,05DC,0020,05E1,05D9,05E0,05DB,05E8,05D5,05DF', '05EA,05D0,05E8,05D9,05DA,0020,05EA,05D7,05D9,05DC,05EA,0020,05E4,05E8,05D5,05D8,05D5,05E7,05D5,05DC,0020,05E1,05D9,05E0,05DB,05E8,05D5,05DF'); TagCol = 1; DateCol = 4 }
        }
        'noa_calvings' {
            return @{ Headers = @('0023', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05EA,05D0,05E8,05D9,05DA,0020,05D4,05DE,05DC,05D8,05D4', '05E9,05E2,05EA,0020,05D4,05DE,05DC,05D8,05D4', '05DE,05E1,0020,05D4,05DE,05DC,002E', '05D0,05D5,05E8,05DA,0020,05D4,05E8,05D9,05D5,05DF', '05D7,05DC,05D1,0020,05D1,05D9,05D1,05D5,05E9', '05D9,05DE,05D9,0020,05D9,05D5,05D1,05E9', '05D9,05DE,05D9,0020,05D7,05DC,05D9,05D1,05D4', '05E6,0022,05D2,0020,05D9,05D5,05D1,05E9', '05D0,05D5,05E4,05DF,0020,05D4,05DE,05DC,05D8,05D4', '05D4,05E2,05E8,05D4', '05DE,05E1,05E4,05E8,0020,05D0,05D1', '05E9,05DD,0020,05D0,05D1', '05DE,05E1,0020,05D5,05DC,05D3,05D5,05EA,002E', '05D6,05D9,05D4,05D5,05D9,0020,05D5,05DC,05D3,0031', '05D2,05D5,05E8,05DC,0020,0031', '05DE,05D9,05DF,0020,0031', '05D6,05D9,05D4,05D5,05D9,0020,05D5,05DC,05D3,0020,0032', '05D2,05D5,05E8,05DC,0020,0032', '05DE,05D9,05DF,0020,0032', '05EA,05D0,05E8,05D9,05DA,0020,05D9,05E6,05D9,05D0,05D4'); TagCol = 2; DateCol = 3 }
        }
        'noa_abortions' {
            return @{ Headers = @('0023', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05EA,05D0,05E8,05D9,05DA,0020,05D4,05E4,05DC,05D4', '05E1,05D5,05D2,0020,05D4,05E4,05E8,05D9,05D4', '05E0,05E4,05EA,05D7,05D4,0020,05EA,05D7,05DC,05D5,05D1,05D4', '05DE,05E1,0020,05EA,05D7,002E', '05DE,05E1,05E4,05E8,0020,05D5,05DC,05D3,05D5,05EA', '05D0,05D5,05E8,05DA,0020,05D4,05E8,05D9,05D5,05DF', '05D0,05D5,05E4,05DF,0020,05D4,05DE,05DC,05D8,05D4', '05DE,05E1,05E4,05E8,0020,05D0,05D1', '05E9,05DD,0020,05D0,05D1', '05EA,05D0,05E8,05D9,05DA,0020,05D9,05E6,05D9,05D0,05D4'); TagCol = 2; DateCol = 4 }
        }
        'noa_dryoff' {
            return @{ Headers = @('0023', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05DE,05E1,05E4,05E8,0020,05EA,05D7,05DC,05D5,05D1,05D4', '05EA,05D0,05E8,05D9,05DA,0020,05D9,05D9,05D1,05D5,05E9', '05E1,05D9,05D1,05EA,0020,05D9,05D9,05D1,05D5,05E9', '05EA,05E8,05D5,05E4,05D4,0020,05D1,05D9,05D9,05D1,05D5,05E9', '05E8,05D1,05E2,05D9,05DD,0020,05E9,05D8,05D5,05E4,05DC,05D5', '05D9,05DE,05D9,0020,05D7,05DC,05D9,05D1,05D4,0020,05E2,05D3,0020,05D9,05D9,05D1,05D5,05E9', '05D9,05DE,05D9,05DD,0020,05DE,05D4,05EA,05E2,05D1,05E8,05D5,05EA,0020,05DC,05D9,05D9,05D1,05D5,05E9', '05DE,05E1,05E4,05E8,0020,05D0,05D1', '05E9,05DD,0020,05D0,05D1'); TagCol = 2; DateCol = 5 }
        }
        'noa_exits' {
            return @{ Headers = @('0023', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,002D,05D1,05E7,05E8', '05DE,05D9,05DF', '05E9,05DD,0020,05E7,05D1,05D5,05E6,05D4', '05EA,05D7', '05EA,05D0,05E8,05D9,05DA,0020,05D9,05E6,05D9,05D0,05D4', '05D2,05D9,05DC,0020,05D9,05E6,05D9,05D0,05D4,0020,05D1,05D9,05DE,05D9,05DD', '05D0,05D5,05DE,05D3,05DF,0020,05D4,05D5,05E8,05E9,05D4', '05E1,05D9,05D1,05EA,0020,05D9,05E6,05D9,05D0,05D4', '05D0,05D5,05E4,05DF,0020,05D9,05E6,05D9,05D0,05D4', '05DE,05E9,05E7,05DC,0020,05E0,05D8,05D5', '05E1,05DB,05D5,05DD,0020,05E1,05D4,0022,05DB', '05D9,05E2,05D3', '05EA,05E2,05D5,05D3,05EA,0020,05DE,05E9,05DC,05D5,05D7', '05D7,05E9,05D1,05D5,05E0,05D9,05EA,0020,05E7,05E9,05D5,05E8,05D4', '05D4,05D9,05EA,05E8,0020,05D4,05E2,05D1,05E8,05D4'); TagCol = 2; DateCol = 6 }
        }
        'noa_vetvisits' {
            return @{ Headers = @('05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,0020,05D1,05E7,05E8', '05EA,05D0,05E8,05D9,05DA,0020,05D6,05D9,05DE,05D5,05DF', '05E1,05D5,05D2,0020,05D6,05D9,05DE,05D5,05DF', '05EA,05D0,05D5,05E8,0020,05E1,05D9,05D1,05D4', '05EA,05D0,05E8,05D9,05DA,0020,05D4,05D0,05D1,05D7,05E0,05D4'); TagCol = 1; DateCol = 2 }
        }
        'noa_milkreviews' {
            return @{ Headers = @('05D7,05D5,05D3,05E9,0020,05D9,05D7,05E1', '05EA,05D0,05E8,05D9,05DA,0020,05D1,05D9,05E7,05D5,05E8,05EA', '05E9,05DD,0020,05DE,05D1,05E7,05E8', '05DE,05E6,05D1,0020,05D4,05D1,05D9,05E7,05D5,05E8,05EA', '05E1,05D5,05D2,0020,05D4,05D1,05D9,05E7,05D5,05E8,05EA'); DateCol = 2; TextCol = 4 }
        }
        'noa_vetvisits_list' {
            return @{ Headers = @('05EA,05D0,05E8,05D9,05DA,0020,05D1,05D9,05E7,05D5,05E8', '05E8,05E4,05EA,05DF', '05E1,05D5,05D2,0020,05D1,05D9,05E7,05D5,05E8', '05D4,05E2,05E8,05D4', '05DE,05E1,0020,05D1,05E0,05D9,0020,05D1,05E7,05E8'); DateCol = 1; TextCol = 3 }
        }
        'noa_vetvisit_detail' {
            return @{ Headers = @('05E1,05DE,05DF', '0023', '05D3,05D5,05D5,05D7', '05D6,05D9,05D4,05D5,05D9,0020,05D1,05DF,0020,05D1,05E7,05E8', '05E1,05D9,05D1,05EA,0020,05D6,05D9,05DE,05D5,05DF', '05DE,05D9,05DF', '05E7,05D1,05D5,05E6,05D4', '05D2,05D9,05DC,0020,05D7,05D5,05D3,05E9', '05E1,05D5,05D2,0020,05D6,05D9,05DE,05D5,05DF'); TagCol = 4 }
        }
    }
    throw "No sheet profile for $Prefix"
}

function Test-NoaSheetOnce($Book, [string]$Prefix) {
    $profile = Get-NoaSheetProfile $Prefix
    $sheet = $Book.Worksheets.Item(1)
    if ($profile.FlexibleMinCols) {
        $usedRows = 0
        $usedCols = 0
        try {
            $usedRows = [int]$sheet.UsedRange.Rows.Count
            $usedCols = [int]$sheet.UsedRange.Columns.Count
        } catch {}
        if ($usedRows -ge 2 -and $usedCols -ge [int]$profile.FlexibleMinCols) {
            return "flexible_${usedRows}x${usedCols}"
        }
        return $null
    }
    $expected = @($profile.Headers | ForEach-Object { Convert-HexWord $_ })
    $headerRow = 0
    for ($row = 1; $row -le 8; $row++) {
        $actual = @()
        $blank = 0
        for ($col = 1; $col -le $expected.Count; $col++) {
            $actual += (Get-SheetCellText $sheet $row $col)
            if ([string]::IsNullOrWhiteSpace($actual[-1])) { $blank++ }
        }
        if ($blank -gt 0) { continue }
        $match = $true
        for ($i = 0; $i -lt $expected.Count; $i++) {
            if ($actual[$i] -ne $expected[$i]) { $match = $false; break }
        }
        if ($match) { $headerRow = $row; break }
        throw "Headers do not match the $Prefix report"
    }
    if ($headerRow -eq 0) {
        $a1Text = Get-SheetCellText $sheet 1 1
        $usedRows = 0
        try { $usedRows = [int]$sheet.UsedRange.Rows.Count } catch {}
        if (-not [string]::IsNullOrWhiteSpace($a1Text) -and $usedRows -le 3) {
            $hasRow23 = $false
            for ($r0 = 2; $r0 -le 3; $r0++) {
                for ($c0 = 1; $c0 -le $expected.Count; $c0++) {
                    if (-not [string]::IsNullOrWhiteSpace((Get-SheetCellText $sheet $r0 $c0))) { $hasRow23 = $true; break }
                }
                if ($hasRow23) { break }
            }
            if (-not $hasRow23) { return 'EMPTY_SHEET' }
        }
        return $null
    }
    $dataRow = 0
    for ($row = $headerRow + 1; $row -le ($headerRow + 3); $row++) {
        $tagOk = $true
        $dateOk = $true
        $govOk = $true
        $textOk = $true
        if ($profile.TagCol) { $tagOk = Test-SheetTag $sheet $row $profile.TagCol }
        if ($profile.DateCol) { $dateOk = Test-SheetDate $sheet $row $profile.DateCol }
        if ($profile.GovCol) { $govOk = Test-SheetGovId $sheet $row $profile.GovCol }
        if ($profile.TextCol) { $textOk = (Get-SheetCellText $sheet $row $profile.TextCol).Length -ge 2 }
        if ($tagOk -and $dateOk -and $govOk -and $textOk) { $dataRow = $row; break }
    }
    if ($dataRow -eq 0) {
        $usedRows = 0
        $anyCell = $false
        for ($r2 = $headerRow + 1; $r2 -le ($headerRow + 3); $r2++) {
            for ($c2 = 1; $c2 -le $expected.Count; $c2++) {
                if (-not [string]::IsNullOrWhiteSpace((Get-SheetCellText $sheet $r2 $c2))) { $anyCell = $true; break }
            }
            if ($anyCell) { break }
        }
        try { $usedRows = [int]$sheet.UsedRange.Rows.Count } catch {}
        if (-not $anyCell -and $usedRows -le ($headerRow + 2)) { return 'EMPTY_SHEET' }
        return $null
    }
    $first = @()
    foreach ($col in @($profile.TagCol, $profile.DateCol, $profile.GovCol, $profile.TextCol)) {
        if ($col) { $first += (Get-SheetCellText $sheet $dataRow $col) }
    }
    return ($first -join ' | ')
}

function Wait-NoaSheetReady($Book, [string]$Prefix) {
    $previous = ''
    $stable = 0
    $emptyStable = 0
    for ($i = 1; $i -le 40; $i++) {
        $mark = Test-NoaSheetOnce $Book $Prefix
        if ($mark -eq 'EMPTY_SHEET') {
            $emptyStable++
            $stable = 0
            $previous = ''
            Log-Step "Sheet check: headers ready, 0 data rows ($emptyStable/3)"
            if ($emptyStable -ge 6) { return 'EMPTY_SHEET' }
        } elseif ($mark) {
            $emptyStable = 0
            Log-Step "Sheet check: $mark"
            if ($mark -eq $previous) {
                $stable++
                if ($stable -ge 1) { return $mark }
            } else { $stable = 0 }
            $previous = $mark
        } else {
            $emptyStable = 0
            Log-Step 'Sheet check: headers or first data row are not ready'
            $stable = 0
            $previous = ''
        }
        Pump 1000
    }
    throw 'The sheet headers or the first data row did not become valid'
}

function Send-HerdExportChord($proc, $herdHwnd, [bool]$HebrewMenu) {
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $proc.MainWindowHandle }
    [void][NoaWin32]::ActivateMdi([IntPtr]$herdHwnd)
    Pump 300
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $proc.MainWindowHandle }
    $grid = [NoaWin32]::FocusLargestGrid([IntPtr]$herdHwnd)
    Log-Step "Win32 FocusLargestGrid handle=$grid"
    if ($grid -eq [IntPtr]::Zero) { throw "Herd grid (pbdw) was not found" }
    $fg = [IntPtr]::Zero
    try { $fg = [NOACore]::GetForegroundWindow() } catch {}
    Log-Step "Foreground hwnd=$fg NOA hwnd=$($proc.MainWindowHandle)"
    if (Get-Command Assert-NoaForeground -ErrorAction SilentlyContinue) {
        if (-not (Assert-NoaForeground "herd-export")) { throw "NOA is not the foreground window, export keys were not sent" }
    }
    Pump 300
    if ($HebrewMenu) {
        $kaf = [string][char]0x05E7
        $tsadi = [string][char]0x05E6
        Log-Step "Triggering export via Hebrew menu (Alt+Kaf, Tsadi)"
        if (Get-Command Send-AltMenu -ErrorAction SilentlyContinue) { Send-AltMenu $kaf $tsadi 900 }
        else { Alt-Phys-Key 0x45; Pump 400; Phys-Key 0x4D }
    } else {
        Log-Step "Triggering export via Ctrl+E"
        if (Get-Command Ctrl-Phys-Key -ErrorAction SilentlyContinue) { Ctrl-Phys-Key 0x45 } else { [NoaWin32]::SendCtrlE() }
    }
}

function Confirm-ExcelTransfer {
    Pump 1200
    Log-Step "Confirming Excel transfer (ENTER)"
    if (Get-Command Mark-OwnInput -ErrorAction SilentlyContinue) { Mark-OwnInput 1500 }
    if (Get-Command Phys-Key -ErrorAction SilentlyContinue) { Phys-Key 0x0D } else { [NoaWin32]::SendKey(0x0D) }
}

function Get-ActiveChildWindow($NoaProc) {
    if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) {
        foreach ($h in @(Get-NoaInnerList $NoaProc)) {
            $title = ""
            try { $title = [string](Get-NoaTitle $h) } catch {}
            Log-Step "Inner FNWND title='$title'"
            if ($title -like "*$HebHerd*") { return $h }
        }
    }
    return $null
}

if (-not $AsLibrary) {
try {
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    $BannerForm = Start-Banner
    Log-Step "Bakai2_HerdData Run Report (v14) - waiting 5s banner lead-time"
    Pump 5000

    . (Join-Path $PSScriptRoot "NOA_RobotCore.ps1")
    if (-not (Test-Path $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1500
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    $script:NoaHwnd = Get-NoaMainHandle $proc
    Log-Step "NOA attached (PID=$($proc.Id)) frame=$script:NoaHwnd"

    Clear-NoaStartState $proc
    Pump 500

    $herdWin = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Log-Step "Opening Herd Data screen (ID 10012, attempt $attempt)..."
        if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
        else { [void][NoaWin32]::SetForegroundWindow($script:NoaHwnd) }
        Pump 300
        [void][NoaWin32]::PostMessage($script:NoaHwnd, 0x0111, [IntPtr]10012, [IntPtr]::Zero)
        Pump 3500
        $herdWin = Get-ActiveChildWindow $proc
        if ($null -ne $herdWin) {
            Log-Step "Verified: Herd Data child window is open. Waiting 2s..."
            Pump 2000
            break
        }
        Clear-NoaStartState $proc
    }
    if (-not $herdWin) { throw "Failed to open Herd Data window" }
    if ($herdWin -is [System.Array]) { $herdWin = @($herdWin)[-1] }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $knownBooks = Get-ExcelNameMap
    Log-Step ("Excel workbooks already open: " + (($knownBooks.Keys | Sort-Object) -join ", "))

    $lang = [NoaWin32]::LayoutLang($script:NoaHwnd)
    Log-Step ("NOA keyboard layout=0x{0:X4}" -f $lang)
    Invoke-ProvenHerdExport $proc

    $found = $null
    for ($i = 1; $i -le 25; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
        if ($found) { break }
    }
    if (-not $found) { throw "A new herd Excel workbook did not open" }
    Log-Step "New herd workbook detected: $($found.Name) A1=$($found.A1)"
    $sheetMark = Wait-NoaSheetReady $found.Book "noa_herd"
    Log-Step "Herd sheet accepted: $sheetMark"

    $TargetXlsx = Join-Path $ExportDir "$(if ($script:ExportFilePrefix) { $script:ExportFilePrefix } else { 'noa_herd' })_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel = $found.App
    $wb = $found.Book
    $excel.DisplayAlerts = $false
    $wb.SaveAs($TargetXlsx, 51)
    Log-Step "SUCCESS: Saved $TargetXlsx ($((Get-Item $TargetXlsx).Length) bytes)"

    $savedPid = 0
    try { $savedPid = [int]$excel.Hwnd } catch {}
    $wb.Saved = $true
    $wb.Close($false)
    $remaining = 0
    try { $remaining = [int]$excel.Workbooks.Count } catch { $remaining = -1 }
    if ($remaining -eq 0) { $excel.Quit() }
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()

    Pump 800
    $allExcel = @(Get-Process excel -ErrorAction SilentlyContinue)
    foreach ($ex in $allExcel) {
        if ($existingExcelPids -notcontains $ex.Id) {
            Log-Step "Closing newly spawned Excel process (PID=$($ex.Id))..."
            Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue
        }
    }
    if ($remaining -eq 0 -and $found.Pid -and ($existingExcelPids -notcontains $found.Pid)) {
        $still = Get-Process -Id $found.Pid -ErrorAction SilentlyContinue
        if ($still) { Stop-Process -Id $found.Pid -Force -ErrorAction SilentlyContinue }
    }
    Log-Step "Excel closed cleanly. Pre-existing Excel PIDs were left alone."
    $null = $savedPid

    Pump 500
    [void][NoaWin32]::PostMessage([IntPtr]$herdWin, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
    Pump 500
    [void](Dismiss-NoaPrompts $proc)
    Log-Step "DONE: Run completed cleanly."
    $ExitCode = 0
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    $ExitCode = 1
} finally {
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
    try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode
}