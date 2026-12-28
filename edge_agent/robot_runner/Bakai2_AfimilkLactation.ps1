# Bakai2_AfimilkLactation.ps1
# AfiFarm lactation export: open each cow, copy the lactation report, save one Excel file.
# Read-only. Does not press Save, data entry, or row lock.
# Farm identity comes from farm_identity.json. Exit 8 = wrong or missing farm.
# Cow list for later BakAI-2 integration:
#   -Cows 1004,1168,1187,1207
#   -CowList C:\BakAI2_Data\exports\afimilk\cows.txt
# A file may contain one cow per line, or numbers separated by comma, semicolon, or space.
# Before any AfiFarm click: red banner, 5 second warning, then keyboard or mouse stops the run (exit 9).
# Banner failure refuses the UI (exit 20). A cow is saved only after the open cow, lactation screen,
# selector הכל, and the report table have been checked.

param(
    [string[]]$Cows = @(),
    [string]$CowList = "",
    [int]$Limit = 0,
    [switch]$SkipExisting,
    [switch]$ListOnly,
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"

if ([Threading.Thread]::CurrentThread.ApartmentState -ne "STA") {
    $argList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $MyInvocation.MyCommand.Path)
    if ($Cows.Count -gt 0) { $argList += @("-Cows", ($Cows -join ",")) }
    if ($CowList) { $argList += @("-CowList", $CowList) }
    if ($Limit -gt 0) { $argList += @("-Limit", "$Limit") }
    if ($SkipExisting) { $argList += "-SkipExisting" }
    if ($ListOnly) { $argList += "-ListOnly" }
    if ($ConfigPath) { $argList += @("-ConfigPath", $ConfigPath) }
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList $argList -Wait -PassThru -NoNewWindow
    exit $p.ExitCode
}

$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
[void](Resolve-BakaiPaths -ConfigPath $ConfigPath)
$guard = $script:BakaiFarmGuard
if (-not $guard -or -not (Test-Path -LiteralPath $guard)) { $guard = Join-Path $here "Bakai_FarmGuard.ps1" }
. $guard
$identity = Assert-BakaiFarm
$farmId = [string]$identity.farm_id
. (Join-Path $here "Bakai2_RobotGuard.ps1")

function Join-BkChars([int[]]$Codes) {
    return (-join ($Codes | ForEach-Object { [char]$_ }))
}

$TxtCopyExcel = Join-BkChars 1492,1506,1514,1511,32,1491,1493,1495,32,1500,1488,1511,1505,1500
$TxtAll = Join-BkChars 1492,1499,1500
$TxtMilking = Join-BkChars 1495,1493,1500,1489,1493,1514
$TxtDry = Join-BkChars 1497,1489,1513,1493,1514
$TxtOk = Join-BkChars 1488,1497,1513,1493,1512
$TxtClose = Join-BkChars 1505,1490,1493,1512
$TxtSave = Join-BkChars 1513,1502,1493,1512
$TxtMenuBar = "Menu Bar"
$TxtByGroup = Join-BkChars 1500,1508,1497,32,1511,1489,1493,1510,1493,1514
$TxtFarmRoot = Join-BkChars 1502,1513,1511
$TxtAfiFarmHeb = Join-BkChars 1488,1508,1497,1508,1488,1512,1501

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$afiLactDef = @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class AfiLact {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint procId);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  [DllImport("user32.dll")] public static extern void mouse_event(int f, int x, int y, int d, int e);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, StringBuilder l);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr GetParent(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr m);
  [DllImport("user32.dll")] public static extern int GetMenuString(IntPtr m, int id, StringBuilder s, int n, int flag);
  [DllImport("user32.dll")] public static extern bool GetMenuItemRect(IntPtr h, IntPtr m, uint item, out RECT r);
  [DllImport("kernel32.dll")] public static extern IntPtr OpenProcess(int access, bool inherit, int pid);
  [DllImport("kernel32.dll")] public static extern IntPtr VirtualAllocEx(IntPtr p, IntPtr addr, UIntPtr size, int type, int protect);
  [DllImport("kernel32.dll")] public static extern bool VirtualFreeEx(IntPtr p, IntPtr addr, UIntPtr size, int type);
  [DllImport("kernel32.dll")] public static extern bool WriteProcessMemory(IntPtr p, IntPtr addr, byte[] buf, int size, out int written);
  [DllImport("kernel32.dll")] public static extern bool ReadProcessMemory(IntPtr p, IntPtr addr, byte[] buf, int size, out int read);
  [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  public struct RECT { public int L, T, R, B; }
  public struct POINT { public int X; public int Y; }
  public static IntPtr Found = IntPtr.Zero;
  public static string WantClass = "";
  public static string WantTitle = "";
  public static bool MatchTop(IntPtr h, IntPtr l) {
    if (!IsWindowVisible(h)) return true;
    var c = new StringBuilder(64);
    var t = new StringBuilder(128);
    GetClassName(h, c, 64);
    GetWindowText(h, t, 128);
    if ((WantClass.Length == 0 || c.ToString() == WantClass) && (WantTitle.Length == 0 || t.ToString() == WantTitle)) {
      Found = h; return false;
    }
    return true;
  }
}
"@
if (-not ('AfiLact' -as [type])) {
  try {
    Add-Type -TypeDefinition $afiLactDef
  } catch {
    Start-Sleep -Milliseconds 900
    Add-Type -TypeDefinition $afiLactDef
  }
}

$logDir = Join-Path $script:BakaiLogDir "_robot_test"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$logPath = Join-Path $logDir ("afimilk_lactation_" + $stamp + ".log")

function Write-LactLog([string]$Message) {
    $line = (Get-Date -Format "HH:mm:ss") + " " + $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
    Write-Host $line
}

$outRoot = $script:BakaiAfimilkExport
if ([string]::IsNullOrWhiteSpace($outRoot)) { $outRoot = Join-Path $script:BakaiDataRoot "exports\afimilk" }
$outDir = Join-Path $outRoot ("lactation_" + $farmId + "_" + (Get-Date -Format "yyyyMMdd"))
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$lockPath = Join-Path $script:BakaiDataRoot "config\afimilk_lactation.lock"
if (Test-Path -LiteralPath $lockPath) {
    $old = (Get-Content -LiteralPath $lockPath -ErrorAction SilentlyContinue | Select-Object -First 1)
    $oldPid = 0
    if ([string]$old -match '^(\d+)\b') { $oldPid = [int]$Matches[1] }
    $alive = $false
    if ($oldPid -gt 0 -and $oldPid -ne $PID) {
        if (Get-Process -Id $oldPid -ErrorAction SilentlyContinue) { $alive = $true }
    }
    if ($alive) {
        Write-LactLog ("lock exists (alive PID $oldPid): " + $old)
        exit 10
    }
    Write-LactLog ("removing stale lock: " + $old)
    Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
}
Set-Content -LiteralPath $lockPath -Value ($PID.ToString() + " " + $stamp) -Encoding ASCII

$script:LastCursor = New-Object AfiLact+POINT
[void][AfiLact]::GetCursorPos([ref]$script:LastCursor)
$script:RobotMoved = $false

function Wait-HumanIdle {
    Test-BkHuman
}

function Move-RobotCursor([int]$X, [int]$Y) {
    Mark-BkOwnInput 900
    [void][AfiLact]::SetCursorPos($X, $Y)
    $script:LastCursor = New-Object AfiLact+POINT
    $script:LastCursor.X = $X
    $script:LastCursor.Y = $Y
    $script:RobotMoved = $true
}

function Send-RobotKeys([string]$Keys) {
    Test-BkHuman
    Mark-BkOwnInput 1500
    [System.Windows.Forms.SendKeys]::SendWait($Keys)
}

function Click-At([int]$X, [int]$Y, [switch]$Right) {
    Wait-HumanIdle
    Move-RobotCursor $X $Y
    Wait-BkGuard 60
    Mark-BkOwnInput 900
    if ($Right) {
        [AfiLact]::mouse_event(0x0008, 0, 0, 0, 0)
        [AfiLact]::mouse_event(0x0010, 0, 0, 0, 0)
    } else {
        [AfiLact]::mouse_event(0x0002, 0, 0, 0, 0)
        [AfiLact]::mouse_event(0x0004, 0, 0, 0, 0)
    }
}

function Get-AfiProcess {
    $p = Get-Process afifarm -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $p) { throw "AfiFarm is not open" }
    return $p
}

function Get-AfiHwnd {
    # Process.MainWindowHandle can briefly point at a small untitled helper window.
    $p = Get-AfiProcess
    $wantPid = [uint32]$p.Id
    $script:AfiBestHwnd = [IntPtr]::Zero
    $script:AfiBestArea = 0
    $script:AfiWantPid = $wantPid
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiLact]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $script:AfiWantPid) { return $true }
        $t = New-Object System.Text.StringBuilder 160
        [void][AfiLact]::GetWindowText($h, $t, 160)
        $titleStr = $t.ToString()
        if ($titleStr -notlike "*AfiFarm*" -and $titleStr -notlike "*$TxtAfiFarmHeb*") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        $area = ($r.R - $r.L) * ($r.B - $r.T)
        if ($area -gt $script:AfiBestArea) {
            $script:AfiBestArea = $area
            $script:AfiBestHwnd = $h
        }
        return $true
    }
    [void][AfiLact]::EnumWindows($cb, [IntPtr]::Zero)
    if ($script:AfiBestHwnd -eq [IntPtr]::Zero) { throw "AfiFarm window is not open" }
    return $script:AfiBestHwnd
}

function Focus-Afi {
    $hwnd = Get-AfiHwnd
    [void][AfiLact]::ShowWindow($hwnd, 9)
    [void][AfiLact]::SetForegroundWindow($hwnd)
    Wait-BkGuard 200
    return $hwnd
}

function Find-TopWindow([string]$ClassName) {
    $script:TopHit = [IntPtr]::Zero
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -eq $ClassName) {
            $script:TopHit = $h
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumWindows($cb, [IntPtr]::Zero)
    return $script:TopHit
}

function Get-ChildButtons([IntPtr]$Main) {
    $script:BtnHits = New-Object System.Collections.Generic.List[object]
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        $t = New-Object System.Text.StringBuilder 128
        [void][AfiLact]::GetClassName($h, $c, 64)
        [void][AfiLact]::GetWindowText($h, $t, 128)
        if ($c.ToString() -eq "Button") {
            $script:BtnHits.Add([pscustomobject]@{ Hwnd = $h; Parent = [AfiLact]::GetParent($h); Text = $t.ToString() })
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows($Main, $cb, [IntPtr]::Zero)
    return $script:BtnHits
}

function Close-KnownDialog {
    $p = Get-AfiProcess
    $wantPid = [uint32]$p.Id
    $script:DlgButtons = New-Object System.Collections.Generic.List[object]
    $topCb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $pid2 = [uint32]0
        [void][AfiLact]::GetWindowThreadProcessId($h, [ref]$pid2)
        if ($pid2 -ne $script:DlgPid) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -eq "#32770") {
            foreach ($b in @(Get-ChildButtons $h)) { $script:DlgButtons.Add($b) }
        }
        return $true
    }
    $script:DlgPid = $wantPid
    [void][AfiLact]::EnumWindows($topCb, [IntPtr]::Zero)

    $innerBtns = @(Get-ChildButtons (Get-AfiHwnd))
    $saveParents = New-Object 'System.Collections.Generic.HashSet[long]'
    foreach ($b in $innerBtns) {
        if ($b.Text -eq $TxtSave) { [void]$saveParents.Add($b.Parent.ToInt64()) }
    }
    foreach ($b in $innerBtns) {
        if (-not $saveParents.Contains($b.Parent.ToInt64())) { $script:DlgButtons.Add($b) }
    }

    foreach ($b in $script:DlgButtons) {
        if ($b.Text -eq $TxtClose) {
            Write-LactLog "closing error dialog"
            [void][AfiLact]::PostMessage($b.Hwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
            Wait-BkGuard 600
            return "closed"
        }
    }
    foreach ($b in $script:DlgButtons) {
        if ($b.Text -eq $TxtOk) {
            Write-LactLog "dismissing notice dialog"
            [void][AfiLact]::PostMessage($b.Hwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
            Wait-BkGuard 600
            return "notice"
        }
    }
    return ""
}

function Find-MainMenuBar {
    $hwnd = Get-AfiHwnd
    $mainRect = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect($hwnd, [ref]$mainRect)
    $script:MainMenu = $null
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetWindowText($h, $t, 64)
        if ($t.ToString() -ne $TxtMenuBar) { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        if (($r.R - $r.L) -gt 400 -and $r.T -lt ($mainRect.T + 80)) {
            $script:MainMenu = [pscustomobject]@{ L = $r.L; T = $r.T; W = ($r.R - $r.L) }
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    return $script:MainMenu
}

function Get-MainMenuLabels($Menu) {
    $bmp = New-Object System.Drawing.Bitmap ([Math]::Min(700, $Menu.W)), 16
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($Menu.L, ($Menu.T + 4), 0, 0, $bmp.Size)
    $g.Dispose()
    $runs = New-Object System.Collections.Generic.List[object]
    $runL = -1
    for ($x = 0; $x -le $bmp.Width; $x++) {
        $dark = 0
        if ($x -lt $bmp.Width) {
            for ($y = 0; $y -lt $bmp.Height; $y++) {
                $p = $bmp.GetPixel($x, $y)
                if ((($p.R + $p.G + $p.B) / 3) -lt 170) { $dark++ }
            }
        }
        if ($x -lt $bmp.Width -and $dark -ge 1) { if ($runL -lt 0) { $runL = $x } }
        elseif ($runL -ge 0) { $runs.Add(@([int]$runL, [int]($x - 1))); $runL = -1 }
    }
    $bmp.Dispose()
    $merged = New-Object System.Collections.Generic.List[object]
    foreach ($run in $runs) {
        if ($merged.Count -eq 0) { $merged.Add(@([int]$run[0], [int]$run[1])); continue }
        $last = $merged[$merged.Count - 1]
        if (([int]$run[0] - [int]$last[1]) -le 6) { $last[1] = [int]$run[1] }
        else { $merged.Add(@([int]$run[0], [int]$run[1])) }
    }
    $labels = New-Object System.Collections.Generic.List[object]
    foreach ($m in $merged) {
        if (([int]$m[1] - [int]$m[0]) -lt 12) { continue }
        $labels.Add([pscustomobject]@{
            X = $Menu.L + [int](([int]$m[0] + [int]$m[1]) / 2)
            Y = $Menu.T + 9
        })
    }
    return $labels
}

function Find-AfiPopupMenu {
    $wantPid = [uint32](Get-AfiProcess).Id
    $mainRect = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$mainRect)
    $minTop = $mainRect.T + 25
    $script:PopupRect = $null
    $script:PopupPid = $wantPid
    $script:PopupMinTop = $minTop
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiLact]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $script:PopupPid) { return $true }
        $c = New-Object System.Text.StringBuilder 80
        [void][AfiLact]::GetClassName($h, $c, 80)
        if ($c.ToString() -notlike "Afx:*") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        $ht = $r.B - $r.T
        # The Window menu narrows when few child windows are open. Measured 126x106 with one window, and about 355 wide when several windows were open.
        if ($w -ge 80 -and $w -le 500 -and $ht -ge 50 -and $ht -le 360 -and $r.T -gt $script:PopupMinTop) {
            $script:PopupRect = $r
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumWindows($cb, [IntPtr]::Zero)
    return $script:PopupRect
}

function Get-CloseAllPoint($Popup) {
    $w = $Popup.R - $Popup.L
    $h = $Popup.B - $Popup.T
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($Popup.L, $Popup.T, 0, 0, $bmp.Size)
    $g.Dispose()
    $rows = New-Object System.Collections.Generic.List[int]
    $in = $false
    $start = 0
    for ($y = 0; $y -le $bmp.Height; $y++) {
        $dark = 0
        if ($y -lt $bmp.Height) {
            for ($x = 8; $x -lt ($bmp.Width - 8); $x++) {
                $p = $bmp.GetPixel($x, $y)
                if ((($p.R + $p.G + $p.B) / 3) -lt 140) { $dark++ }
            }
        }
        if ($y -lt $bmp.Height -and $dark -ge 4) { if (-not $in) { $in = $true; $start = $y } }
        elseif ($in) {
            $in = $false
            if (($y - $start) -ge 6) { $rows.Add([int](($start + $y - 1) / 2)) }
        }
    }
    $bmp.Dispose()
    if ($rows.Count -lt 2) { throw "Window menu rows were not found" }
    # Close All is the last command above the separator, before the open-window list.
    $closeRow = $rows[0]
    for ($i = 1; $i -lt $rows.Count; $i++) {
        if (([int]$rows[$i] - [int]$rows[$i - 1]) -gt 18) { $closeRow = $rows[$i - 1]; break }
        $closeRow = $rows[$i]
    }
    return @{ X = [int](($Popup.L + $Popup.R) / 2); Y = ($Popup.T + [int]$closeRow) }
}

function Close-AllAfiWindows {
    [void](Focus-Afi)
    $popup = Find-AfiPopupMenu
    if (-not $popup) {
        $menu = Find-MainMenuBar
        if (-not $menu) { throw "main menu bar was not found" }
        $labels = @(Get-MainMenuLabels $menu)
        if ($labels.Count -lt 6) {
            foreach ($tp in @(Get-Process -Name WindowsTerminal, powershell -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })) {
                [void][AfiLact]::ShowWindow($tp.MainWindowHandle, 6)
            }
            Wait-BkGuard 350
            [void](Focus-Afi)
            $menu = Find-MainMenuBar
            if ($menu) { $labels = @(Get-MainMenuLabels $menu) }
        }
        if ($labels.Count -lt 6) { throw "main menu labels were not found" }
        # Measured left to right on this AfiFarm menu: File, Edit, View, Tools, Window, Help.
        $windowItem = $labels[4]
        Write-LactLog ("open Window menu at " + $windowItem.X + "," + $windowItem.Y)
        Click-At $windowItem.X $windowItem.Y
        $popupDeadline = (Get-Date).AddSeconds(2)
        while ((Get-Date) -lt $popupDeadline -and -not $popup) {
            Start-Sleep -Milliseconds 150
            Test-BkHuman
            $popup = Find-AfiPopupMenu
        }
        if (-not $popup) {
            [void](Focus-Afi)
            Click-At $windowItem.X $windowItem.Y
            $popupDeadline2 = (Get-Date).AddSeconds(2)
            while ((Get-Date) -lt $popupDeadline2 -and -not $popup) {
                Start-Sleep -Milliseconds 150
                Test-BkHuman
                $popup = Find-AfiPopupMenu
            }
        }
    }
    if (-not $popup) { throw "Window menu did not open" }
    $pt = Get-CloseAllPoint $popup
    Write-LactLog ("close all at " + $pt.X + "," + $pt.Y)
    Click-At $pt.X $pt.Y
    Wait-BkGuard 800
    Write-LactLog "closed all AfiFarm windows"
}

function Find-CowMenuBar {
    $p = Get-AfiProcess
    $mainRect = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$mainRect)
    $script:MenuHits = New-Object System.Collections.Generic.List[object]
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetWindowText($h, $t, 64)
        if ($t.ToString() -ne $TxtMenuBar) { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        if ($w -gt 400 -and $r.T -gt ($mainRect.T + 80)) {
            $script:MenuHits.Add([pscustomobject]@{ L = $r.L; T = $r.T; W = $w })
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    if ($script:MenuHits.Count -eq 0) {
        Start-Sleep -Milliseconds 200
        [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    }
    if ($script:MenuHits.Count -eq 0) { return $null }
    return ($script:MenuHits | Sort-Object T -Descending | Select-Object -First 1)
}

function Find-HerdTree {
    $p = Get-AfiProcess
    $mainRect = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$mainRect)
    $script:TreeHits = New-Object System.Collections.Generic.List[object]
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "SysTreeView32") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        # herd tree sits inside the cow/herd view, to the right of the folder tree
        if ($r.L -gt ($mainRect.L + 250) -and ($r.B - $r.T) -gt 200) {
            $script:TreeHits.Add([pscustomobject]@{ Hwnd = $h; L = $r.L })
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    if ($script:TreeHits.Count -eq 0) { return [IntPtr]::Zero }
    $best = $script:TreeHits | Sort-Object L -Descending | Select-Object -First 1
    return [IntPtr]$best.Hwnd
}

function Find-AnimalEdit {
    $p = Get-AfiProcess
    $mr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$mr)
    $script:EditHit = [IntPtr]::Zero
    $script:EditRect = $null
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Edit") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        if ($w -ge 90 -and $w -le 180 -and $r.T -ge $mr.T -and $r.T -le ($mr.T + 70)) {
            $script:EditHit = $h
            $script:EditRect = $r
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    return $script:EditHit
}

function Get-AnimalFieldText {
    $edit = Find-AnimalEdit
    if ($edit -eq [IntPtr]::Zero) { return "" }
    $sb = New-Object System.Text.StringBuilder 32
    [void][AfiLact]::SendMessage($edit, 0x000D, [IntPtr]32, $sb)
    return $sb.ToString().Trim()
}

function Get-AnimalFieldPoint {
    $edit = Find-AnimalEdit
    if ($edit -ne [IntPtr]::Zero -and $script:EditRect) {
        $r = $script:EditRect
        return @{ X = [int](($r.L + $r.R) / 2); Y = [int](($r.T + $r.B) / 2) }
    }
    $p = Get-AfiProcess
    $mr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$mr)
    return @{ X = ($mr.L + 152); Y = ($mr.T + 36) }
}

function Test-VisibleClass([string]$ClassName) {
    $p = Get-AfiProcess
    $script:ClassHit = $false
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -eq $ClassName) { $script:ClassHit = $true; return $false }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    return $script:ClassHit
}

function Find-LactationComboArrow($Menu) {
    # The lactation selector is the white box on the toolbar under the cow menu.
    $scanW = [Math]::Min(420, [Math]::Max(120, ($Menu.W - 80)))
    $bmp = New-Object System.Drawing.Bitmap $scanW, 28
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(($Menu.L + 80), ($Menu.T + 16), 0, 0, $bmp.Size)
    $g.Dispose()
    $runs = New-Object System.Collections.Generic.List[object]
    $runL = -1
    for ($x = 0; $x -lt $bmp.Width; $x++) {
        $white = 0
        for ($y = 4; $y -lt 24; $y++) {
            $px = $bmp.GetPixel($x, $y)
            if ($px.R -gt 245 -and $px.G -gt 245 -and $px.B -gt 245) { $white++ }
        }
        if ($white -ge 8) {
            if ($runL -lt 0) { $runL = $x }
        } elseif ($runL -ge 0) {
            $runs.Add(@($runL, ($x - 1)))
            $runL = -1
        }
    }
    if ($runL -ge 0) { $runs.Add(@($runL, ($bmp.Width - 1))) }
    $bmp.Dispose()
    $bestL = -1; $bestR = -1
    $mergeL = -1; $mergeR = -1
    foreach ($run in $runs) {
        if ($mergeL -lt 0) { $mergeL = $run[0]; $mergeR = $run[1]; continue }
        if (($run[0] - $mergeR) -le 4) { $mergeR = $run[1]; continue }
        if (($mergeR - $mergeL) -gt ($bestR - $bestL)) { $bestL = $mergeL; $bestR = $mergeR }
        $mergeL = $run[0]; $mergeR = $run[1]
    }
    if ($mergeL -ge 0 -and ($mergeR - $mergeL) -gt ($bestR - $bestL)) { $bestL = $mergeL; $bestR = $mergeR }
    if ($bestL -lt 0 -or ($bestR - $bestL) -lt 28) { throw "lactation selector was not found" }
    return @{ X = ($Menu.L + 80 + $bestR - 6); Left = ($Menu.L + 80 + $bestL); Y = ($Menu.T + 28) }
}

function Open-Cow([string]$Cow) {
    Write-LactLog ("open cow " + $Cow)
    [void](Focus-Afi)
    $pt = Get-AnimalFieldPoint
    Click-At $pt.X $pt.Y
    Start-Sleep -Milliseconds 150
    Test-BkHuman
    Send-RobotKeys ("{END}" + ("{BACKSPACE}" * 10) + $Cow)
    Wait-BkGuard 200
    $typed = Get-AnimalFieldText
    if ($typed -ne $Cow) {
        Click-At $pt.X $pt.Y
        Start-Sleep -Milliseconds 150
        Test-BkHuman
        Send-RobotKeys ("^a{BACKSPACE}" + $Cow)
        Wait-BkGuard 200
        $typed = Get-AnimalFieldText
    }
    if ($typed -ne $Cow) { throw "animal field shows '$typed' after typing cow $Cow" }
    Send-RobotKeys "{ENTER}"
    Wait-BkGuard 900
    $dlg = Close-KnownDialog
    if ($dlg -eq "notice") { return $false }
    if ($dlg -eq "closed") { throw "AfiFarm error dialog while opening cow $Cow" }
    $deadline = (Get-Date).AddSeconds(6)
    while ((Get-Date) -lt $deadline) {
        if ((Find-CowMenuBar) -ne $null) { return $true }
        Wait-BkGuard 300
    }
    return $false
}

function Read-TreeText([IntPtr]$Tree, [IntPtr]$Proc, [IntPtr]$Remote, [IntPtr]$TextRemote, [IntPtr]$Item) {
    $zero = New-Object byte[] 240
    $w = 0
    [void][AfiLact]::WriteProcessMemory($Proc, $TextRemote, $zero, 240, [ref]$w)
    $buf = New-Object byte[] 64
    [BitConverter]::GetBytes([int]17).CopyTo($buf, 0)
    [BitConverter]::GetBytes($Item.ToInt64()).CopyTo($buf, 8)
    [BitConverter]::GetBytes($TextRemote.ToInt64()).CopyTo($buf, 24)
    [BitConverter]::GetBytes([int]100).CopyTo($buf, 32)
    [void][AfiLact]::WriteProcessMemory($Proc, $Remote, $buf, 64, [ref]$w)
    [void][AfiLact]::SendMessage($Tree, 0x113E, [IntPtr]::Zero, $Remote)
    $tb = New-Object byte[] 240
    $r = 0
    [void][AfiLact]::ReadProcessMemory($Proc, $TextRemote, $tb, 240, [ref]$r)
    return ([Text.Encoding]::Unicode.GetString($tb).Trim([char]0))
}

function Get-TreeRootText {
    $tree = Find-HerdTree
    if ($tree -eq [IntPtr]::Zero) { return "" }
    $pidAfi = (Get-AfiProcess).Id
    $proc = [AfiLact]::OpenProcess(0x1F0FFF, $false, $pidAfi)
    $remote = [AfiLact]::VirtualAllocEx($proc, [IntPtr]::Zero, [UIntPtr]::new(512), 0x3000, 0x04)
    $textRemote = [IntPtr]($remote.ToInt64() + 128)
    $root = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]0, [IntPtr]::Zero)
    $text = ""
    if ($root -ne [IntPtr]::Zero) { $text = Read-TreeText $tree $proc $remote $textRemote $root }
    [void][AfiLact]::VirtualFreeEx($proc, $remote, [UIntPtr]::Zero, 0x8000)
    [void][AfiLact]::CloseHandle($proc)
    return $text
}

function Get-TreeModeText {
    $tree = Find-HerdTree
    if ($tree -eq [IntPtr]::Zero) { return "" }
    $tr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect($tree, [ref]$tr)
    $script:TreeComboText = ""
    $script:TreeTargetRect = $tr
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "ComboBox") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        $t0 = $script:TreeTargetRect
        if ($r.T -lt $t0.T -and $r.T -ge ($t0.T - 55) -and [Math]::Abs($r.L - $t0.L) -lt 120) {
            $sb = New-Object System.Text.StringBuilder 128
            [void][AfiLact]::GetWindowText($h, $sb, 128)
            $script:TreeComboText = $sb.ToString().Trim()
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    return $script:TreeComboText
}

function Ensure-GroupTree {
    if ((Get-TreeRootText) -eq $TxtFarmRoot -or (Get-TreeModeText) -eq $TxtByGroup) { return }
    Write-LactLog "switching herd tree to group view"
    $tree = Find-HerdTree
    if ($tree -eq [IntPtr]::Zero) { throw "herd tree is not open" }
    $tr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect($tree, [ref]$tr)
    Click-At ($tr.L + 80) ($tr.T - 22)
    Wait-BkGuard 400
    $list = Find-TopWindow "ComboLBox"
    if ($list -eq [IntPtr]::Zero) { throw "herd tree mode list did not open" }
    $count = [AfiLact]::SendMessage($list, 0x018B, [IntPtr]::Zero, [IntPtr]::Zero).ToInt32()
    $index = -1
    for ($i = 0; $i -lt $count; $i++) {
        $sb = New-Object System.Text.StringBuilder 128
        [void][AfiLact]::SendMessage($list, 0x0189, [IntPtr]$i, $sb)
        if ($sb.ToString() -eq $TxtByGroup) { $index = $i }
    }
    if ($index -lt 0) { throw "group view item missing from herd tree list" }
    $lr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect($list, [ref]$lr)
    $rowH = [Math]::Max(12, [int](($lr.B - $lr.T) / [Math]::Max(1, $count)))
    Click-At ([int](($lr.L + $lr.R) / 2)) ($lr.T + ($index * $rowH) + [int]($rowH / 2))
    Wait-BkGuard 800
    if ((Get-TreeRootText) -ne $TxtFarmRoot -and (Get-TreeModeText) -ne $TxtByGroup) { throw "herd tree did not switch to group view" }
}

function Get-HerdCows {
    $tree = Find-HerdTree
    if ($tree -eq [IntPtr]::Zero) { throw "herd tree is not open" }
    $pidAfi = (Get-AfiProcess).Id
    $proc = [AfiLact]::OpenProcess(0x1F0FFF, $false, $pidAfi)
    $remote = [AfiLact]::VirtualAllocEx($proc, [IntPtr]::Zero, [UIntPtr]::new(512), 0x3000, 0x04)
    $textRemote = [IntPtr]($remote.ToInt64() + 128)
    $script:HerdRows = New-Object System.Collections.Generic.List[object]
    $script:TreeVisits = 0
    $script:WalkTree = $tree
    $script:WalkProc = $proc
    $script:WalkRemote = $remote
    $script:WalkText = $textRemote
    function Walk-Nums([IntPtr]$Item, [string]$Group) {
        if ($script:TreeVisits -gt 4000) { return }
        $script:TreeVisits++
        $child = [AfiLact]::SendMessage($script:WalkTree, 0x110A, [IntPtr]4, $Item)
        if ($child -eq [IntPtr]::Zero) {
            $text = Read-TreeText $script:WalkTree $script:WalkProc $script:WalkRemote $script:WalkText $Item
            if ($text -match '^\d+$') { $script:HerdRows.Add([pscustomobject]@{ Cow = $text; Group = $Group }) }
            return
        }
        $guard = 0
        while ($child -ne [IntPtr]::Zero -and $guard -lt 800) {
            $guard++
            Walk-Nums $child $Group
            $child = [AfiLact]::SendMessage($script:WalkTree, 0x110A, [IntPtr]1, $child)
        }
    }
    $root = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]0, [IntPtr]::Zero)
    $farm = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]4, $root)
    while ($farm -ne [IntPtr]::Zero) {
        $grp = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]4, $farm)
        while ($grp -ne [IntPtr]::Zero) {
            $gname = Read-TreeText $tree $proc $remote $textRemote $grp
            if ($gname -eq $TxtMilking -or $gname -eq $TxtDry) { Walk-Nums $grp $gname }
            $grp = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]1, $grp)
        }
        $farm = [AfiLact]::SendMessage($tree, 0x110A, [IntPtr]1, $farm)
    }
    if ($script:HerdRows.Count -eq 0 -and $root -ne [IntPtr]::Zero) {
        function Walk-AnyGroups([IntPtr]$Item, [string]$GrpLabel) {
            if ($script:TreeVisits -gt 6000) { return }
            $script:TreeVisits++
            $child = [AfiLact]::SendMessage($script:WalkTree, 0x110A, [IntPtr]4, $Item)
            $txt = Read-TreeText $script:WalkTree $script:WalkProc $script:WalkRemote $script:WalkText $Item
            if ($child -eq [IntPtr]::Zero) {
                if ($txt -match '^\d+$') { $script:HerdRows.Add([pscustomobject]@{ Cow = $txt; Group = $GrpLabel }) }
                return
            }
            $nextLbl = if ($txt) { $txt } else { $GrpLabel }
            $g2 = 0
            while ($child -ne [IntPtr]::Zero -and $g2 -lt 800) {
                $g2++
                Walk-AnyGroups $child $nextLbl
                $child = [AfiLact]::SendMessage($script:WalkTree, 0x110A, [IntPtr]1, $child)
            }
        }
        Walk-AnyGroups $root ""
    }
    [void][AfiLact]::VirtualFreeEx($proc, $remote, [UIntPtr]::Zero, 0x8000)
    [void][AfiLact]::CloseHandle($proc)
    Write-LactLog ("tree visits " + $script:TreeVisits)
    return $script:HerdRows
}

function Clear-ClipboardSafe {
    for ($ci = 0; $ci -lt 6; $ci++) {
        try {
            [System.Windows.Forms.Clipboard]::Clear()
            return
        } catch {
            Wait-BkGuard 60
        }
    }
    Write-LactLog "clipboard clear busy (continuing)"
}

function Get-ClipboardDifBytes {
    for ($ci = 0; $ci -lt 4; $ci++) {
        try {
            $obj = [System.Windows.Forms.Clipboard]::GetDataObject()
            if (-not $obj -or -not $obj.GetDataPresent("DataInterchangeFormat")) { return $null }
            $data = $obj.GetData("DataInterchangeFormat")
            if ($data -is [System.IO.MemoryStream]) { return $data.ToArray() }
            if ($data -is [byte[]]) { return $data }
            return [Text.Encoding]::GetEncoding(862).GetBytes([string]$data)
        } catch {
            if ($ci -eq 3) {
                Write-LactLog ("clipboard busy during GetDataObject: " + $_.Exception.Message)
            }
            Wait-BkGuard 60
        }
    }
    return $null
}

function Convert-DifRows([byte[]]$Bytes) {
    $lines = [Text.Encoding]::GetEncoding(862).GetString($Bytes) -split "`r?`n"
    $i = 0
    while ($i -lt $lines.Count -and $lines[$i].Trim() -ne "DATA") { $i++ }
    if ($i -ge $lines.Count) { throw "clipboard DIF has no DATA section" }
    $i += 3
    $rows = New-Object System.Collections.Generic.List[object]
    $cur = New-Object System.Collections.Generic.List[string]
    while ($i -lt $lines.Count) {
        $line = $lines[$i]
        if ($line -eq "-1,0") {
            $i++
            if ($i -ge $lines.Count) { break }
            if ($lines[$i] -eq "BOT") {
                if ($cur.Count -gt 0) { $rows.Add(@($cur.ToArray())); $cur.Clear() }
            } elseif ($lines[$i] -eq "EOD") {
                break
            }
            $i++
            continue
        }
        if ($line -eq "1,0") {
            $i++
            $cur.Add($lines[$i].Trim('"'))
            $i++
            continue
        }
        if ($line -like "0,*") {
            $num = $line.Substring(2)
            $i++
            if ($num -eq "" -and $i -lt $lines.Count -and $lines[$i] -eq "V") { $cur.Add("") } else { $cur.Add($num) }
            $i++
            continue
        }
        $i++
    }
    if ($cur.Count -gt 0) { $rows.Add(@($cur.ToArray())) }
    return $rows
}

function Save-LactationWorkbook([string]$Path, $Rows, [string]$Cow) {
    $excel = $null
    $book = $null
    try {
        $excel = New-Object -ComObject Excel.Application
        $excel.Visible = $false
        $excel.DisplayAlerts = $false
        $book = $excel.Workbooks.Add()
        $sheet = $book.Worksheets.Item(1)
        $sheet.Name = "lactation"
        $rowList = New-Object System.Collections.Generic.List[object]
        foreach ($row in @($Rows)) { $rowList.Add($row) }
        $maxCols = 1
        foreach ($vals in $rowList) {
            $n = @($vals).Count
            if ($n -gt $maxCols) { $maxCols = $n }
        }
        $rowCount = [int]$rowList.Count
        $grid = New-Object 'object[,]' ($rowCount + 1), $maxCols
        $grid[0, 0] = [string]$Cow
        for ($r = 0; $r -lt $rowCount; $r++) {
            $vals = @($rowList[$r])
            for ($c = 0; $c -lt $vals.Count; $c++) { $grid[($r + 1), $c] = [string]$vals[$c] }
        }
        $endName = "X"
        if ($maxCols -le 26) { $endName = [string][char](64 + $maxCols) }
        $range = $sheet.Range("A1", ($endName + [string]($rowCount + 1)))
        $range.NumberFormat = "@"
        $range.Value2 = $grid
        $sheet.Columns.AutoFit() | Out-Null
        if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force }
        $book.SaveAs($Path, 51)
        $book.Close($false)
    } finally {
        if ($book) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($book) }
        if ($excel) {
            if ($excel.Workbooks.Count -eq 0) { $excel.Quit() }
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
        }
        [GC]::Collect()
    }
}

function Find-LactationCaption($Menu) {
    $p = Get-AfiProcess
    $script:CaptionRect = $null
    $script:CaptionHwnd = [IntPtr]::Zero
    $cb = [AfiLact+EnumProc]{
        param($h, $l)
        if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::GetWindowText($h, $t, 64)
        if ($t.ToString() -ne "Caption Bar") { return $true }
        $r = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect($h, [ref]$r)
        if ($r.T -ge ($Menu.T + 15) -and $r.T -le ($Menu.T + 100) -and ($r.R - $r.L) -gt 350) {
            $script:CaptionRect = $r
            $script:CaptionHwnd = $h
            return $false
        }
        return $true
    }
    [void][AfiLact]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    if ($script:CaptionRect) {
        return [pscustomobject]@{
            Hwnd = $script:CaptionHwnd
            L = $script:CaptionRect.L
            T = $script:CaptionRect.T
            R = $script:CaptionRect.R
            B = $script:CaptionRect.B
        }
    }
    return $null
}

function Wait-BkWinRt($WinRtTask, $ResultType) {
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq "IAsyncOperation``1" } | Select-Object -First 1
    $net = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $net.Wait(-1) | Out-Null
    return $net.Result
}

function Read-CaptionOcr($Caption) {
    if ($Caption.Hwnd -and $Caption.Hwnd -ne [IntPtr]::Zero) {
        try {
            $el = [System.Windows.Automation.AutomationElement]::FromHandle($Caption.Hwnd)
            if ($el) {
                $n = [string]$el.Current.Name
                if ($n -and $n -ne "Caption Bar" -and $n -match '\d') { return $n }
                $sub = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
                $parts = @()
                foreach ($s in $sub) {
                    $sn = [string]$s.Current.Name
                    if ($sn -and $sn -ne "Caption Bar") { $parts += $sn }
                }
                $joined = ($parts -join " ").Trim()
                if ($joined -match '\d') { return $joined }
            }
        } catch {}
    }

    if (-not $script:BkOcrReady) {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        $null = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
        $null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
        $null = [Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
        $null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
        $null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
        $script:BkOcrReady = $true
    }
    $totalW = [Math]::Max(120, ($Caption.R - $Caption.L))
    if ($totalW -le 700) {
        $left = $Caption.L
        $width = $totalW
    } else {
        $left = $Caption.L + 880
        $width = 400
        if (($left + $width) -gt $Caption.R) { $width = $Caption.R - $left }
        if ($width -lt 120) {
            $width = [Math]::Min(550, $totalW)
            $left = $Caption.R - $width
        }
    }
    $top = $Caption.T
    $capH = [Math]::Min(36, [Math]::Max(24, ($Caption.B - $Caption.T)))
    $src = New-Object System.Drawing.Bitmap $width, $capH
    $g = [System.Drawing.Graphics]::FromImage($src)
    $g.CopyFromScreen($left, $top, 0, 0, $src.Size)
    $g.Dispose()

    $engines = New-Object System.Collections.Generic.List[object]
    foreach ($tag in @("he", "en-US")) {
        try {
            $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language $tag))
            if ($eng) { [void]$engines.Add($eng) }
        } catch {}
    }
    try {
        $up = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        if ($up) { [void]$engines.Add($up) }
    } catch {}
    if ($engines.Count -eq 0) { throw "Windows OCR engine unavailable for caption verification" }

    function Invoke-OcrOnBmp([System.Drawing.Bitmap]$Img, [string]$OutName) {
        $big = New-Object System.Drawing.Bitmap ($Img.Width * 3), ($Img.Height * 3)
        $g2 = [System.Drawing.Graphics]::FromImage($big)
        $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g2.DrawImage($Img, 0, 0, $big.Width, $big.Height)
        $g2.Dispose()
        $p = Join-Path $logDir $OutName
        $big.Save($p, [System.Drawing.Imaging.ImageFormat]::Png)
        $big.Dispose()
        $file = Wait-BkWinRt ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
        $stream = Wait-BkWinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Wait-BkWinRt ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-BkWinRt ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $bestTxt = ""
        foreach ($eng in $engines) {
            $res = Wait-BkWinRt ($eng.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $t = [string]$res.Text
            if ($t -match '\d') { $bestTxt = $t; break }
            if ($t -and -not $bestTxt) { $bestTxt = $t }
        }
        try { $stream.Dispose() } catch {}
        return $bestTxt
    }

    # White text on blue caption bar has high Red channel; blue background has low Red.
    $bw = New-Object System.Drawing.Bitmap $src.Width, $src.Height
    for ($x = 0; $x -lt $src.Width; $x++) {
        for ($y = 0; $y -lt $src.Height; $y++) {
            $px = $src.GetPixel($x, $y)
            if ($px.R -gt 145) {
                $bw.SetPixel($x, $y, [System.Drawing.Color]::Black)
            } else {
                $bw.SetPixel($x, $y, [System.Drawing.Color]::White)
            }
        }
    }
    $ocrText = Invoke-OcrOnBmp $bw "lact_caption_ocr_bw.png"
    $bw.Dispose()
    if ($ocrText -notmatch '\d') {
        $ocrOrig = Invoke-OcrOnBmp $src "lact_caption_ocr.png"
        if ($ocrOrig) { $ocrText = $ocrOrig }
    }
    $src.Dispose()
    if (-not $ocrText) {
        Write-LactLog ("caption ocr empty rect=" + $Caption.L + "," + $Caption.T + ".." + $Caption.R + "," + $Caption.B)
    }
    return $ocrText
}

function Assert-OpenCow([string]$Cow, $Menu) {
    $text = ""
    for ($i = 0; $i -lt 5; $i++) {
        $caption = Find-LactationCaption $Menu
        if (-not $caption) { Write-LactLog "caption bar not found under menu.T=$($Menu.T)" }
        if ($caption) { $text = Read-CaptionOcr $caption }
        Write-LactLog ("caption ocr " + $text)
        if ($text -match ("(^|[^\d])" + [regex]::Escape($Cow) + "([^\d]|$)")) { return }
        Wait-BkGuard 300
    }
    throw "lactation caption does not show cow $Cow"
}

function Test-LactationSelector($Menu) {
    for ($i = 0; $i -lt 4; $i++) {
        try { [void](Find-LactationComboArrow $Menu); return $true } catch { Wait-BkGuard 200 }
    }
    return $false
}

function Open-LactationScreen {
    $menu = Find-CowMenuBar
    if (-not $menu) { throw "cow menu bar not found" }
    if (-not (Test-LactationSelector $menu)) {
        Click-At ($menu.L + 297) ($menu.T + 8)
        Wait-BkGuard 400
        Send-RobotKeys "{ESC}"
        Wait-BkGuard 500
        $menu = Find-CowMenuBar
    }
    if (-not $menu) { throw "lactation screen did not open" }
    if (-not (Test-LactationSelector $menu)) { throw "not on the lactation screen" }
    return $menu
}

function Wait-LactationList {
    $deadline = (Get-Date).AddMilliseconds(1200)
    while ((Get-Date) -lt $deadline) {
        $list = Find-TopWindow "ComboLBox"
        if ($list -ne [IntPtr]::Zero) { return $list }
        Wait-BkGuard 150
    }
    return [IntPtr]::Zero
}

function Open-LactationList($Menu) {
    if ((Find-TopWindow "ComboLBox") -ne [IntPtr]::Zero) {
        Close-LactationList $Menu
    }
    $arrow = $null
    for ($i = 0; $i -lt 4 -and -not $arrow; $i++) {
        try { $arrow = Find-LactationComboArrow $Menu } catch { Wait-BkGuard 200 }
    }
    if (-not $arrow) { throw "lactation selector was not found" }
    $list = [IntPtr]::Zero
    for ($try = 0; $try -lt 3 -and $list -eq [IntPtr]::Zero; $try++) {
        try { $arrow = Find-LactationComboArrow $Menu } catch { }
        Write-LactLog ("open lactation list try " + ($try + 1) + " at " + $arrow.X + "," + $arrow.Y)
        Click-At $arrow.X $arrow.Y
        $list = Wait-LactationList
        # A second click closes a list that opened slowly. Wait again before clicking.
        if ($list -eq [IntPtr]::Zero) { $list = Wait-LactationList }
    }
    if ($list -eq [IntPtr]::Zero) { throw "lactation list did not open" }
    return $list
}

function Get-LactationListState($List) {
    $count = [AfiLact]::SendMessage($List, 0x018B, [IntPtr]::Zero, [IntPtr]::Zero).ToInt32()
    $allIndex = -1
    for ($i = 0; $i -lt $count; $i++) {
        $sb = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::SendMessage($List, 0x0189, [IntPtr]$i, $sb)
        if ($sb.ToString() -eq $TxtAll) { $allIndex = $i }
    }
    $selected = [AfiLact]::SendMessage($List, 0x0188, [IntPtr]::Zero, [IntPtr]::Zero).ToInt32()
    $selectedText = ""
    if ($selected -ge 0) {
        $sb = New-Object System.Text.StringBuilder 64
        [void][AfiLact]::SendMessage($List, 0x0189, [IntPtr]$selected, $sb)
        $selectedText = $sb.ToString()
    }
    return @{ Count = $count; AllIndex = $allIndex; Selected = $selected; SelectedText = $selectedText }
}

function Close-LactationList($Menu) {
    if ((Find-TopWindow "ComboLBox") -eq [IntPtr]::Zero) { return }
    # Escape does not close this AfiFarm list. Clicking the selector arrow closes it.
    $arrow = Find-LactationComboArrow $Menu
    Click-At $arrow.X $arrow.Y
    Wait-BkGuard 300
    if ((Find-TopWindow "ComboLBox") -ne [IntPtr]::Zero) {
        Click-At ($Menu.L + 220) ($Menu.T + 180)
        Wait-BkGuard 300
    }
    if ((Find-TopWindow "ComboLBox") -ne [IntPtr]::Zero) { throw "lactation list stayed open" }
}

function Select-LactationListRow($List, [int]$Index, [int]$Count) {
    $lr = New-Object AfiLact+RECT
    [void][AfiLact]::GetWindowRect($List, [ref]$lr)
    $rowH = [Math]::Max(12, [int](($lr.B - $lr.T) / [Math]::Max(1, $Count)))
    $y = $lr.T + ($Index * $rowH) + [int]($rowH / 2)
    $x = [int](($lr.L + $lr.R) / 2)
    Write-LactLog ("lactation list click index " + $Index + " at " + $x + "," + $y + " rows=" + $Count + " height=" + ($lr.B - $lr.T))
    Click-At $x $y
    Wait-BkGuard 1200
}

function Select-AllLactations($Menu) {
    # Open the lactation list once. Choose All only if it is not already selected.
    $list = Open-LactationList $Menu
    $state = Get-LactationListState $list
    if ($state.AllIndex -lt 0) {
        Close-LactationList $Menu
        throw "lactation list has no All item"
    }
    Write-LactLog ("lactation list selected '" + $state.SelectedText + "' allIndex=" + $state.AllIndex + " count=" + $state.Count)
    if ($state.SelectedText -ne $TxtAll) {
        Select-LactationListRow $list $state.AllIndex $state.Count
        $list = Find-TopWindow "ComboLBox"
        if ($list -ne [IntPtr]::Zero) { $state = Get-LactationListState $list }
        else { $state.SelectedText = $TxtAll }
    }
    Close-LactationList $Menu
    if ($state.SelectedText -ne $TxtAll) { throw "lactation selector is not on All" }
    Write-LactLog "lactation selector is on All"
    return $true
}

function Show-LactationReport($Menu) {
    # On the graph the toolbar button says דוח immediately left of the lactation combobox.
    for ($try = 0; $try -lt 2; $try++) {
        if (-not (Test-VisibleClass "PESGraphClass")) { break }
        $btnX = $Menu.L + 73
        try {
            $arr = Find-LactationComboArrow $Menu
            if ($arr -and $arr.Left) { $btnX = [Math]::Max(($Menu.L + 20), ([int]$arr.Left - 22)) }
        } catch {}
        Click-At $btnX ($Menu.T + 28)
        $deadline = (Get-Date).AddSeconds(5)
        while ((Get-Date) -lt $deadline -and (Test-VisibleClass "PESGraphClass")) { Wait-BkGuard 200 }
        if ((Test-VisibleClass "PESGraphClass") -and $btnX -ne ($Menu.L + 73)) {
            Click-At ($Menu.L + 73) ($Menu.T + 28)
            $deadline2 = (Get-Date).AddSeconds(4)
            while ((Get-Date) -lt $deadline2 -and (Test-VisibleClass "PESGraphClass")) { Wait-BkGuard 200 }
        }
    }
    if (Test-VisibleClass "PESGraphClass") { throw "lactation report table is not showing" }
    return $true
}

function Copy-LactationReport($Menu) {
    Clear-ClipboardSafe
    Close-LactationList $Menu
    # Click the report table above the centered warning banner.
    $copyX = $Menu.L + [Math]::Min(352, [Math]::Max(150, [int]($Menu.W * 0.65)))
    $copyY = $Menu.T + 253
    Write-LactLog ("right-click report at " + $copyX + "," + $copyY)
    Click-At $copyX $copyY -Right
    # Do not pump the banner while the context menu is open. DoEvents can close it.
    Start-Sleep -Milliseconds 350
    Test-BkHuman
    $cursor = New-Object AfiLact+POINT
    [void][AfiLact]::GetCursorPos([ref]$cursor)
    $popup = Find-TopWindow "#32768"
    if ($popup -eq [IntPtr]::Zero) {
        Write-LactLog ("report context menu did not open, cursor " + $cursor.X + "," + $cursor.Y)
        $script:PopupDump = New-Object System.Collections.Generic.List[string]
        $dump = [AfiLact+EnumProc]{
            param($h, $l)
            if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
            $c = New-Object System.Text.StringBuilder 64
            [void][AfiLact]::GetClassName($h, $c, 64)
            $cls = $c.ToString()
            if ($cls -eq '#32768' -or $cls -eq 'ComboLBox' -or $cls -like '*Menu*' -or $cls -like '*Popup*') {
                $script:PopupDump.Add($cls)
            }
            return $true
        }
        [void][AfiLact]::EnumWindows($dump, [IntPtr]::Zero)
        Write-LactLog ("popup classes " + ($script:PopupDump -join ','))
        return $null
    }
    $hmenu = [AfiLact]::SendMessage($popup, 0x01E1, [IntPtr]::Zero, [IntPtr]::Zero)
    $count = [AfiLact]::GetMenuItemCount($hmenu)
    $copyIndex = -1
    for ($i = 0; $i -lt $count; $i++) {
        $sb = New-Object System.Text.StringBuilder 128
        [void][AfiLact]::GetMenuString($hmenu, $i, $sb, 128, 0x400)
        if ($sb.ToString() -eq $TxtCopyExcel) { $copyIndex = $i; break }
    }
    if ($copyIndex -lt 0) {
        Write-LactLog ("report menu has no copy item, count=" + $count)
        Send-RobotKeys "{ESC}"
        return $null
    }
    Write-LactLog ("copy menu item " + $copyIndex)
    $rect = New-Object AfiLact+RECT
    [void][AfiLact]::GetMenuItemRect([IntPtr]::Zero, $hmenu, [uint32]$copyIndex, [ref]$rect)
    Click-At ([int](($rect.L + $rect.R) / 2)) ([int](($rect.T + $rect.B) / 2))
    Wait-BkGuard 140
    $deadline = (Get-Date).AddSeconds(8)
    while ((Get-Date) -lt $deadline) {
        $bytes = Get-ClipboardDifBytes
        if ($bytes -and $bytes.Length -gt 100) {
            $text = [Text.Encoding]::GetEncoding(862).GetString($bytes)
            $clipLines = @($text -split "`r?`n" | ForEach-Object { $_.Trim() })
            if ($clipLines -contains "DATA") { return $bytes }
        }
        Wait-BkGuard 250
    }
    return $null
}

function Export-OneCow([string]$Cow, [string]$Group) {
    $xlsx = Join-Path $outDir ($Cow + ".xlsx")
    if ($SkipExisting -and (Test-Path -LiteralPath $xlsx)) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; Rows = ""; FirstDate = ""; LastDate = ""; File = $xlsx; Status = "skipped_existing"; Error = "" }
    }
    $opened = Open-Cow $Cow
    if (-not $opened) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; Rows = 0; FirstDate = ""; LastDate = ""; File = ""; Status = "not_opened"; Error = "cow card did not open" }
    }
    $menu = Open-LactationScreen
    Write-LactLog ("lactation screen cow " + $Cow)
    Assert-OpenCow $Cow $menu
    [void](Show-LactationReport $menu)
    Write-LactLog ("report view cow " + $Cow + " graph=" + (Test-VisibleClass "PESGraphClass"))
    $menu = Find-CowMenuBar
    if (-not $menu) { throw "lactation screen closed before All selection" }
    [void](Select-AllLactations $menu)
    Write-LactLog ("selector all cow " + $Cow)
    $menu = $null
    $menuDeadline = (Get-Date).AddSeconds(4)
    while ((Get-Date) -lt $menuDeadline) {
        $menu = Find-CowMenuBar
        if ($menu) { break }
        Wait-BkGuard 250
    }
    if (-not $menu) { throw "lactation screen closed before copy" }
    if (-not (Test-LactationSelector $menu)) { throw "left the lactation screen before copy" }
    if (Test-VisibleClass "PESGraphClass") { throw "still on the lactation graph, not the report" }
    Assert-OpenCow $Cow $menu
    $bytes = Copy-LactationReport $menu
    $dlg = Close-KnownDialog
    if ($dlg -eq "closed") { throw "AfiFarm error dialog on cow $Cow" }
    $rows = $null
    if ($bytes) {
        try { $rows = Convert-DifRows $bytes } catch { $rows = $null; Write-LactLog ("copy retry cow " + $Cow + " " + $_.Exception.Message) }
    }
    if (-not $rows) {
        Wait-BkGuard 500
        $menu = Find-CowMenuBar
        if ($menu) { $bytes = Copy-LactationReport $menu }
        $dlg = Close-KnownDialog
        if ($dlg -eq "closed") { throw "AfiFarm error dialog on cow $Cow" }
        if ($bytes) {
            try { $rows = Convert-DifRows $bytes } catch { $rows = $null }
        }
    }
    if (-not $rows) {
        Send-RobotKeys "{ESC}"
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; Rows = 0; FirstDate = ""; LastDate = ""; File = ""; Status = "copy_failed"; Error = "report was not copied" }
    }
    $data = @($rows | Select-Object -Skip 2)
    $first = ""
    $last = ""
    if ($data.Count -gt 0) {
        $first = [string]$data[0][1]
        $last = [string]$data[$data.Count - 1][1]
    }
    if ($data.Count -lt 1 -or $first -notmatch '^\d{2}/\d{2}/\d{4}$') {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; Rows = $data.Count; FirstDate = $first; LastDate = $last; File = ""; Status = "empty"; Error = "no dated lactation rows" }
    }
    Save-LactationWorkbook $xlsx $rows $Cow
    return [pscustomobject]@{ Cow = $Cow; Group = $Group; Rows = $data.Count; FirstDate = $first; LastDate = $last; File = $xlsx; Status = "saved"; Error = "" }
}

try {
    Write-LactLog ("farm " + $farmId + " output " + $outDir)
    $bannerOk = $false
    try { $bannerOk = [bool](Show-BkBanner ("AfiFarm lactation " + $farmId) $outDir) } catch { $bannerOk = $false }
    if (-not $bannerOk) {
        Write-LactLog "banner could not be shown - refusing to touch AfiFarm"
        exit 20
    }
    Start-BkGuardHooks
    Start-BkWarning
    Enable-BkHumanGuard

    $script:MinimizedTerms = New-Object System.Collections.Generic.List[IntPtr]
    try {
        $afiPid = [uint32](Get-AfiProcess).Id
        $afiRect = New-Object AfiLact+RECT
        [void][AfiLact]::GetWindowRect((Get-AfiHwnd), [ref]$afiRect)
        $script:MinAfiPid = $afiPid
        $script:MinAfiRect = $afiRect
        $script:MinMyPid = [uint32]$PID
        $minCb = [AfiLact+EnumProc]{
            param($h, $l)
            if (-not [AfiLact]::IsWindowVisible($h)) { return $true }
            $wp = [uint32]0
            [void][AfiLact]::GetWindowThreadProcessId($h, [ref]$wp)
            if ($wp -eq $script:MinAfiPid -or $wp -eq $script:MinMyPid) { return $true }
            $c = New-Object System.Text.StringBuilder 64
            [void][AfiLact]::GetClassName($h, $c, 64)
            $cn = $c.ToString()
            if ($cn -in @("Progman", "Shell_TrayWnd", "WorkerW", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow")) { return $true }
            $t = New-Object System.Text.StringBuilder 128
            [void][AfiLact]::GetWindowText($h, $t, 128)
            $tt = $t.ToString()
            if ([string]::IsNullOrWhiteSpace($tt) -or $tt -like "*BakAI-II Robot*") { return $true }
            $r = New-Object AfiLact+RECT
            [void][AfiLact]::GetWindowRect($h, [ref]$r)
            $w = $r.R - $r.L; $ht = $r.B - $r.T
            if ($w -lt 150 -or $ht -lt 80) { return $true }
            $ar = $script:MinAfiRect
            if ($r.L -lt $ar.R -and $r.R -gt $ar.L -and $r.T -lt ($ar.T + 200) -and $r.B -gt $ar.T) {
                [void]$script:MinimizedTerms.Add($h)
                [void][AfiLact]::ShowWindow($h, 6)
            }
            return $true
        }
        [void][AfiLact]::EnumWindows($minCb, [IntPtr]::Zero)
    } catch {}
    foreach ($tp in @(Get-Process -Name WindowsTerminal, powershell, noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })) {
        $th = [IntPtr]$tp.MainWindowHandle
        if (-not $script:MinimizedTerms.Contains($th)) {
            [void]$script:MinimizedTerms.Add($th)
            [void][AfiLact]::ShowWindow($th, 6)
        }
    }
    if ($script:MinimizedTerms.Count -gt 0) { Wait-BkGuard 500 }

    $wanted = @()
    if ($CowList) {
        if (-not (Test-Path -LiteralPath $CowList)) { throw "cow list file not found: $CowList" }
        foreach ($line in (Get-Content -LiteralPath $CowList -Encoding UTF8)) {
            foreach ($part in ([string]$line -split "[,;\s]+")) {
                $n = $part.Trim()
                if ($n -match '^\d+$') { $wanted += $n }
            }
        }
    }
    if ($Cows.Count -gt 0) {
        foreach ($c in $Cows) {
            foreach ($part in ([string]$c -split ",")) {
                $n = $part.Trim()
                if ($n -match '^\d+$') { $wanted += $n }
            }
        }
    }
    if ($wanted.Count -gt 0) {
        $wanted = @($wanted | Select-Object -Unique)
    }

    [void](Close-KnownDialog)
    Close-AllAfiWindows
    if ($wanted.Count -gt 0) {
        $seed = [string]$wanted[0]
    } else {
        $seed = Get-AnimalFieldText
        if ($seed -notmatch '^\d+$') { $seed = "1522" }
    }
    if (-not (Open-Cow $seed)) { throw "could not open herd view with cow $seed" }

    if ($wanted.Count -eq 0) {
        Ensure-GroupTree
        $herd = Get-HerdCows
        $wanted = @($herd | ForEach-Object { $_.Cow } | Select-Object -Unique)
        Write-LactLog ("herd cows " + $wanted.Count)
    }
    if ($Limit -gt 0 -and $wanted.Count -gt $Limit) { $wanted = $wanted[0..($Limit - 1)] }
    Write-LactLog ("cows to export " + $wanted.Count)
    if ($ListOnly) {
        $wanted | ForEach-Object { Write-Output $_ }
        exit 0
    }

    $manifest = Join-Path $outDir "manifest.csv"
    $results = New-Object System.Collections.Generic.List[object]
    $groupMap = @{}
    if ($herd) {
        foreach ($row in @($herd)) {
            if ($row -and $row.Cow) { $groupMap[[string]$row.Cow] = [string]$row.Group }
        }
    }
    foreach ($cow in $wanted) {
        $group = ""
        if ($groupMap.ContainsKey($cow)) { $group = [string]$groupMap[$cow] }
        Write-LactLog ("export " + $cow)
        Set-BkBannerStage ("cow " + $cow)
        try {
            $res = Export-OneCow $cow $group
        } catch {
            if ($script:BkGuardStopping) { exit 9 }
            $res = [pscustomobject]@{ Cow = $cow; Group = $group; Rows = 0; FirstDate = ""; LastDate = ""; File = ""; Status = "error"; Error = $_.Exception.Message }
            Write-LactLog ("error " + $cow + " " + $_.Exception.Message)
            [void](Close-KnownDialog)
        }
        $results.Add($res)
        Write-LactLog ($res.Status + " " + $cow + " rows=" + $res.Rows + " " + $res.FirstDate + ".." + $res.LastDate)
        $results | Export-Csv -LiteralPath $manifest -NoTypeInformation -Encoding UTF8
    }
    $saved = @($results | Where-Object { $_.Status -eq "saved" }).Count
    Write-LactLog ("done saved=" + $saved + " of " + $results.Count)
    if ($saved -lt $results.Count) { exit 2 }
    exit 0
}
finally {
    try { Hide-BkBanner } catch {}
    if ($script:MinimizedTerms) {
        foreach ($th in $script:MinimizedTerms) {
            try { [void][AfiLact]::ShowWindow($th, 9) } catch {}
        }
    }
    if (Test-Path -LiteralPath $lockPath) { Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue }
}
