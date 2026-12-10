param([string]$ExportDir = "C:\BakAI2_Data\exports\noa")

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

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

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
$HebSave   = Decode-HexStr "05D405D005DD002005DC05E905DE05D505E8"

$ReportLines = New-Object System.Collections.Generic.List[string]
$ExitCode = 1
$BannerForm = $null

function Log-Step([string]$Msg) {
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Msg"
    $ReportLines.Add($line)
    Write-Output $line
}

function Start-Banner {
    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $f = New-Object System.Windows.Forms.Form
    $f.Text = "BakAI-II Robot"; $f.Size = New-Object System.Drawing.Size(680, 90)
    $f.StartPosition = "Manual"; $f.Location = New-Object System.Drawing.Point(([int](($screen.Width - 680) / 2)), 10)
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

function Sanitize-Noa($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    [void][NoaWin32]::SetForegroundWindow($NoaProc.MainWindowHandle)
    Pump 300
    for ($r = 1; $r -le 6; $r++) {
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $handled = $false
        foreach ($el in $all) {
            $n = [string]$el.Current.Name
            if ($n -like "*$HebBackup*") { Log-Step "Canceling backup prompt (ESC)"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
            if ($n -like "*$HebSave*")   { Log-Step "Dismissing save prompt"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
        }
        $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
        foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
            if ($w.Current.NativeWindowHandle -eq [int]$NoaProc.MainWindowHandle) { continue }
            if ($w.Current.ClassName -in @("#32770", "FNWND3")) {
                Log-Step "Closing inner window [$($w.Current.ClassName)]"
                try { $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close(); Pump 500; $handled = $true } catch { [NoaWin32]::SendKey(0x1B); Pump 500; $handled = $true }
            }
        }
        if (-not $handled) { break }
    }
}

function Get-ActiveChildWindow($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
        if ($w.Current.NativeWindowHandle -ne [int]$NoaProc.MainWindowHandle -and $w.Current.ClassName -eq "FNWND3") { return $w }
    }
    return $null
}

try {
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    $BannerForm = Start-Banner
    Log-Step "Bakai2_HerdData Run Report (v11-AutoSync)"
    Pump 2000

    . "C:\Users\SagiGurfinkel\BakAI-II\edge_agent\robot_runner\NOA_RobotCore.ps1"
    if (-not (Test-Path $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1500
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    Log-Step "NOA attached (PID=$($proc.Id))"

    Sanitize-Noa $proc
    Pump 500

    $herdWin = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Log-Step "Opening Herd Data screen (ID 10012, attempt $attempt)..."
        [void][NoaWin32]::SetForegroundWindow($proc.MainWindowHandle)
        Pump 300
        [void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10012, [IntPtr]::Zero)
        Pump 3500
        $herdWin = Get-ActiveChildWindow $proc
        if ($null -ne $herdWin) {
            Log-Step "Verified: Herd Data child window (FNWND3) is open! Waiting 2s..."
            Pump 2000
            break
        }
        Sanitize-Noa $proc
    }
    if (-not $herdWin) { throw "Failed to open Herd Data window" }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)

    $gridHwnd = [NoaWin32]::FocusLargestGrid($proc.MainWindowHandle)
    Log-Step "Win32 FocusLargestGrid handle=$gridHwnd"
    Pump 400

    Log-Step "Triggering Export (Ctrl+E)..."
    [NoaWin32]::SendCtrlE()
    Pump 2000

    Log-Step "Confirming Excel export (ENTER)..."
    [NoaWin32]::SendKey(0x0D)

    $excel = $null; $opened = $false
    for ($i = 1; $i -le 15; $i++) {
        Pump 1000
        if (Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }) {
            try {
                $excel = [System.Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
                if ($excel -and $excel.Workbooks.Count -gt 0) { $opened = $true; break }
            } catch {}
        }
    }
    if (-not $opened) { throw "Excel did not open within 15 seconds" }

    $TargetXlsx = Join-Path $ExportDir "noa_herd_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel.DisplayAlerts = $false
    $wb = $excel.ActiveWorkbook
    $wb.SaveAs($TargetXlsx, 51)
    Log-Step "SUCCESS: Saved $TargetXlsx ($((Get-Item $TargetXlsx).Length) bytes)"

    $wb.Saved = $true
    $wb.Close($false)
if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
[GC]::Collect(); [GC]::WaitForPendingFinalizers()
Pump 800
Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $existingExcelPids -notcontains param([string]$ExportDir = "C:\BakAI2_Data\exports\noa")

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

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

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
$HebSave   = Decode-HexStr "05D405D005DD002005DC05E905DE05D505E8"

$ReportLines = New-Object System.Collections.Generic.List[string]
$ExitCode = 1
$BannerForm = $null

function Log-Step([string]$Msg) {
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Msg"
    $ReportLines.Add($line)
    Write-Output $line
}

function Start-Banner {
    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $f = New-Object System.Windows.Forms.Form
    $f.Text = "BakAI-II Robot"; $f.Size = New-Object System.Drawing.Size(680, 90)
    $f.StartPosition = "Manual"; $f.Location = New-Object System.Drawing.Point(([int](($screen.Width - 680) / 2)), 10)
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

function Sanitize-Noa($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    [void][NoaWin32]::SetForegroundWindow($NoaProc.MainWindowHandle)
    Pump 300
    for ($r = 1; $r -le 6; $r++) {
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $handled = $false
        foreach ($el in $all) {
            $n = [string]$el.Current.Name
            if ($n -like "*$HebBackup*") { Log-Step "Canceling backup prompt (ESC)"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
            if ($n -like "*$HebSave*")   { Log-Step "Dismissing save prompt"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
        }
        $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
        foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
            if ($w.Current.NativeWindowHandle -eq [int]$NoaProc.MainWindowHandle) { continue }
            if ($w.Current.ClassName -in @("#32770", "FNWND3")) {
                Log-Step "Closing inner window [$($w.Current.ClassName)]"
                try { $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close(); Pump 500; $handled = $true } catch { [NoaWin32]::SendKey(0x1B); Pump 500; $handled = $true }
            }
        }
        if (-not $handled) { break }
    }
}

function Get-ActiveChildWindow($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
        if ($w.Current.NativeWindowHandle -ne [int]$NoaProc.MainWindowHandle -and $w.Current.ClassName -eq "FNWND3") { return $w }
    }
    return $null
}

try {
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    $BannerForm = Start-Banner
    Log-Step "Bakai2_HerdData Run Report (v11-AutoSync)"
    Pump 2000

    . "C:\Users\SagiGurfinkel\BakAI-II\edge_agent\robot_runner\NOA_RobotCore.ps1"
    if (-not (Test-Path $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1500
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    Log-Step "NOA attached (PID=$($proc.Id))"

    Sanitize-Noa $proc
    Pump 500

    $herdWin = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Log-Step "Opening Herd Data screen (ID 10012, attempt $attempt)..."
        [void][NoaWin32]::SetForegroundWindow($proc.MainWindowHandle)
        Pump 300
        [void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10012, [IntPtr]::Zero)
        Pump 3500
        $herdWin = Get-ActiveChildWindow $proc
        if ($null -ne $herdWin) {
            Log-Step "Verified: Herd Data child window (FNWND3) is open! Waiting 2s..."
            Pump 2000
            break
        }
        Sanitize-Noa $proc
    }
    if (-not $herdWin) { throw "Failed to open Herd Data window" }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)

    $gridHwnd = [NoaWin32]::FocusLargestGrid($proc.MainWindowHandle)
    Log-Step "Win32 FocusLargestGrid handle=$gridHwnd"
    Pump 400

    Log-Step "Triggering Export (Ctrl+E)..."
    [NoaWin32]::SendCtrlE()
    Pump 2000

    Log-Step "Confirming Excel export (ENTER)..."
    [NoaWin32]::SendKey(0x0D)

    $excel = $null; $opened = $false
    for ($i = 1; $i -le 15; $i++) {
        Pump 1000
        if (Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }) {
            try {
                $excel = [System.Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
                if ($excel -and $excel.Workbooks.Count -gt 0) { $opened = $true; break }
            } catch {}
        }
    }
    if (-not $opened) { throw "Excel did not open within 15 seconds" }

    $TargetXlsx = Join-Path $ExportDir "noa_herd_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel.DisplayAlerts = $false
    $wb = $excel.ActiveWorkbook
    $wb.SaveAs($TargetXlsx, 51)
    Log-Step "SUCCESS: Saved $TargetXlsx ($((Get-Item $TargetXlsx).Length) bytes)"

    $wb.Saved = $true
    $wb.Close($false)
if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
[GC]::Collect(); [GC]::WaitForPendingFinalizers()
Pump 800
Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $existingExcelPids -notcontains $.Id } | ForEach-Object {
Log-Step "Closing newly spawned Excel process (PID=$($.Id))..."
Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
}
Log-Step "Excel closed cleanly."
Pump 500
[void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10303, [IntPtr]::Zero)
Pump 500
Log-Step "DONE: Run completed cleanly."
$ExitCode = 0
} catch {
Log-Step "ERROR: $($_.Exception.Message)"
$ExitCode = 1
} finally {
if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode.Id } | ForEach-Object {
Log-Step "Closing newly spawned Excel process (PID=$(param([string]$ExportDir = "C:\BakAI2_Data\exports\noa")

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

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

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
$HebSave   = Decode-HexStr "05D405D005DD002005DC05E905DE05D505E8"

$ReportLines = New-Object System.Collections.Generic.List[string]
$ExitCode = 1
$BannerForm = $null

function Log-Step([string]$Msg) {
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Msg"
    $ReportLines.Add($line)
    Write-Output $line
}

function Start-Banner {
    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $f = New-Object System.Windows.Forms.Form
    $f.Text = "BakAI-II Robot"; $f.Size = New-Object System.Drawing.Size(680, 90)
    $f.StartPosition = "Manual"; $f.Location = New-Object System.Drawing.Point(([int](($screen.Width - 680) / 2)), 10)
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

function Sanitize-Noa($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    [void][NoaWin32]::SetForegroundWindow($NoaProc.MainWindowHandle)
    Pump 300
    for ($r = 1; $r -le 6; $r++) {
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $handled = $false
        foreach ($el in $all) {
            $n = [string]$el.Current.Name
            if ($n -like "*$HebBackup*") { Log-Step "Canceling backup prompt (ESC)"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
            if ($n -like "*$HebSave*")   { Log-Step "Dismissing save prompt"; [NoaWin32]::SendKey(0x1B); Pump 600; $handled = $true; break }
        }
        $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
        foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
            if ($w.Current.NativeWindowHandle -eq [int]$NoaProc.MainWindowHandle) { continue }
            if ($w.Current.ClassName -in @("#32770", "FNWND3")) {
                Log-Step "Closing inner window [$($w.Current.ClassName)]"
                try { $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close(); Pump 500; $handled = $true } catch { [NoaWin32]::SendKey(0x1B); Pump 500; $handled = $true }
            }
        }
        if (-not $handled) { break }
    }
}

function Get-ActiveChildWindow($NoaProc) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($NoaProc.MainWindowHandle)
    $winCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $winCond)) {
        if ($w.Current.NativeWindowHandle -ne [int]$NoaProc.MainWindowHandle -and $w.Current.ClassName -eq "FNWND3") { return $w }
    }
    return $null
}

try {
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    $BannerForm = Start-Banner
    Log-Step "Bakai2_HerdData Run Report (v11-AutoSync)"
    Pump 2000

    . "C:\Users\SagiGurfinkel\BakAI-II\edge_agent\robot_runner\NOA_RobotCore.ps1"
    if (-not (Test-Path $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1500
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    Log-Step "NOA attached (PID=$($proc.Id))"

    Sanitize-Noa $proc
    Pump 500

    $herdWin = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Log-Step "Opening Herd Data screen (ID 10012, attempt $attempt)..."
        [void][NoaWin32]::SetForegroundWindow($proc.MainWindowHandle)
        Pump 300
        [void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10012, [IntPtr]::Zero)
        Pump 3500
        $herdWin = Get-ActiveChildWindow $proc
        if ($null -ne $herdWin) {
            Log-Step "Verified: Herd Data child window (FNWND3) is open! Waiting 2s..."
            Pump 2000
            break
        }
        Sanitize-Noa $proc
    }
    if (-not $herdWin) { throw "Failed to open Herd Data window" }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)

    $gridHwnd = [NoaWin32]::FocusLargestGrid($proc.MainWindowHandle)
    Log-Step "Win32 FocusLargestGrid handle=$gridHwnd"
    Pump 400

    Log-Step "Triggering Export (Ctrl+E)..."
    [NoaWin32]::SendCtrlE()
    Pump 2000

    Log-Step "Confirming Excel export (ENTER)..."
    [NoaWin32]::SendKey(0x0D)

    $excel = $null; $opened = $false
    for ($i = 1; $i -le 15; $i++) {
        Pump 1000
        if (Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }) {
            try {
                $excel = [System.Runtime.InteropServices.Marshal]::GetActiveObject("Excel.Application")
                if ($excel -and $excel.Workbooks.Count -gt 0) { $opened = $true; break }
            } catch {}
        }
    }
    if (-not $opened) { throw "Excel did not open within 15 seconds" }

    $TargetXlsx = Join-Path $ExportDir "noa_herd_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
    $excel.DisplayAlerts = $false
    $wb = $excel.ActiveWorkbook
    $wb.SaveAs($TargetXlsx, 51)
    Log-Step "SUCCESS: Saved $TargetXlsx ($((Get-Item $TargetXlsx).Length) bytes)"

    $wb.Saved = $true
    $wb.Close($false)
if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
[GC]::Collect(); [GC]::WaitForPendingFinalizers()
Pump 800
Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $existingExcelPids -notcontains $.Id } | ForEach-Object {
Log-Step "Closing newly spawned Excel process (PID=$($.Id))..."
Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
}
Log-Step "Excel closed cleanly."
Pump 500
[void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10303, [IntPtr]::Zero)
Pump 500
Log-Step "DONE: Run completed cleanly."
$ExitCode = 0
} catch {
Log-Step "ERROR: $($_.Exception.Message)"
$ExitCode = 1
} finally {
if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
try { Set-Clipboard -Value ($ReportLines -join [System.Environment]::NewLine) } catch {}
}
exit $ExitCode.Id))..."
Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
}
Log-Step "Excel closed cleanly."
Pump 500
[void][NoaWin32]::PostMessage($proc.MainWindowHandle, 0x0111, [IntPtr]10303, [IntPtr]::Zero)
Pump 500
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