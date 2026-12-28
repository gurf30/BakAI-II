# Bakai2_AfimilkRumination.ps1
# AfiFarm heat-graph hourly export (read-only). Discovery is window-relative (Win32 + UIA + toolbar
# pixel bands) so different screen resolutions, DPI, and monitor layouts are tolerated. Avoids
# SendKeys for cow numbers (WM_SETTEXT / WM_CHAR). Does not click save, data entry, or herd actions.
# Params: -Cows, -CowList, -Limit, -SkipExisting, -ConfigPath
# Exit: 0 ok, 2 partial, 8 farm, 9 user, 10 lock, 20 banner

param(
    [string[]]$Cows = @(),
    [string]$CowList = "",
    [int]$Limit = 0,
    [switch]$SkipExisting,
    [string]$ConfigPath = "",
    [int]$SettleMs = 5000,
    [int]$GraphTimeoutSec = 22,
    [switch]$Diagnose
)

$ErrorActionPreference = "Stop"

if ([Threading.Thread]::CurrentThread.ApartmentState -ne "STA") {
    $argList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $MyInvocation.MyCommand.Path)
    if ($Cows.Count -gt 0) { $argList += @("-Cows", ($Cows -join ",")) }
    if ($CowList) { $argList += @("-CowList", $CowList) }
    if ($Limit -gt 0) { $argList += @("-Limit", "$Limit") }
    if ($SkipExisting) { $argList += "-SkipExisting" }
    if ($ConfigPath) { $argList += @("-ConfigPath", $ConfigPath) }
    if ($SettleMs -gt 0) { $argList += @("-SettleMs", "$SettleMs") }
    if ($GraphTimeoutSec -gt 0) { $argList += @("-GraphTimeoutSec", "$GraphTimeoutSec") }
    if ($Diagnose) { $argList += "-Diagnose" }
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

function Join-BkChars([int[]]$Codes) { return (-join ($Codes | ForEach-Object { [char]$_ })) }

$TxtCopyExcel = Join-BkChars 1492,1506,1514,1511,32,1500,1488,1511,1505,1500
$TxtCopyExcelShort = Join-BkChars 1500,1488,1511,1505,1500
$TxtMenuBar = "Menu Bar"
$TxtAfiFarmHeb = Join-BkChars 1488,1508,1497,1508,1488,1512,1501
$TxtOk = Join-BkChars 1488,1497,1513,1493,1512
$TxtClose = Join-BkChars 1505,1490,1493,1512
$TxtFindDlg = Join-BkChars 1502,1510,1488,32,1489,1506,1500,32,1495,1497,1497,1501
$TxtHeatGraphA = Join-BkChars 1490,1512,1507,32,1497,1497,1495,1493,1501
$TxtHeatGraphB = Join-BkChars 1490,1512,1507,32,1497,1495,1493,1501
$TxtLegend = Join-BkChars 1502,1511,1512,1488
$TxtSeriesHeat = Join-BkChars 1502,1491,1491,32,1497,1497,1495,1493,1501
$TxtSeriesRum = Join-BkChars 1495,1512,1497,1490,1492,32,1489,1492,1506,1500,1488,1514,32,1490,1512,1492
$TxtSeriesEat = Join-BkChars 1495,1512,1497,1490,1492,32,1489,1488,1499,1497,1500,1492
$TxtSeriesEvents = Join-BkChars 1488,1497,1512,1493,1506,1497,1501
$RequiredSeriesNames = @($TxtSeriesHeat, $TxtSeriesRum, $TxtSeriesEat)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$afiRumDef = @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class AfiRum {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint procId);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(int f, int x, int y, int d, int e);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, StringBuilder l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, string l);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr m);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuString(IntPtr m, int id, StringBuilder s, int n, int flag);
  [DllImport("user32.dll")] public static extern bool GetMenuItemRect(IntPtr h, IntPtr m, uint item, out RECT r);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, int flags, int extra);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  public struct RECT { public int L,T,R,B; }
}
"@
if (-not ('AfiRum' -as [type])) {
    try { Add-Type -TypeDefinition $afiRumDef } catch { Start-Sleep -Milliseconds 500; Add-Type -TypeDefinition $afiRumDef }
}

$logDir = Join-Path $script:BakaiLogDir "_robot_test"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$logPath = Join-Path $logDir ("afimilk_rumination_" + $stamp + ".log")
function Write-RumLog([string]$Message) {
    $line = (Get-Date -Format "HH:mm:ss") + " " + $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
    Write-Host $line
}

$outRoot = $script:BakaiAfimilkExport
if ([string]::IsNullOrWhiteSpace($outRoot)) { $outRoot = Join-Path $script:BakaiDataRoot "exports\afimilk" }
$runTag = Get-Date -Format "yyyyMMdd_HHmm"
$outDir = Join-Path $outRoot ("rumination_" + $farmId + "_" + $runTag)
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$hourZero = (Get-Date).Date.AddDays(-2)

$lockPath = Join-Path $script:BakaiDataRoot "config\afimilk_rumination.lock"
if (Test-Path -LiteralPath $lockPath) {
    $old = (Get-Content -LiteralPath $lockPath -ErrorAction SilentlyContinue | Select-Object -First 1)
    $oldPid = 0
    if ([string]$old -match '^(\d+)\b') { $oldPid = [int]$Matches[1] }
    if ($oldPid -gt 0 -and $oldPid -ne $PID -and (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
        Write-RumLog ("lock exists pid $oldPid")
        exit 10
    }
    Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
}
Set-Content -LiteralPath $lockPath -Value ($PID.ToString() + " " + $stamp) -Encoding ASCII

function Get-AfiWindowRect([IntPtr]$hwnd) {
    $r = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($hwnd, [ref]$r)
    return $r
}

function Get-AfiTargetScreen([IntPtr]$hwnd) {
    $r = Get-AfiWindowRect $hwnd
    $virt = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $visibleW = [Math]::Min($r.R, $virt.Right) - [Math]::Max($r.L, $virt.Left)
    $visibleH = [Math]::Min($r.B, $virt.Bottom) - [Math]::Max($r.T, $virt.Top)
    if ($visibleW -ge 80 -and $visibleH -ge 80) {
        try { return [System.Windows.Forms.Screen]::FromHandle($hwnd) } catch {}
    }
    return [System.Windows.Forms.Screen]::PrimaryScreen
}

function Test-AfiPlacementOk([IntPtr]$hwnd) {
    if ($hwnd -eq [IntPtr]::Zero) { return $false }
    if ([AfiRum]::IsIconic($hwnd)) { return $false }
    $r = Get-AfiWindowRect $hwnd
    $scr = Get-AfiTargetScreen $hwnd
    $b = $scr.Bounds
    $w = $r.R - $r.L
    $h = $r.B - $r.T
    if ($w -lt [Math]::Min(1100, $b.Width - 60)) { return $false }
    if ($h -lt [Math]::Min(700, $b.Height - 80)) { return $false }
    if ($r.L -lt ($b.Left - 20)) { return $false }
    if ($r.T -lt ($b.Top - 20)) { return $false }
    if ($r.R -gt ($b.Right + 20)) { return $false }
    if ($r.B -gt ($b.Bottom + 40)) { return $false }
    if (($r.T + 24) -lt $b.Top) { return $false }
    return $true
}

function Restore-AfiKnownPlacement {
    $hwnd = Get-AfiHwnd
    if (Test-AfiPlacementOk $hwnd) { return $hwnd }
    $before = Get-AfiWindowRect $hwnd
    Write-RumLog ("restore AfiFarm placement from " + $before.L + "," + $before.T + " " + ($before.R - $before.L) + "x" + ($before.B - $before.T) + " iconic=" + [AfiRum]::IsIconic($hwnd) + " zoomed=" + [AfiRum]::IsZoomed($hwnd))
    if ([AfiRum]::IsIconic($hwnd) -or [AfiRum]::IsZoomed($hwnd)) {
        [void][AfiRum]::ShowWindow($hwnd, 9)
        Wait-BkGuard 200
    }
    $scr = Get-AfiTargetScreen $hwnd
    $work = $scr.WorkingArea
    $x = $work.Left + 8
    $y = $work.Top + 8
    $w = [Math]::Max(1100, $work.Width - 16)
    $h = [Math]::Max(700, $work.Height - 16)
    [void][AfiRum]::SetWindowPos($hwnd, [IntPtr]::Zero, $x, $y, $w, $h, 0x0040)
    Wait-BkGuard 200
    [void][AfiRum]::ShowWindow($hwnd, 3)
    Wait-BkGuard 250
    if (-not (Test-AfiPlacementOk $hwnd)) {
        $scr = [System.Windows.Forms.Screen]::PrimaryScreen
        $work = $scr.WorkingArea
        [void][AfiRum]::ShowWindow($hwnd, 9)
        Wait-BkGuard 150
        [void][AfiRum]::SetWindowPos($hwnd, [IntPtr]::Zero, ($work.Left + 8), ($work.Top + 8), ([Math]::Max(1100, $work.Width - 16)), ([Math]::Max(700, $work.Height - 16)), 0x0040)
        Wait-BkGuard 200
        [void][AfiRum]::ShowWindow($hwnd, 3)
        Wait-BkGuard 250
    }
    $after = Get-AfiWindowRect $hwnd
    Write-RumLog ("AfiFarm placed " + $after.L + "," + $after.T + " " + ($after.R - $after.L) + "x" + ($after.B - $after.T) + " screen=" + $scr.DeviceName)
    return $hwnd
}

function Hide-CoveringWindows {
    foreach ($tp in @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 })) {
        $nm = [string]$tp.ProcessName
        $title = [string]$tp.MainWindowTitle
        $hide = $false
        if ($nm -match '^(WindowsTerminal|powershell|Cursor|Grok)$') { $hide = $true }
        if ($title -like '*Grok*' -or $title -like '*Cursor*') { $hide = $true }
        if (-not $hide) { continue }
        try { [void][AfiRum]::ShowWindow($tp.MainWindowHandle, 6) } catch {}
    }
}

function Focus-AfiHwnd([IntPtr]$hwnd) {
    if (-not (Test-AfiPlacementOk $hwnd)) { $hwnd = Restore-AfiKnownPlacement }
    $fg = [AfiRum]::GetForegroundWindow()
    $pa = [uint32]0; $pb = [uint32]0
    $tidFg = [AfiRum]::GetWindowThreadProcessId($fg, [ref]$pa)
    $tidT = [AfiRum]::GetWindowThreadProcessId($hwnd, [ref]$pb)
    $tidSelf = [AfiRum]::GetCurrentThreadId()
    [void][AfiRum]::AttachThreadInput($tidSelf, $tidFg, $true)
    [void][AfiRum]::AttachThreadInput($tidSelf, $tidT, $true)
    if ([AfiRum]::IsIconic($hwnd)) { [void][AfiRum]::ShowWindow($hwnd, 9) }
    if (-not (Test-AfiPlacementOk $hwnd)) { [void](Restore-AfiKnownPlacement) }
    elseif (-not [AfiRum]::IsZoomed($hwnd)) { [void][AfiRum]::ShowWindow($hwnd, 3) }
    [void][AfiRum]::SetForegroundWindow($hwnd)
    [void][AfiRum]::AttachThreadInput($tidSelf, $tidFg, $false)
    [void][AfiRum]::AttachThreadInput($tidSelf, $tidT, $false)
    Wait-BkGuard 200
}

function Click-At([int]$X, [int]$Y, [switch]$Right) {
    Test-BkHuman
    Mark-BkOwnInput -Milliseconds 220 -TargetX $X -TargetY $Y
    [void][AfiRum]::SetCursorPos($X, $Y)
    Wait-BkGuard 45
    Test-BkHuman
    $curPos = [System.Windows.Forms.Cursor]::Position
    if ([Math]::Abs($curPos.X - $X) -gt 12 -or [Math]::Abs($curPos.Y - $Y) -gt 12) {
        Stop-BkHuman ("mouse moved before click cursor=" + $curPos.X + "," + $curPos.Y + " expected=" + $X + "," + $Y)
    }
    if ($Right) {
        [AfiRum]::mouse_event(0x0008, 0, 0, 0, 0)
        [AfiRum]::mouse_event(0x0010, 0, 0, 0, 0)
    } else {
        [AfiRum]::mouse_event(0x0002, 0, 0, 0, 0)
        [AfiRum]::mouse_event(0x0004, 0, 0, 0, 0)
    }
}

function Get-AfiProcess {
    $p = Get-Process afifarm -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $p) { throw "AfiFarm is not open" }
    return $p
}

function Get-AfiHwnd {
    $wantPid = [uint32](Get-AfiProcess).Id
    $script:BestHwnd = [IntPtr]::Zero
    $script:BestArea = 0
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $wantPid) { return $true }
        $t = New-Object System.Text.StringBuilder 160
        [void][AfiRum]::GetWindowText($h, $t, 160)
        $title = $t.ToString()
        if ($title -notlike "*AfiFarm*" -and $title -notlike "*$TxtAfiFarmHeb*") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $area = ($r.R - $r.L) * ($r.B - $r.T)
        if ($area -gt $script:BestArea) { $script:BestArea = $area; $script:BestHwnd = $h }
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
    if ($script:BestHwnd -eq [IntPtr]::Zero) { throw "AfiFarm main window was not found" }
    return $script:BestHwnd
}

function Find-TopWindow([string]$ClassName) {
    $script:TopHit = [IntPtr]::Zero
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -eq $ClassName) { $script:TopHit = $h; return $false }
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
    return $script:TopHit
}

function Find-TopTitle([string]$TitlePart) {
    $wantPid = [uint32](Get-AfiProcess).Id
    $script:TopHit = [IntPtr]::Zero
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $wantPid) { return $true }
        $t = New-Object System.Text.StringBuilder 200
        [void][AfiRum]::GetWindowText($h, $t, 200)
        if ($t.ToString() -like ("*" + $TitlePart + "*")) { $script:TopHit = $h; return $false }
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
    return $script:TopHit
}

function Find-MainMenuBar {
    $hwnd = Get-AfiHwnd
    $mainRect = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($hwnd, [ref]$mainRect)
    $script:MainMenu = $null
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetWindowText($h, $t, 64)
        if ($t.ToString() -ne $TxtMenuBar) { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        # Same rule as Bakai2_AfimilkLactation: wide bar near the top of the main window.
        if (($r.R - $r.L) -gt 400 -and $r.T -lt ($mainRect.T + 80)) {
            $script:MainMenu = [pscustomobject]@{ L = $r.L; T = $r.T; W = ($r.R - $r.L); B = $r.B }
            return $false
        }
        return $true
    }
    [void][AfiRum]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    return $script:MainMenu
}

function Get-MenuPixelLabels($Menu) {
    $virt = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $scanL = [Math]::Max($Menu.L, $virt.Left)
    $scanR = [Math]::Min(($Menu.L + $Menu.W), $virt.Right)
    $scanT = [Math]::Max(($Menu.T + 3), $virt.Top)
    $scanW = [Math]::Max(40, $scanR - $scanL)
    $scanH = 18
    $bmp = New-Object System.Drawing.Bitmap $scanW, $scanH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($scanL, $scanT, 0, 0, $bmp.Size)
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
        $lw = [int]$m[1] - [int]$m[0]
        if ($lw -lt 10 -or $lw -gt 180) { continue }
        $labels.Add([pscustomobject]@{
                X = $scanL + [int](([int]$m[0] + [int]$m[1]) / 2)
                Y = $Menu.T + 9
            })
    }
    return $labels
}

function Get-MainMenuLabels($Menu) {
    # Proven lactation scan: first 700px of the main menu bar, dark text runs.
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
    $mainRect = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$mainRect)
    $minTop = $mainRect.T + 20
    $script:PopupRect = $null
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $wantPid) { return $true }
        $c = New-Object System.Text.StringBuilder 80
        [void][AfiRum]::GetClassName($h, $c, 80)
        if ($c.ToString() -notlike "Afx:*") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L; $ht = $r.B - $r.T
        if ($w -ge 80 -and $w -le 500 -and $ht -ge 50 -and $ht -le 360 -and $r.T -gt $minTop) {
            $script:PopupRect = $r
            return $false
        }
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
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
    $in = $false; $start = 0
    for ($y = 0; $y -le $bmp.Height; $y++) {
        $dark = 0
        if ($y -lt $bmp.Height) {
            for ($x = 8; $x -lt ($bmp.Width - 8); $x++) {
                $p = $bmp.GetPixel($x, $y)
                if ((($p.R + $p.G + $p.B) / 3) -lt 140) { $dark++ }
            }
        }
        if ($y -lt $bmp.Height -and $dark -ge 4) { if (-not $in) { $in = $true; $start = $y } }
        elseif ($in) { $in = $false; if (($y - $start) -ge 6) { $rows.Add([int](($start + $y - 1) / 2)) } }
    }
    $bmp.Dispose()
    if ($rows.Count -lt 2) { throw "Window menu rows were not found" }
    $closeRow = $rows[0]
    for ($i = 1; $i -lt $rows.Count; $i++) {
        if (([int]$rows[$i] - [int]$rows[$i - 1]) -gt 18) { $closeRow = $rows[$i - 1]; break }
        $closeRow = $rows[$i]
    }
    return @{ X = [int](($Popup.L + $Popup.R) / 2); Y = ($Popup.T + [int]$closeRow) }
}

function Close-AllAfiWindows {
    Hide-CoveringWindows
    [void](Restore-AfiKnownPlacement)
    Focus-AfiHwnd (Get-AfiHwnd)
    $popup = Find-AfiPopupMenu
    if (-not $popup) {
        $menu = Find-MainMenuBar
        if (-not $menu) { throw "main menu bar was not found" }
        $labels = @(Get-MainMenuLabels $menu)
        if ($labels.Count -lt 6) {
            Hide-CoveringWindows
            [void](Restore-AfiKnownPlacement)
            Wait-BkGuard 350
            Focus-AfiHwnd (Get-AfiHwnd)
            $menu = Find-MainMenuBar
            if ($menu) { $labels = @(Get-MainMenuLabels $menu) }
        }
        if ($labels.Count -lt 6) { throw "main menu labels were not found" }
        # Measured left to right on this AfiFarm menu: File, Edit, View, Tools, Window, Help.
        $windowItem = $labels[4]
        Write-RumLog ("open Window menu at " + $windowItem.X + "," + $windowItem.Y + " labels=" + $labels.Count)
        Click-At $windowItem.X $windowItem.Y
        $popupDeadline = (Get-Date).AddSeconds(2)
        while ((Get-Date) -lt $popupDeadline -and -not $popup) {
            Start-Sleep -Milliseconds 150
            Test-BkHuman
            $popup = Find-AfiPopupMenu
        }
        if (-not $popup) {
            Focus-AfiHwnd (Get-AfiHwnd)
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
    Write-RumLog ("close all at " + $pt.X + "," + $pt.Y)
    Click-At $pt.X $pt.Y
    Wait-BkGuard 800
    Write-RumLog "closed all AfiFarm windows"
}

function Close-AfiErrorDialog {
    $wantPid = [uint32](Get-AfiProcess).Id
    $script:CloseBtn = [IntPtr]::Zero
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $wantPid) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "#32770") { return $true }
        $script:DlgHwnd = $h
        $script:CloseBtn = [IntPtr]::Zero
        $inner = [AfiRum+EnumProc]{
            param($bh, $bl)
            if (-not [AfiRum]::IsWindowVisible($bh)) { return $true }
            $bc = New-Object System.Text.StringBuilder 64
            $bt = New-Object System.Text.StringBuilder 64
            [void][AfiRum]::GetClassName($bh, $bc, 64)
            [void][AfiRum]::GetWindowText($bh, $bt, 64)
            if ($bc.ToString() -eq "Button" -and $bt.ToString() -eq $TxtClose) { $script:CloseBtn = $bh; return $false }
            return $true
        }
        [void][AfiRum]::EnumChildWindows($h, $inner, [IntPtr]::Zero)
        if ($script:CloseBtn -ne [IntPtr]::Zero) { return $false }
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
    if ($script:CloseBtn -ne [IntPtr]::Zero) {
        [void][AfiRum]::SendMessage($script:CloseBtn, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
        Wait-BkGuard 500
        return "closed"
    }
    return ""
}

function Dismiss-AfiBlockingDialogs {
    Dismiss-AfiPopup
    [void](Close-AfiErrorDialog)
    $legend = Find-LegendWindow
    if ($legend -ne [IntPtr]::Zero) {
        [void][AfiRum]::SendMessage($legend, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Wait-BkGuard 300
        Write-RumLog "closed leftover legend window"
    }
    $findDlg = Find-TopTitle $TxtFindDlg
    if ($findDlg -eq [IntPtr]::Zero) { $findDlg = Find-TopTitle (Join-BkChars 1502,1510,1488) }
    if ($findDlg -ne [IntPtr]::Zero) {
        $txtCancel = Join-BkChars 1489,1497,1496,1493,1500
        if (-not (Click-UiaNamed $findDlg $txtCancel)) {
            [void][AfiRum]::SendMessage($findDlg, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        }
        Wait-BkGuard 400
        Write-RumLog "closed leftover find dialog"
    }
}

function Find-CowMenuBar {
    $mainRect = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$mainRect)
    $script:MenuHits = New-Object System.Collections.Generic.List[object]
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetWindowText($h, $t, 64)
        if ($t.ToString() -ne $TxtMenuBar) { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        if ($w -gt 400 -and $r.T -gt ($mainRect.T + [int](($mainRect.B - $mainRect.T) * 0.08))) {
            $script:MenuHits.Add([pscustomobject]@{ L = $r.L; T = $r.T; W = $w; B = $r.B })
        }
        return $true
    }
    [void][AfiRum]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    if ($script:MenuHits.Count -eq 0) { return $null }
    return ($script:MenuHits | Sort-Object T -Descending | Select-Object -First 1)
}

function Find-AnimalEdit {
    $mr = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$mr)
    $topBand = $mr.T + [int](($mr.B - $mr.T) * 0.10)
    $script:EditHit = [IntPtr]::Zero
    $script:EditRect = $null
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Edit") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        if ($w -ge 70 -and $w -le 220 -and $r.T -ge $mr.T -and $r.T -le $topBand) {
            $script:EditHit = $h
            $script:EditRect = $r
            return $false
        }
        return $true
    }
    [void][AfiRum]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    return $script:EditHit
}

function Get-AnimalFieldText {
    $edit = Find-AnimalEdit
    if ($edit -eq [IntPtr]::Zero) { return "" }
    $sb = New-Object System.Text.StringBuilder 32
    [void][AfiRum]::SendMessage($edit, 0x000D, [IntPtr]32, $sb)
    return ($sb.ToString() -replace '\D', '').Trim()
}

function Set-AnimalFieldText([string]$Cow) {
    $edit = Find-AnimalEdit
    if ($edit -eq [IntPtr]::Zero) { throw "animal search field was not found" }
    $cx = [int](($script:EditRect.L + $script:EditRect.R) / 2)
    $cy = [int](($script:EditRect.T + $script:EditRect.B) / 2)
    Click-At $cx $cy
    Wait-BkGuard 100
    [void][AfiRum]::SendMessage($edit, 0x000C, [IntPtr]::Zero, $Cow)
    Wait-BkGuard 150
    $typed = Get-AnimalFieldText
    if ($typed -ne $Cow) {
        foreach ($ch in $Cow.ToCharArray()) {
            [void][AfiRum]::SendMessage($edit, 0x0102, [IntPtr][int][char]$ch, [IntPtr]::Zero)
            Wait-BkGuard 30
        }
        $typed = Get-AnimalFieldText
    }
    if ($typed -ne $Cow) { throw "animal field shows '$typed' instead of $Cow" }
}

function Click-UiaNamed([IntPtr]$RootHwnd, [string]$Name, [int]$MinWidth = 8) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($RootHwnd)
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $hit = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    if (-not $hit) { return $false }
    $br = $hit.Current.BoundingRectangle
    if ([int]$br.Width -lt $MinWidth) { return $false }
    Click-At ([int]($br.X + $br.Width / 2)) ([int]($br.Y + $br.Height / 2))
    return $true
}

function Find-UiaByNames([IntPtr]$RootHwnd, [string[]]$Names) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($RootHwnd)
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($el in $all) {
        try {
            $n = [string]$el.Current.Name
            foreach ($want in $Names) {
                if ($n -eq $want -or ($n -and $n.Contains($want))) {
                    $br = $el.Current.BoundingRectangle
                    if ($br.Width -ge 8 -and $br.Height -ge 4) {
                        return $el
                    }
                }
            }
        } catch {}
    }
    return $null
}

function Click-DialogOkFallback([IntPtr]$DlgHwnd) {
    if ($DlgHwnd -eq [IntPtr]::Zero) { return $false }
    $script:OkBtnHwnd = [IntPtr]::Zero
    $cb = [AfiRum+EnumProc]{
        param($bh, $bl)
        if (-not [AfiRum]::IsWindowVisible($bh)) { return $true }
        $bc = New-Object System.Text.StringBuilder 64
        $bt = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($bh, $bc, 64)
        [void][AfiRum]::GetWindowText($bh, $bt, 64)
        $txt = $bt.ToString().Trim()
        if ($bc.ToString() -eq "Button" -and ($txt -eq $TxtOk -or $txt -eq "OK" -or [AfiRum]::GetDlgCtrlID($bh) -eq 1)) {
            $script:OkBtnHwnd = $bh
            return $false
        }
        return $true
    }
    [void][AfiRum]::EnumChildWindows($DlgHwnd, $cb, [IntPtr]::Zero)
    if ($script:OkBtnHwnd -ne [IntPtr]::Zero) {
        [void][AfiRum]::SendMessage($script:OkBtnHwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
        return $true
    }
    return $false
}

function Open-CowViaFind([string]$Cow) {
    Write-RumLog ("open cow " + $Cow)
    $hadCowOpenBefore = ((Find-CowMenuBar) -ne $null)
    $dlg = [IntPtr]::Zero
    $directOpened = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Test-BkHuman
        Dismiss-AfiBlockingDialogs
        Focus-AfiHwnd (Get-AfiHwnd)
        Set-AnimalFieldText $Cow
        $editW = [Math]::Max(1, $script:EditRect.R - $script:EditRect.L)
        $findX = $script:EditRect.R + [Math]::Min(64, [int]($editW * 0.45))
        $findY = [int](($script:EditRect.T + $script:EditRect.B) / 2)
        Click-At $findX $findY
        $pollEnd = (Get-Date).AddMilliseconds(2400)
        while ((Get-Date) -lt $pollEnd) {
            Wait-BkGuard 150
            $dlg = Find-TopTitle $TxtFindDlg
            if ($dlg -eq [IntPtr]::Zero) {
                $dlg = Find-TopTitle (Join-BkChars 1502,1510,1488)
            }
            if ($dlg -ne [IntPtr]::Zero) { break }
            if (-not $hadCowOpenBefore -and (Find-CowMenuBar) -ne $null) { $directOpened = $true; break }
        }
        if ($dlg -ne [IntPtr]::Zero -or $directOpened) { break }
        Write-RumLog ("find-animal dialog did not open (attempt " + $attempt + "/3) for cow " + $Cow)
        Wait-BkGuard 350
    }
    if ($directOpened) { return $true }
    if ($dlg -eq [IntPtr]::Zero) { throw "find-animal dialog did not open" }
    if (-not (Click-UiaNamed $dlg $TxtOk)) {
        if (-not (Click-DialogOkFallback $dlg)) {
            throw "find dialog OK button was not found"
        }
    }
    # Wait for the find dialog to close and for AfiFarm to switch/load the target cow
    $closeDeadline = (Get-Date).AddSeconds(3)
    while ((Get-Date) -lt $closeDeadline) {
        Wait-BkGuard 120
        $still = Find-TopTitle $TxtFindDlg
        if ($still -eq [IntPtr]::Zero) { $still = Find-TopTitle (Join-BkChars 1502,1510,1488) }
        if ($still -eq [IntPtr]::Zero) { break }
    }
    if ($hadCowOpenBefore) {
        # Give AfiFarm time to refresh the already-open heat graph for the new cow
        Wait-BkGuard 1500
    } else {
        Wait-BkGuard 1200
    }
    $deadline = (Get-Date).AddSeconds(6)
    while ((Get-Date) -lt $deadline) {
        if ((Find-CowMenuBar) -ne $null) { return $true }
        Wait-BkGuard 250
    }
    return $false
}

function Test-CowOpen([string]$Cow) {
    $field = Get-AnimalFieldText
    if ($field -eq $Cow) { return $true }
    $el = Find-UiaByNames (Get-AfiHwnd) @($Cow, (": " + $Cow))
    return ($null -ne $el)
}

function Test-HeatGraphName([string]$Name) {
    if ([string]::IsNullOrWhiteSpace($Name)) { return $false }
    if ($Name -eq $TxtHeatGraphA -or $Name -eq $TxtHeatGraphB) { return $true }
    if ($Name.Contains($TxtHeatGraphA) -or $Name.Contains($TxtHeatGraphB)) { return $true }
    $yy = Join-BkChars 1497,1497,1495,1493,1501
    $yh = Join-BkChars 1497,1495,1493,1501
    $graf = Join-BkChars 1490,1512,1507
    if ($Name.Contains($graf) -and ($Name.Contains($yy) -or $Name.Contains($yh))) { return $true }
    return $false
}

function Find-HeatDaysEditById {
    $hwnd = Get-AfiHwnd
    $script:DaysEdit = [IntPtr]::Zero
    $script:DaysRect = $null
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Edit") { return $true }
        $id = [AfiRum]::GetDlgCtrlID($h)
        if ($id -ne 52647) { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $script:DaysEdit = $h
        $script:DaysRect = $r
        return $false
    }
    [void][AfiRum]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    if ($script:DaysEdit -eq [IntPtr]::Zero) { return $null }
    return [pscustomobject]@{ Hwnd = $script:DaysEdit; Rect = $script:DaysRect }
}

function Write-AfiEditDump {
    $hwnd = Get-AfiHwnd
    $script:EditDump = New-Object System.Collections.Generic.List[string]
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Edit") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $id = [AfiRum]::GetDlgCtrlID($h)
        $sb = New-Object System.Text.StringBuilder 32
        [void][AfiRum]::SendMessage($h, 0x000D, [IntPtr]32, $sb)
        $script:EditDump.Add(("id=" + $id + " text='" + $sb.ToString() + "' " + $r.L + "," + $r.T + " " + ($r.R-$r.L) + "x" + ($r.B-$r.T)))
        return $true
    }
    [void][AfiRum]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    Write-RumLog ("edit dump count=" + $script:EditDump.Count + " " + ($script:EditDump -join " | "))
}

function Test-HeatGraphLook {
    $stats = Get-HeatGraphPaneStats
    Write-RumLog ("heat look white=" + $stats.White + " grey=" + $stats.Grey + " series=" + $stats.Series)
    return (($stats.White -ge 0.45) -and ($stats.Series -ge 0.004) -and ($stats.Grey -lt 0.40))
}

function Get-CowTabClickPoints($Menu) {
    $pts = New-Object System.Collections.Generic.List[object]
    $scanW = [Math]::Max(80, [int]$Menu.W)
    $scanH = [Math]::Max(14, [int]($Menu.B - $Menu.T))
    $bmp = New-Object System.Drawing.Bitmap $scanW, $scanH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen([int]$Menu.L, [int]$Menu.T, 0, 0, $bmp.Size)
    $g.Dispose()
    $runs = New-Object System.Collections.Generic.List[object]
    $runL = -1
    for ($x = 0; $x -le $bmp.Width; $x++) {
        $dark = 0
        if ($x -lt $bmp.Width) {
            for ($y = 1; $y -lt ($bmp.Height - 1); $y++) {
                $p = $bmp.GetPixel($x, $y)
                if ((($p.R + $p.G + $p.B) / 3) -lt 165) { $dark++ }
            }
        }
        if ($x -lt $bmp.Width -and $dark -ge 1) {
            if ($runL -lt 0) { $runL = $x }
        } elseif ($runL -ge 0) {
            $runs.Add(@([int]$runL, [int]($x - 1)))
            $runL = -1
        }
    }
    $bmp.Dispose()
    $merged = New-Object System.Collections.Generic.List[object]
    foreach ($run in $runs) {
        if ($merged.Count -eq 0) { $merged.Add(@([int]$run[0], [int]$run[1])); continue }
        $last = $merged[$merged.Count - 1]
        if (([int]$run[0] - [int]$last[1]) -le 3) { $last[1] = [int]$run[1] }
        else { $merged.Add(@([int]$run[0], [int]$run[1])) }
    }
    $midY = [int](($Menu.T + $Menu.B) / 2)
    foreach ($m in $merged) {
        $w = [int]$m[1] - [int]$m[0]
        if ($w -lt 12) { continue }
        if ($w -le 180) {
            $pts.Add([pscustomobject]@{ X = [int]($Menu.L + [int](($m[0] + $m[1]) / 2)); Y = $midY; W = $w })
            continue
        }
        for ($cx = [int]$m[0] + 24; $cx -le ([int]$m[1] - 12); $cx += 48) {
            $pts.Add([pscustomobject]@{ X = [int]($Menu.L + $cx); Y = $midY; W = 48 })
        }
    }
    return $pts
}

$script:OcrHebChecked = $false
$script:OcrHebAvailable = $false
$script:CachedHeatTabIdx = -1

function Find-HeatTabByOcr($Menu) {
    if ($script:OcrHebChecked -and -not $script:OcrHebAvailable) {
        return $null
    }
    try {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime -ErrorAction Stop
        [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
        [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime] | Out-Null
        [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime] | Out-Null
        [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
        [Windows.Storage.Streams.RandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime] | Out-Null
    } catch {
        if (-not $script:OcrHebChecked) {
            Write-RumLog ("ocr disabled: " + $_.Exception.Message)
            $script:OcrHebChecked = $true
            $script:OcrHebAvailable = $false
        }
        return $null
    }
    if (-not $script:OcrHebChecked) {
        $script:OcrHebChecked = $true
        $hebLang = $null
        try {
            $hebLang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like "he*" } | Select-Object -First 1
        } catch {}
        if (-not $hebLang) {
            $script:OcrHebAvailable = $false
            Write-RumLog "ocr skipped: no Hebrew Windows OCR language pack installed (using smart tab lookup)"
            return $null
        }
        $script:OcrHebAvailable = $true
    }
    $scanW = [Math]::Max(80, [int]$Menu.W)
    $scanH = [Math]::Max(16, [int]($Menu.B - $Menu.T + 6))
    $bmp = New-Object System.Drawing.Bitmap $scanW, $scanH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen([int]$Menu.L, [int]$Menu.T, 0, 0, $bmp.Size)
    $g.Dispose()
    $tmp = Join-Path $env:TEMP ("afi_heat_tab_" + $stamp + "_" + [guid]::NewGuid().ToString("N").Substring(0, 6) + ".png")
    $bmp.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    try {
        $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
            $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq "IAsyncOperation``1"
        } | Select-Object -First 1
        function Await-Ocr($Op, [Type]$ResultType) {
            $net = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Op))
            $net.Wait(-1) | Out-Null
            return $net.Result
        }
        $file = Await-Ocr ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
        $stream = Await-Ocr ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-Ocr ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $sbmp = Await-Ocr ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $lang = New-Object Windows.Globalization.Language "he"
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
        if (-not $engine) { Write-RumLog "ocr engine missing"; return $null }
        $result = Await-Ocr ($engine.RecognizeAsync($sbmp)) ([Windows.Media.Ocr.OcrResult])
        $stream.Dispose()
        $yy = Join-BkChars 1497,1497,1495,1493,1501
        $yh = Join-BkChars 1497,1495,1493,1501
        foreach ($line in $result.Lines) {
            foreach ($word in $line.Words) {
                $txt = [string]$word.Text
                if (-not (Test-HeatGraphName $txt) -and $txt -notlike "*$yh*" -and $txt -notlike "*$yy*") { continue }
                $r = $word.BoundingRect
                $cx = [int]($Menu.L + $r.X + ($r.Width / 2))
                $cy = [int]($Menu.T + $r.Y + ($r.Height / 2))
                Write-RumLog ("heat tab ocr '" + $txt + "' at " + $cx + "," + $cy)
                return [pscustomobject]@{ X = $cx; Y = $cy; Text = $txt }
            }
        }
    } catch {
        Write-RumLog ("ocr failed: " + $_.Exception.Message)
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
    return $null
}

function Click-HeatGraphTab {
    $hwnd = Get-AfiHwnd
    $menu = Find-CowMenuBar
    if (-not $menu) { throw "cow menu bar was not found" }
    Focus-AfiHwnd $hwnd
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($el in $all) {
        try {
            $n = [string]$el.Current.Name
            if (-not (Test-HeatGraphName $n)) { continue }
            $br = $el.Current.BoundingRectangle
            if ([int]$br.Height -lt 4 -or [int]$br.Width -lt 8) { continue }
            if ([int]$br.Y -lt ($menu.T - 8) -or [int]$br.Y -gt ($menu.T + 36)) { continue }
            $cx = [int]($br.X + $br.Width / 2)
            $cy = [int]($br.Y + $br.Height / 2)
            Click-At $cx $cy
            Write-RumLog ("heat tab uia click at " + $cx + "," + $cy + " name=" + $n)
            Wait-BkGuard 700
            if (Find-HeatDaysEdit (Find-CowMenuBar)) { return $true }
            [void](Test-HeatGraphLook)
        } catch {}
    }
    $ocrHit = Find-HeatTabByOcr $menu
    if ($ocrHit) {
        Click-At $ocrHit.X $ocrHit.Y
        Write-RumLog ("heat tab ocr click at " + $ocrHit.X + "," + $ocrHit.Y)
        Wait-BkGuard 800
        if (Find-HeatDaysEdit (Find-CowMenuBar)) { return $true }
        [void](Test-HeatGraphLook)
    }
    $tabs = @(Get-CowTabClickPoints $menu)
    $xs = @($tabs | ForEach-Object { $_.X }) -join ","
    Write-RumLog ("heat tab pixel candidates=" + $tabs.Count + " menu=" + $menu.L + "," + $menu.T + " " + $menu.W + "x" + ($menu.B - $menu.T) + " xs=" + $xs)

    # Smart order: try cached winning tab index first, then known AfiFarm heat-graph tab index 8, then remaining tabs
    $order = New-Object System.Collections.Generic.List[int]
    if ($script:CachedHeatTabIdx -ge 0 -and $script:CachedHeatTabIdx -lt $tabs.Count) {
        [void]$order.Add($script:CachedHeatTabIdx)
    }
    if ($tabs.Count -ge 9 -and -not $order.Contains(8)) {
        [void]$order.Add(8)
    }
    for ($ti = 0; $ti -lt $tabs.Count; $ti++) {
        if (-not $order.Contains($ti)) { [void]$order.Add($ti) }
    }

    foreach ($idx in $order) {
        $tab = $tabs[$idx]
        Click-At $tab.X $tab.Y
        Write-RumLog ("heat tab click idx=" + $idx + " at " + $tab.X + "," + $tab.Y)
        Wait-BkGuard 550
        if (Find-HeatDaysEdit (Find-CowMenuBar)) {
            $script:CachedHeatTabIdx = $idx
            return $true
        }
        [void](Test-HeatGraphLook)
        Dismiss-AfiPopup
    }
    $midY = [int](($menu.T + $menu.B) / 2)
    for ($x = [int]$menu.L + 18; $x -lt ([int]$menu.L + [int]$menu.W - 18); $x += 34) {
        Click-At $x $midY
        Wait-BkGuard 280
        if (Find-HeatDaysEdit (Find-CowMenuBar)) {
            Write-RumLog ("heat tab sweep click at " + $x + "," + $midY)
            return $true
        }
        Dismiss-AfiPopup
    }
    Write-RumLog "heat tab sweep did not find heat graph"
    Write-AfiEditDump
    return $false
}

function Open-HeatGraphScreen {
    $menu = Find-CowMenuBar
    if (-not $menu) { throw "cow menu bar was not found" }
    $daysEdit = Find-HeatDaysEditById
    if ($daysEdit) { return $daysEdit }
    [void](Click-HeatGraphTab)
    $deadline = (Get-Date).AddSeconds(12)
    while ((Get-Date) -lt $deadline) {
        $daysEdit = Find-HeatDaysEdit $menu
        if ($daysEdit) { return $daysEdit }
        if (Test-HeatGraphLook) {
            $daysEdit = Find-HeatDaysEdit $menu
            if ($daysEdit) { return $daysEdit }
        }
        Wait-BkGuard 350
    }
    [void](Click-HeatGraphTab)
    $deadline = (Get-Date).AddSeconds(8)
    while ((Get-Date) -lt $deadline) {
        $daysEdit = Find-HeatDaysEdit $menu
        if ($daysEdit) { return $daysEdit }
        Wait-BkGuard 350
    }
    Write-AfiEditDump
    return $null
}

function Find-HeatDaysEdit($Menu) {
    $byId = Find-HeatDaysEditById
    if ($byId) { return $byId }
    if (-not $Menu) { $Menu = Find-CowMenuBar }
    if (-not $Menu) { return $null }
    $hwnd = Get-AfiHwnd
    $script:DaysEdit = [IntPtr]::Zero
    $script:DaysRect = $null
    $bandTop = $Menu.T + 8
    $bandBot = $Menu.T + [int](($Menu.B - $Menu.T) + 56)
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Edit") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        if ($r.T -lt $bandTop -or $r.T -gt $bandBot -or $r.L -lt $Menu.L -or $w -lt 14 -or $w -gt 60) { return $true }
        $sb = New-Object System.Text.StringBuilder 8
        [void][AfiRum]::SendMessage($h, 0x000D, [IntPtr]8, $sb)
        $txt = $sb.ToString().Trim()
        if ($txt -notmatch '^\d{1,2}$') { return $true }
        $script:DaysEdit = $h
        $script:DaysRect = $r
        return $false
    }
    [void][AfiRum]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    if ($script:DaysEdit -eq [IntPtr]::Zero) { return $null }
    Write-RumLog ("heat days fallback edit at " + $script:DaysRect.L + "," + $script:DaysRect.T)
    return [pscustomobject]@{ Hwnd = $script:DaysEdit; Rect = $script:DaysRect }
}

function Get-HeatDaysText($DaysEdit) {
    if (-not $DaysEdit -or $DaysEdit.Hwnd -eq [IntPtr]::Zero) { return "" }
    $sb = New-Object System.Text.StringBuilder 8
    [void][AfiRum]::SendMessage($DaysEdit.Hwnd, 0x000D, [IntPtr]8, $sb)
    return $sb.ToString().Trim()
}

function Send-EditEnter([IntPtr]$EditHwnd) {
    [void][AfiRum]::SendMessage($EditHwnd, 0x0100, [IntPtr]0x0D, [IntPtr]::Zero)
    [void][AfiRum]::SendMessage($EditHwnd, 0x0102, [IntPtr]0x0D, [IntPtr]::Zero)
    [void][AfiRum]::SendMessage($EditHwnd, 0x0101, [IntPtr]0x0D, [IntPtr]::Zero)
}

function Find-DaysNudgeButtons($DaysRect) {
    $hwnd = Get-AfiHwnd
    $script:NudgeHits = New-Object System.Collections.Generic.List[object]
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        if ($c.ToString() -ne "Button") { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $w = $r.R - $r.L
        $ht = $r.B - $r.T
        if ($w -lt 10 -or $w -gt 42 -or $ht -lt 10 -or $ht -gt 32) { return $true }
        if ($r.T -lt ($DaysRect.T - 10) -or $r.T -gt ($DaysRect.B + 10)) { return $true }
        if ($r.L -lt ($DaysRect.R - 4) -or $r.L -gt ($DaysRect.R + 90)) { return $true }
        $script:NudgeHits.Add([pscustomobject]@{
                Hwnd = $h
                X = [int](($r.L + $r.R) / 2)
                Y = [int](($r.T + $r.B) / 2)
                L = $r.L
            })
        return $true
    }
    [void][AfiRum]::EnumChildWindows($hwnd, $cb, [IntPtr]::Zero)
    return @($script:NudgeHits | Sort-Object L)
}

function Set-HeatDays([int]$Days, $DaysEdit) {
    $wanted = [string]$Days
    for ($try = 0; $try -lt 4; $try++) {
        $menu = Find-CowMenuBar
        if ($menu) {
            $fresh = Find-HeatDaysEdit $menu
            if ($fresh) { $DaysEdit = $fresh }
        }
        $r = $DaysEdit.Rect
        Click-At ([int](($r.L + $r.R) / 2)) ([int](($r.T + $r.B) / 2))
        Wait-BkGuard 80
        [void][AfiRum]::SendMessage($DaysEdit.Hwnd, 0x000C, [IntPtr]::Zero, $wanted)
        Wait-BkGuard 80
        Send-EditEnter $DaysEdit.Hwnd
        Wait-BkGuard 250
        $shown = Get-HeatDaysText $DaysEdit
        if ($shown -eq $wanted) {
            $graphPt = Get-GraphCopyPoint
            Click-At $graphPt.X $graphPt.Y
            Wait-BkGuard 400
            $menu = Find-CowMenuBar
            if ($menu) {
                $fresh = Find-HeatDaysEdit $menu
                if ($fresh) { $DaysEdit = $fresh }
            }
            $shown = Get-HeatDaysText $DaysEdit
            if ($shown -eq $wanted) {
                Write-RumLog ("heat days set to " + $shown)
                return $DaysEdit
            }
        }
        $cur = 0
        [void][int]::TryParse((Get-HeatDaysText $DaysEdit), [ref]$cur)
        $nudges = @(Find-DaysNudgeButtons $DaysEdit.Rect)
        if ($nudges.Count -ge 1 -and $cur -ne $Days) {
            $btn = $nudges[0]
            if ($cur -gt $Days -and $nudges.Count -ge 2) { $btn = $nudges[$nudges.Count - 1] }
            elseif ($cur -lt $Days) { $btn = $nudges[0] }
            $guard = 0
            while ($cur -ne $Days -and $guard -lt 8) {
                Click-At $btn.X $btn.Y
                Wait-BkGuard 200
                $menu = Find-CowMenuBar
                if ($menu) {
                    $fresh = Find-HeatDaysEdit $menu
                    if ($fresh) { $DaysEdit = $fresh }
                }
                $next = 0
                [void][int]::TryParse((Get-HeatDaysText $DaysEdit), [ref]$next)
                if ($next -eq $cur) {
                    if ($nudges.Count -ge 2) {
                        $btn = $nudges[$nudges.Count - 1]
                        Click-At $btn.X $btn.Y
                        Wait-BkGuard 200
                        [void][int]::TryParse((Get-HeatDaysText $DaysEdit), [ref]$next)
                    }
                }
                if ($next -eq $cur) { break }
                $cur = $next
                $guard++
            }
        } else {
            $plusX = $DaysEdit.Rect.R + 16
            $minusX = $DaysEdit.Rect.R + 40
            $nudgeY = [int](($DaysEdit.Rect.T + $DaysEdit.Rect.B) / 2)
            $guard = 0
            while ($cur -ne $Days -and $guard -lt 8) {
                if ($cur -lt $Days) { Click-At $plusX $nudgeY } else { Click-At $minusX $nudgeY }
                Wait-BkGuard 200
                $menu = Find-CowMenuBar
                if ($menu) {
                    $fresh = Find-HeatDaysEdit $menu
                    if ($fresh) { $DaysEdit = $fresh }
                }
                $next = 0
                [void][int]::TryParse((Get-HeatDaysText $DaysEdit), [ref]$next)
                if ($next -eq $cur) {
                    if ($cur -lt $Days) { Click-At $minusX $nudgeY } else { Click-At $plusX $nudgeY }
                    Wait-BkGuard 200
                    [void][int]::TryParse((Get-HeatDaysText $DaysEdit), [ref]$next)
                }
                if ($next -eq $cur) { break }
                $cur = $next
                $guard++
            }
        }
        if ((Get-HeatDaysText $DaysEdit) -eq $wanted) {
            Write-RumLog ("heat days set to " + $wanted)
            return $DaysEdit
        }
        Write-RumLog ("heat days retry " + ($try + 1) + " shows '" + (Get-HeatDaysText $DaysEdit) + "'")
    }
    throw ("heat days field is not " + $Days + " (shows '" + (Get-HeatDaysText $DaysEdit) + "')")
}

function Get-HwndMonitorLabel([IntPtr]$Hwnd) {
    $r = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($Hwnd, [ref]$r)
    $cx = [int](($r.L + $r.R) / 2)
    $cy = [int](($r.T + $r.B) / 2)
    try {
        $scr = [System.Windows.Forms.Screen]::FromPoint((New-Object System.Drawing.Point $cx, $cy))
        return ($scr.DeviceName + " bounds=" + $scr.Bounds.X + "," + $scr.Bounds.Y + " " + $scr.Bounds.Width + "x" + $scr.Bounds.Height)
    } catch {
        return ("point=" + $cx + "," + $cy)
    }
}

function Write-LegendWindowLog([IntPtr]$LegendHwnd, [string]$Prefix) {
    $r = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($LegendHwnd, [ref]$r)
    $c = New-Object System.Text.StringBuilder 64
    [void][AfiRum]::GetClassName($LegendHwnd, $c, 64)
    $t = New-Object System.Text.StringBuilder 200
    [void][AfiRum]::GetWindowText($LegendHwnd, $t, 200)
    Write-RumLog ($Prefix + " hwnd=" + $LegendHwnd + " title='" + $t.ToString() + "' cls=" + $c.ToString() + " rect=" + $r.L + "," + $r.T + " " + ($r.R - $r.L) + "x" + ($r.B - $r.T) + " monitor=" + (Get-HwndMonitorLabel $LegendHwnd))
}

function Find-UiaLegendButton($DaysEdit) {
    $hwnd = Get-AfiHwnd
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
            [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($el in $all) {
            try {
                $n = [string]$el.Current.Name
                if (-not $n) { continue }
                if ($n -ne $TxtLegend -and -not $n.Contains($TxtLegend)) { continue }
                $br = $el.Current.BoundingRectangle
                if ($br.Width -lt 8 -or $br.Height -lt 4) { continue }
                if ([int]$br.X -ge $DaysEdit.Rect.L) { continue }
                if ([int]$br.Y -lt ($DaysEdit.Rect.T - 28) -or [int]$br.Y -gt ($DaysEdit.Rect.B + 28)) { continue }
                return [pscustomobject]@{
                    X = [int]($br.X + $br.Width / 2)
                    Y = [int]($br.Y + $br.Height / 2)
                    Source = "uia"
                    L = [int]$br.X
                    R = [int]($br.X + $br.Width)
                }
            } catch {}
        }
    } catch {
        Write-RumLog ("legend uia button search failed: " + $_.Exception.Message)
    }
    return $null
}

function Find-ChildLegendButton($DaysEdit) {
    $script:LegendBtnHit = $null
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $t = New-Object System.Text.StringBuilder 80
        [void][AfiRum]::GetWindowText($h, $t, 80)
        $label = $t.ToString()
        if (-not $label -or ($label -ne $TxtLegend -and -not $label.Contains($TxtLegend))) { return $true }
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        if ($r.R -le $r.L -or $r.B -le $r.T) { return $true }
        if ($r.L -ge $DaysEdit.Rect.L) { return $true }
        if ($r.T -lt ($DaysEdit.Rect.T - 28) -or $r.T -gt ($DaysEdit.Rect.B + 28)) { return $true }
        $script:LegendBtnHit = [pscustomobject]@{
            X = [int](($r.L + $r.R) / 2)
            Y = [int](($r.T + $r.B) / 2)
            Source = "child"
            L = $r.L
            R = $r.R
        }
        return $false
    }
    [void][AfiRum]::EnumChildWindows((Get-AfiHwnd), $cb, [IntPtr]::Zero)
    return $script:LegendBtnHit
}

function Get-LegendToolbarCandidates($DaysEdit) {
    $hwnd = Get-AfiHwnd
    $wr = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($hwnd, [ref]$wr)
    $winW = [Math]::Max(1, $wr.R - $wr.L)
    $graphMinL = $wr.L + [int]($winW * 0.22)
    $scanL = [Math]::Max($wr.L, $graphMinL)
    $scanR = [Math]::Max($scanL + 40, $DaysEdit.Rect.L - 6)
    $scanT = $DaysEdit.Rect.T - 2
    $scanW = [Math]::Max(40, $scanR - $scanL)
    $scanH = [Math]::Max(16, ($DaysEdit.Rect.B - $DaysEdit.Rect.T) + 6)
    $bmp = New-Object System.Drawing.Bitmap $scanW, $scanH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($scanL, $scanT, 0, 0, $bmp.Size)
    $g.Dispose()
    $runs = New-Object System.Collections.Generic.List[object]
    $runL = -1
    for ($x = 0; $x -le $bmp.Width; $x++) {
        $dark = 0
        if ($x -lt $bmp.Width) {
            for ($y = 0; $y -lt $bmp.Height; $y++) {
                $p = $bmp.GetPixel($x, $y)
                if ((($p.R + $p.G + $p.B) / 3) -lt 175) { $dark++ }
            }
        }
        if ($x -lt $bmp.Width -and $dark -ge 2) { if ($runL -lt 0) { $runL = $x } }
        elseif ($runL -ge 0) { $runs.Add(@([int]$runL, [int]($x - 1))); $runL = -1 }
    }
    $bmp.Dispose()
    $merged = New-Object System.Collections.Generic.List[object]
    foreach ($run in $runs) {
        if ($merged.Count -eq 0) { $merged.Add(@([int]$run[0], [int]$run[1])); continue }
        $last = $merged[$merged.Count - 1]
        if (([int]$run[0] - [int]$last[1]) -le 8) { $last[1] = [int]$run[1] }
        else { $merged.Add(@([int]$run[0], [int]$run[1])) }
    }
    $cands = New-Object System.Collections.Generic.List[object]
    foreach ($m in $merged) {
        $w = [int]$m[1] - [int]$m[0] + 1
        if ($w -lt 18 -or $w -gt 70) { continue }
        $left = $scanL + [int]$m[0]
        $right = $scanL + [int]$m[1]
        if ($left -lt $graphMinL) { continue }
        if ($right -gt ($DaysEdit.Rect.L - 8)) { continue }
        if (($DaysEdit.Rect.L - $right) -le 18) { continue }
        $cands.Add([pscustomobject]@{
                X = [int](($left + $right) / 2)
                Y = [int](($DaysEdit.Rect.T + $DaysEdit.Rect.B) / 2)
                Source = "pixel-leftmost"
                L = $left
                R = $right
                W = $w
            })
    }
    return @($cands | Sort-Object L)
}

function Find-LegendButtonPoint($DaysEdit) {
    $uia = Find-UiaLegendButton $DaysEdit
    if ($uia) {
        Write-RumLog ("legend button uia at " + $uia.X + "," + $uia.Y)
        return $uia
    }
    $child = Find-ChildLegendButton $DaysEdit
    if ($child) {
        Write-RumLog ("legend button child at " + $child.X + "," + $child.Y)
        return $child
    }
    $cands = @(Get-LegendToolbarCandidates $DaysEdit)
    foreach ($c in $cands) {
        Write-RumLog ("legend toolbar cand " + $c.L + "-" + $c.R + " w=" + $c.W + " mid=" + $c.X + "," + $c.Y)
    }
    if ($cands.Count -gt 0) {
        $best = $cands[0]
        Write-RumLog ("legend button leftmost toolbar label at " + $best.X + "," + $best.Y)
        return $best
    }
    Write-RumLog "legend button was not found on the heat toolbar"
    return $null
}

function Test-LegendHwnd([IntPtr]$h) {
    if ($h -eq [IntPtr]::Zero) { return $false }
    if (-not [AfiRum]::IsWindowVisible($h)) { return $false }
    $t = New-Object System.Text.StringBuilder 200
    [void][AfiRum]::GetWindowText($h, $t, 200)
    $title = $t.ToString()
    if ($title -like ("*" + $TxtLegend + "*")) { return $true }
    $r = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($h, [ref]$r)
    $w = $r.R - $r.L
    $ht = $r.B - $r.T
    if ($w -lt 80 -or $w -gt 420 -or $ht -lt 60 -or $ht -gt 280) { return $false }
    $script:LegendHasTree = $false
    $inner = [AfiRum+EnumProc]{
        param($ch, $cl)
        if (-not [AfiRum]::IsWindowVisible($ch)) { return $true }
        $cc = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($ch, $cc, 64)
        if ($cc.ToString() -ne "SysTreeView32") { return $true }
        $tr = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($ch, [ref]$tr)
        $tw = $tr.R - $tr.L
        $th = $tr.B - $tr.T
        if ($tw -ge 100 -and $tw -le 320 -and $th -ge 60 -and $th -le 240) {
            $script:LegendHasTree = $true
            return $false
        }
        return $true
    }
    [void][AfiRum]::EnumChildWindows($h, $inner, [IntPtr]::Zero)
    if ($script:LegendHasTree) { return $true }
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($h)
        foreach ($name in $RequiredSeriesNames) {
            $cond = New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::NameProperty, $name)
            $hit = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
            if ($hit) { return $true }
        }
    } catch {}
    return $false
}

function Find-LegendWindow {
    $wantPid = [uint32](Get-AfiProcess).Id
    $script:LegendWnd = [IntPtr]::Zero
    $script:LegendTops = New-Object System.Collections.ArrayList
    $script:LegendCands = New-Object System.Collections.ArrayList
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
        $procId = [uint32]0
        [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
        if ($procId -ne $wantPid) { return $true }
        [void]$script:LegendTops.Add($h)
        $t = New-Object System.Text.StringBuilder 200
        [void][AfiRum]::GetWindowText($h, $t, 200)
        $title = $t.ToString()
        if ($title -like ("*" + $TxtLegend + "*")) {
            $script:LegendWnd = $h
            return $false
        }
        [void]$script:LegendCands.Add($h)
        return $true
    }
    [void][AfiRum]::EnumWindows($cb, [IntPtr]::Zero)
    if ($script:LegendWnd -eq [IntPtr]::Zero) {
        $childCb = [AfiRum+EnumProc]{
            param($h, $l)
            if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
            $t = New-Object System.Text.StringBuilder 200
            [void][AfiRum]::GetWindowText($h, $t, 200)
            if ($t.ToString() -like ("*" + $TxtLegend + "*")) {
                $script:LegendWnd = $h
                return $false
            }
            return $true
        }
        foreach ($top in @($script:LegendTops)) {
            [void][AfiRum]::EnumChildWindows($top, $childCb, [IntPtr]::Zero)
            if ($script:LegendWnd -ne [IntPtr]::Zero) { break }
        }
    }
    if ($script:LegendWnd -eq [IntPtr]::Zero) {
        foreach ($cand in @($script:LegendCands)) {
            if (Test-LegendHwnd $cand) { $script:LegendWnd = $cand; break }
        }
    }
    return $script:LegendWnd
}

function Get-LegendItemElement($Root, [string]$Name) {
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Name)
    $hit = $Root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    if ($hit) { return $hit }
    $all = $Root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($el in $all) {
        try {
            $n = [string]$el.Current.Name
            if ($n -and ($n -eq $Name -or $n.Contains($Name))) { return $el }
        } catch {}
    }
    return $null
}

function Get-LegendChildDump([IntPtr]$LegendHwnd) {
    $script:LegendDump = New-Object System.Collections.ArrayList
    $cb = [AfiRum+EnumProc]{
        param($h, $l)
        $c = New-Object System.Text.StringBuilder 64
        [void][AfiRum]::GetClassName($h, $c, 64)
        $bt = New-Object System.Text.StringBuilder 120
        [void][AfiRum]::GetWindowText($h, $bt, 120)
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($h, [ref]$r)
        $chk = [int][AfiRum]::SendMessage($h, 0x00F0, [IntPtr]::Zero, [IntPtr]::Zero)
        [void]$script:LegendDump.Add([pscustomobject]@{
                Hwnd = $h
                Class = $c.ToString()
                Label = $bt.ToString()
                Check = $chk
                Visible = [AfiRum]::IsWindowVisible($h)
                L = $r.L; T = $r.T; R = $r.R; B = $r.B
                W = ($r.R - $r.L); H = ($r.B - $r.T)
            })
        return $true
    }
    [void][AfiRum]::EnumChildWindows($LegendHwnd, $cb, [IntPtr]::Zero)
    return @($script:LegendDump)
}

function Test-LegendBoxCheckedAt([int]$X, [int]$Y) {
    $bmp = New-Object System.Drawing.Bitmap 8, 8
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(($X - 4), ($Y - 4), 0, 0, $bmp.Size)
    $g.Dispose()
    $dark = 0
    $light = 0
    for ($yy = 1; $yy -le 6; $yy++) {
        for ($xx = 1; $xx -le 6; $xx++) {
            $p = $bmp.GetPixel($xx, $yy)
            $avg = ($p.R + $p.G + $p.B) / 3
            if ($avg -lt 120) { $dark++ }
            elseif ($avg -gt 210) { $light++ }
        }
    }
    $bmp.Dispose()
    return ($dark -ge 3 -and $light -le 28)
}

$script:LegendChangedInCheck = $false

function Set-LegendBoxCheckedAt([int]$X, [int]$Y, [string]$Name) {
    $before = Test-LegendBoxCheckedAt $X $Y
    if (-not $before) {
        $script:LegendChangedInCheck = $true
        Click-At $X $Y
        Wait-BkGuard 180
    }
    $after = Test-LegendBoxCheckedAt $X $Y
    Write-RumLog ("legend box '" + $Name + "' at " + $X + "," + $Y + " before=" + $before + " after=" + $after)
    return $after
}

function Enable-LegendCheckboxes([IntPtr]$LegendHwnd) {
    $script:LegendChangedInCheck = $false
    $enabled = 0
    try {
        $children = @(Get-LegendChildDump $LegendHwnd)
    } catch {
        Write-RumLog ("legend child dump failed: " + $_.Exception.Message)
        $children = @()
    }
    Write-RumLog ("legend children=" + $children.Count)
    foreach ($ch in $children) {
        Write-RumLog ("legend child cls=" + $ch.Class + " label='" + $ch.Label + "' chk=" + $ch.Check + " vis=" + $ch.Visible + " " + $ch.L + "," + $ch.T + " " + $ch.W + "x" + $ch.H)
    }
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($LegendHwnd)
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
            [System.Windows.Automation.Condition]::TrueCondition)
        Write-RumLog ("legend uia count=" + $all.Count)
        foreach ($el in $all) {
            try {
                $n = [string]$el.Current.Name
                $tp = ""
                try {
                    $tog = $el.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
                    if ($tog) { $tp = " toggle=" + $tog.Current.ToggleState }
                } catch {}
                if ($n -or $tp) {
                    Write-RumLog ("legend uia '" + $n + "' type=" + $el.Current.ControlType.ProgrammaticName + $tp)
                }
            } catch {}
        }
        foreach ($name in $RequiredSeriesNames) {
            $el = Get-LegendItemElement $root $name
            if (-not $el) { continue }
            try {
                $tp = $el.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
                if ($tp) {
                    if ($tp.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::On) {
                        $script:LegendChangedInCheck = $true
                        $tp.Toggle()
                        Wait-BkGuard 150
                    }
                    $enabled++
                    Write-RumLog ("legend UIA checked '" + $name + "'")
                }
            } catch {}
        }
    } catch {
        Write-RumLog ("legend uia dump failed: " + $_.Exception.Message)
    }

    $buttons = @($children | Where-Object { $_.Class -eq "Button" -and $_.Visible -and $_.W -ge 8 -and $_.H -ge 8 } | Sort-Object T, L)
    foreach ($btn in $buttons) {
        $label = [string]$btn.Label
        $isRequired = $false
        foreach ($name in $RequiredSeriesNames) {
            if ($label -and ($label -eq $name -or $label.Contains($name))) { $isRequired = $true; break }
        }
        if (-not $isRequired) { continue }
        $checked = [int][AfiRum]::SendMessage($btn.Hwnd, 0x00F0, [IntPtr]::Zero, [IntPtr]::Zero)
        if ($checked -eq 0) {
            $script:LegendChangedInCheck = $true
            [void][AfiRum]::SendMessage($btn.Hwnd, 0x00F1, [IntPtr]1, [IntPtr]::Zero)
            [void][AfiRum]::SendMessage($btn.Hwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
            Wait-BkGuard 150
            $checked = [int][AfiRum]::SendMessage($btn.Hwnd, 0x00F0, [IntPtr]::Zero, [IntPtr]::Zero)
        }
        Write-RumLog ("legend button '" + $label + "' chk=" + $checked)
        if ($checked -ne 0) { $enabled++ }
    }

    $rowButtons = @($buttons | Where-Object { $_.H -le 28 -and $_.W -ge 12 })
    if ($rowButtons.Count -ge 4) {
        $ordered = @($rowButtons | Sort-Object T)
        foreach ($idx in @(0, 2, 3)) {
            if ($idx -ge $ordered.Count) { continue }
            $btn = $ordered[$idx]
            $checked = [int][AfiRum]::SendMessage($btn.Hwnd, 0x00F0, [IntPtr]::Zero, [IntPtr]::Zero)
            if ($checked -eq 0) {
                [void][AfiRum]::SendMessage($btn.Hwnd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
                Wait-BkGuard 150
                Click-At ([int](($btn.L + $btn.R) / 2)) ([int](($btn.T + $btn.B) / 2))
                Wait-BkGuard 150
            }
            Write-RumLog ("legend row button idx=" + $idx + " chk=" + [int][AfiRum]::SendMessage($btn.Hwnd, 0x00F0, [IntPtr]::Zero, [IntPtr]::Zero))
        }
    }

    $tree = @($children | Where-Object { $_.Class -eq "SysTreeView32" -and $_.Visible } | Select-Object -First 1)
    if (-not $tree) {
        Write-RumLog "legend tree view was not found"
        return $enabled
    }
    $itemH = [int][AfiRum]::SendMessage($tree.Hwnd, 0x111C, [IntPtr]::Zero, [IntPtr]::Zero)
    if ($itemH -lt 14 -or $itemH -gt 36) { $itemH = 18 }
    $count = [int][AfiRum]::SendMessage($tree.Hwnd, 0x1105, [IntPtr]::Zero, [IntPtr]::Zero)
    Write-RumLog ("legend tree count=" + $count + " itemH=" + $itemH + " rect=" + $tree.L + "," + $tree.T + " " + $tree.W + "x" + $tree.H)
    if ($Diagnose) {
        try {
            $tbmp = New-Object System.Drawing.Bitmap ([Math]::Max(1, $tree.W)), ([Math]::Max(1, $tree.H))
            $tg = [System.Drawing.Graphics]::FromImage($tbmp)
            $tg.CopyFromScreen($tree.L, $tree.T, 0, 0, $tbmp.Size)
            $tg.Dispose()
            $tshot = Join-Path $logDir ("legend_tree_" + $stamp + ".png")
            $tbmp.Save($tshot, [System.Drawing.Imaging.ImageFormat]::Png)
            $tbmp.Dispose()
            Write-RumLog ("legend tree shot " + $tshot)
        } catch {
            Write-RumLog ("legend tree shot failed: " + $_.Exception.Message)
        }
    }
    $requiredRows = @(
        @{ Idx = 0; Name = $TxtSeriesHeat },
        @{ Idx = 2; Name = $TxtSeriesRum },
        @{ Idx = 3; Name = $TxtSeriesEat }
    )
    $pixelOk = 0
    foreach ($row in $requiredRows) {
        $cy = $tree.T + ($row.Idx * $itemH) + [int]($itemH / 2)
        $cx = $tree.L + 10
        $ok = Set-LegendBoxCheckedAt $cx $cy $row.Name
        if (-not $ok) {
            $script:LegendChangedInCheck = $true
            Click-At $cx $cy
            Wait-BkGuard 200
            $ok = Test-LegendBoxCheckedAt $cx $cy
            Write-RumLog ("legend box retry '" + $row.Name + "' after=" + $ok)
        }
        if ($ok) { $pixelOk++ }
    }
    $shotOk = 0
    try {
        $tbmp = New-Object System.Drawing.Bitmap ([Math]::Max(1, $tree.W)), ([Math]::Max(1, $tree.H))
        $tg = [System.Drawing.Graphics]::FromImage($tbmp)
        $tg.CopyFromScreen($tree.L, $tree.T, 0, 0, $tbmp.Size)
        $tg.Dispose()
        if ($Diagnose) {
            $tshot = Join-Path $logDir ("legend_tree_after_" + $stamp + ".png")
            $tbmp.Save($tshot, [System.Drawing.Imaging.ImageFormat]::Png)
            Write-RumLog ("legend tree after shot " + $tshot)
        }
        foreach ($row in $requiredRows) {
            $cy = ($row.Idx * $itemH) + [int]($itemH / 2)
            $cx = 10
            $dark = 0
            for ($yy = [Math]::Max(0, $cy - 4); $yy -le [Math]::Min($tbmp.Height - 1, $cy + 4); $yy++) {
                for ($xx = 6; $xx -le [Math]::Min($tbmp.Width - 1, 14); $xx++) {
                    $p = $tbmp.GetPixel($xx, $yy)
                    if ((($p.R + $p.G + $p.B) / 3) -lt 80) { $dark++ }
                }
            }
            $checked = ($dark -ge 3)
            Write-RumLog ("legend after-shot '" + $row.Name + "' dark=" + $dark + " checked=" + $checked)
            if ($checked) { $shotOk++ }
            elseif (-not $checked) {
                $script:LegendChangedInCheck = $true
                Click-At ($tree.L + 10) ($tree.T + $cy)
                Wait-BkGuard 200
            }
        }
        $tbmp.Dispose()
    } catch {
        Write-RumLog ("legend tree after shot failed: " + $_.Exception.Message)
    }
    if ($shotOk -lt 3) {
        try {
            $tbmp = New-Object System.Drawing.Bitmap ([Math]::Max(1, $tree.W)), ([Math]::Max(1, $tree.H))
            $tg = [System.Drawing.Graphics]::FromImage($tbmp)
            $tg.CopyFromScreen($tree.L, $tree.T, 0, 0, $tbmp.Size)
            $tg.Dispose()
            $shotOk = 0
            foreach ($row in $requiredRows) {
                $cy = ($row.Idx * $itemH) + [int]($itemH / 2)
                $dark = 0
                for ($yy = [Math]::Max(0, $cy - 4); $yy -le [Math]::Min($tbmp.Height - 1, $cy + 4); $yy++) {
                    for ($xx = 6; $xx -le [Math]::Min($tbmp.Width - 1, 14); $xx++) {
                        $p = $tbmp.GetPixel($xx, $yy)
                        if ((($p.R + $p.G + $p.B) / 3) -lt 80) { $dark++ }
                    }
                }
                if ($dark -ge 3) { $shotOk++ }
            }
            $tbmp.Dispose()
        } catch {}
    }
    Write-RumLog ("legend pixel required checked=" + $pixelOk + " after-shot=" + $shotOk)
    if ($shotOk -ge 3) { return 3 }
    return [Math]::Max($enabled, $shotOk)
}

function Close-LegendWindow([IntPtr]$LegendHwnd, $ButtonPoint) {
    if ($LegendHwnd -ne [IntPtr]::Zero -and [AfiRum]::IsWindowVisible($LegendHwnd)) {
        $r = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect($LegendHwnd, [ref]$r)
        Click-At ($r.R - 12) ($r.T + 10)
        Wait-BkGuard 300
    }
    if ((Find-LegendWindow) -ne [IntPtr]::Zero -and $ButtonPoint) {
        Click-At $ButtonPoint.X $ButtonPoint.Y
        Wait-BkGuard 300
    }
}

function Ensure-HeatLegendSeries {
    param($DaysEdit, [int]$MinSeries = 3)
    $legend = Find-LegendWindow
    $pt = Find-LegendButtonPoint $DaysEdit
    if (-not $pt) {
        Write-RumLog "legend button missing; cannot open legend"
        [void](Save-AfiShot ("rumination_nolegend_" + $stamp + ".png"))
        return 0
    }
    Write-RumLog ("legend click " + $pt.Source + " at " + $pt.X + "," + $pt.Y)
    if ($legend -eq [IntPtr]::Zero) {
        Click-At $pt.X $pt.Y
        Wait-BkGuard 800
        $legend = Find-LegendWindow
    }
    if ($legend -eq [IntPtr]::Zero) {
        $retryPts = New-Object System.Collections.Generic.List[object]
        $retryPts.Add($pt)
        foreach ($c in @(Get-LegendToolbarCandidates $DaysEdit)) { $retryPts.Add($c) }
        $tried = @{}
        foreach ($cand in $retryPts) {
            $legend = Find-LegendWindow
            if ($legend -ne [IntPtr]::Zero) { $pt = $cand; break }
            $key = ([string]$cand.X + "," + [string]$cand.Y)
            if ($tried.ContainsKey($key)) { continue }
            $tried[$key] = $true
            Write-RumLog ("legend retry " + $cand.Source + " at " + $cand.X + "," + $cand.Y)
            Click-At $cand.X $cand.Y
            Wait-BkGuard 700
            $legend = Find-LegendWindow
            if ($legend -ne [IntPtr]::Zero) {
                $pt = $cand
                break
            }
        }
    }
    if ($legend -eq [IntPtr]::Zero) {
        Write-RumLog "legend window did not open"
        $wantPid = [uint32](Get-AfiProcess).Id
        $script:LegendDumpTops = New-Object System.Collections.ArrayList
        $dumpCb = [AfiRum+EnumProc]{
            param($h, $l)
            if (-not [AfiRum]::IsWindowVisible($h)) { return $true }
            $procId = [uint32]0
            [void][AfiRum]::GetWindowThreadProcessId($h, [ref]$procId)
            if ($procId -ne $wantPid) { return $true }
            $tr = New-Object AfiRum+RECT
            [void][AfiRum]::GetWindowRect($h, [ref]$tr)
            $tt = New-Object System.Text.StringBuilder 120
            [void][AfiRum]::GetWindowText($h, $tt, 120)
            $tc = New-Object System.Text.StringBuilder 64
            [void][AfiRum]::GetClassName($h, $tc, 64)
            [void]$script:LegendDumpTops.Add(("top title='" + $tt.ToString() + "' cls=" + $tc.ToString() + " " + $tr.L + "," + $tr.T + " " + ($tr.R - $tr.L) + "x" + ($tr.B - $tr.T)))
            return $true
        }
        [void][AfiRum]::EnumWindows($dumpCb, [IntPtr]::Zero)
        foreach ($line in @($script:LegendDumpTops)) { Write-RumLog ("legend search " + $line) }
        [void](Save-AfiShot ("rumination_nolegend_" + $stamp + ".png"))
        return 0
    }
    Write-LegendWindowLog $legend "legend opened"
    $titleBuf = New-Object System.Text.StringBuilder 200
    [void][AfiRum]::GetWindowText($legend, $titleBuf, 200)
    if ($titleBuf.ToString() -notlike ("*" + $TxtLegend + "*") -and -not (Test-LegendHwnd $legend)) {
        Write-RumLog ("legend click did not open a window titled " + $TxtLegend)
        return 0
    }
    try {
        $afiRect = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$afiRect)
        [void][AfiRum]::SetWindowPos($legend, [IntPtr](-1), ($afiRect.L + 90), ($afiRect.T + 170), 0, 0, 0x0041)
        Wait-BkGuard 250
        Write-LegendWindowLog $legend "legend moved"
    } catch {
        Write-RumLog ("legend move failed: " + $_.Exception.Message)
    }
    $enabled = Enable-LegendCheckboxes $legend
    Close-LegendWindow $legend $pt
    Write-RumLog ("legend series enabled=" + $enabled)
    return $enabled
}

function Get-HeatGraphPaneStats {
    $hwnd = Get-AfiHwnd
    $wr = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($hwnd, [ref]$wr)
    $winW = [Math]::Max(1, $wr.R - $wr.L)
    $winH = [Math]::Max(1, $wr.B - $wr.T)
    $left = $wr.L + [int]($winW * 0.30)
    $top = $wr.T + [int]($winH * 0.24)
    $paneW = [Math]::Max(40, [int]($winW * 0.58))
    $paneH = [Math]::Max(40, [int]($winH * 0.56))
    $days = Find-HeatDaysEditById
    if ($days -and $days.Rect) {
        $left = [Math]::Max($wr.L + 8, [int]($days.Rect.L - [int]($winW * 0.52)))
        $top = [Math]::Max($wr.T + 8, [int]($days.Rect.B + 28))
        $paneW = [Math]::Max(40, [Math]::Min(($wr.R - 12 - $left), [int]($winW * 0.62)))
        $paneH = [Math]::Max(40, [Math]::Min(($wr.B - 36 - $top), [int]($winH * 0.62)))
    }
    $bmp = New-Object System.Drawing.Bitmap $paneW, $paneH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($left, $top, 0, 0, $bmp.Size)
    $g.Dispose()
    $stepX = [Math]::Max(4, [int]($paneW / 90))
    $stepY = [Math]::Max(4, [int]($paneH / 70))
    $n = 0; $white = 0; $grey = 0; $black = 0; $series = 0
    for ($y = 0; $y -lt $bmp.Height; $y += $stepY) {
        for ($x = 0; $x -lt $bmp.Width; $x += $stepX) {
            $p = $bmp.GetPixel($x, $y)
            $n++
            $mx = [Math]::Max($p.R, [Math]::Max($p.G, $p.B))
            $mn = [Math]::Min($p.R, [Math]::Min($p.G, $p.B))
            $avg = ($p.R + $p.G + $p.B) / 3
            if ($avg -lt 40) { $black++ }
            elseif ($mn -ge 248) { $white++ }
            elseif ((($mx - $mn) -le 14) -and $avg -ge 175 -and $avg -le 247) { $grey++ }
            elseif (($mx - $mn) -ge 28 -and $avg -ge 40 -and $avg -le 245) { $series++ }
        }
    }
    $bmp.Dispose()
    if ($n -lt 1) { $n = 1 }
    $whiteR = [Math]::Round($white / $n, 3)
    $greyR = [Math]::Round($grey / $n, 3)
    $blackR = [Math]::Round($black / $n, 3)
    $seriesR = [Math]::Round($series / $n, 3)
    $filled = ($whiteR -ge 0.28) -and ($greyR -lt 0.55) -and ($blackR -lt 0.35) -and ($seriesR -ge 0.004)
    return [pscustomobject]@{
        Filled = $filled
        White = $whiteR
        Grey = $greyR
        Black = $blackR
        Series = $seriesR
        Samples = $n
    }
}

function Get-HeatPlotInk {
    # Sample across the full white plot canvas (not just a narrow center box) so calm series near 0 are detected
    $hwnd = Get-AfiHwnd
    $wr = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect($hwnd, [ref]$wr)
    $winW = [Math]::Max(1, $wr.R - $wr.L)
    $winH = [Math]::Max(1, $wr.B - $wr.T)
    $left = $wr.L + [int]($winW * 0.34)
    $top = $wr.T + [int]($winH * 0.28)
    $paneW = [Math]::Max(120, [int]($winW * 0.56))
    $paneH = [Math]::Max(120, [int]($winH * 0.54))
    $bmp = New-Object System.Drawing.Bitmap $paneW, $paneH
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($left, $top, 0, 0, $bmp.Size)
    $g.Dispose()
    $stepX = 5
    $stepY = 5
    $n = 0
    $ink = 0
    for ($y = 0; $y -lt $bmp.Height; $y += $stepY) {
        for ($x = 0; $x -lt $bmp.Width; $x += $stepX) {
            $p = $bmp.GetPixel($x, $y)
            $n++
            $mx = [Math]::Max($p.R, [Math]::Max($p.G, $p.B))
            $mn = [Math]::Min($p.R, [Math]::Min($p.G, $p.B))
            $avg = ($p.R + $p.G + $p.B) / 3
            if (($mx - $mn) -ge 28 -and $avg -ge 40 -and $avg -le 245) { $ink++ }
        }
    }
    $bmp.Dispose()
    if ($n -lt 1) { $n = 1 }
    $inkR = [Math]::Round($ink / $n, 3)
    return [pscustomobject]@{ Ink = $inkR; Samples = $n; HasSeries = ($inkR -ge 0.004) }
}

function Get-DifShape([byte[]]$Bytes) {
    $vectors = -1
    $tuples = -1
    if (-not $Bytes) { return [pscustomobject]@{ Vectors = $vectors; Tuples = $tuples; HeaderOnly = $false } }
    $lines = [Text.Encoding]::GetEncoding(862).GetString($Bytes) -split "`r?`n"
    for ($i = 0; $i -lt ($lines.Count - 1); $i++) {
        if ($lines[$i].Trim() -eq "VECTORS" -and $lines[$i + 1] -like "0,*") {
            [void][int]::TryParse($lines[$i + 1].Substring(2), [ref]$vectors)
        }
        if ($lines[$i].Trim() -eq "TUPLES" -and $lines[$i + 1] -like "0,*") {
            [void][int]::TryParse($lines[$i + 1].Substring(2), [ref]$tuples)
        }
    }
    $headerOnly = $false
    if ($vectors -eq 1) { $headerOnly = $true }
    if ($tuples -ge 1 -and $tuples -le 4 -and $vectors -ge 1 -and $vectors -le 1) { $headerOnly = $true }
    return [pscustomobject]@{ Vectors = $vectors; Tuples = $tuples; HeaderOnly = $headerOnly }
}

function Get-RowCount($Rows) {
    if ($null -eq $Rows) { return 0 }
    if ($Rows -is [System.Collections.ICollection]) { return [int]$Rows.Count }
    return @($Rows).Count
}

function Test-DifHasRequiredSeries($Rows) {
    if ((Get-RowCount $Rows) -lt 1) { return $false }
    $headerText = (@($Rows[0]) -join ",")
    $missing = @($RequiredSeriesNames | Where-Object { $headerText -notlike ("*" + $_ + "*") })
    return ($missing.Count -eq 0 -and (@($Rows[0]).Count -ge 4))
}

function Refresh-EmptyHeatPlot($DaysEdit) {
    $ink = Get-HeatPlotInk
    Write-RumLog ("heat plot ink=" + $ink.Ink + " hasSeries=" + $ink.HasSeries)
    if (-not $ink.HasSeries -and $Diagnose) {
        [void](Save-AfiShot ("rumination_emptyplot_" + $stamp + ".png"))
    }
    return $DaysEdit
}

function Wait-HeatGraphReady {
    param(
        [int]$TimeoutSec = 0,
        [int]$MinSettleMs = 0
    )
    if ($TimeoutSec -le 0) { $TimeoutSec = $GraphTimeoutSec }
    if ($TimeoutSec -lt 12) { $TimeoutSec = 12 }
    if ($MinSettleMs -le 0) { $MinSettleMs = $SettleMs }
    if ($MinSettleMs -lt 2500) { $MinSettleMs = 2500 }
    Hide-CoveringWindows
    Focus-AfiHwnd (Get-AfiHwnd)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $filledSince = $null
    $lastStats = $null
    $loggedFill = $false
    while ((Get-Date) -lt $deadline) {
        $daysEdit = Find-HeatDaysEdit (Find-CowMenuBar)
        $stats = Get-HeatGraphPaneStats
        $lastStats = $stats
        $readyNow = ($null -ne $daysEdit) -and $stats.Filled
        if ($readyNow) {
            if (-not $filledSince) {
                $filledSince = Get-Date
                if (-not $loggedFill) {
                    Write-RumLog ("graph pane filled white=" + $stats.White + " grey=" + $stats.Grey + " black=" + $stats.Black + " series=" + $stats.Series)
                    $loggedFill = $true
                }
            }
            if (((Get-Date) - $filledSince).TotalMilliseconds -ge $MinSettleMs) {
                Write-RumLog ("graph ready after settle " + $MinSettleMs + "ms")
                return $daysEdit
            }
        } else {
            $filledSince = $null
        }
        Wait-BkGuard 400
    }
    $why = "timeout"
    if ($lastStats) {
        $why = ("timeout white=" + $lastStats.White + " grey=" + $lastStats.Grey + " black=" + $lastStats.Black + " series=" + $lastStats.Series + " filled=" + $lastStats.Filled)
    }
    Write-RumLog ("graph wait " + $why)
    [void](Save-AfiShot ("rumination_waitfail_" + $stamp + ".png"))
    return $null
}

function Get-GraphCopyPoint {
    $wr = New-Object AfiRum+RECT
    [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$wr)
    $w = $wr.R - $wr.L
    $h = $wr.B - $wr.T
    return @{
        X = [int](($wr.L + $wr.R) / 2 + ($w * 0.041))
        Y = [int](($wr.T + $wr.B) / 2 + ($h * 0.038))
    }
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
    Write-RumLog "clipboard clear busy (continuing)"
}

function Get-ClipboardDifBytes {
    for ($ci = 0; $ci -lt 4; $ci++) {
        try {
            $obj = [System.Windows.Forms.Clipboard]::GetDataObject()
            if (-not $obj) { return $null }
            if (-not $obj.GetDataPresent("DataInterchangeFormat")) { return $null }
            $data = $obj.GetData("DataInterchangeFormat")
            if ($data -is [System.IO.MemoryStream]) { return $data.ToArray() }
            if ($data -is [byte[]]) { return $data }
            return [Text.Encoding]::GetEncoding(862).GetBytes([string]$data)
        } catch {
            if ($ci -eq 3) {
                Write-RumLog ("clipboard busy during GetDataObject: " + $_.Exception.Message)
            }
            Wait-BkGuard 60
        }
    }
    return $null
}

function Save-AfiShot([string]$Name) {
    try {
        $wr = New-Object AfiRum+RECT
        [void][AfiRum]::GetWindowRect((Get-AfiHwnd), [ref]$wr)
        $w = [Math]::Max(1, $wr.R - $wr.L)
        $h = [Math]::Max(1, $wr.B - $wr.T)
        $bmp = New-Object System.Drawing.Bitmap $w, $h
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($wr.L, $wr.T, 0, 0, $bmp.Size)
        $path = Join-Path $logDir $Name
        $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
        $g.Dispose(); $bmp.Dispose()
        Write-RumLog ("shot " + $path)
        return $path
    } catch {
        Write-RumLog ("shot failed: " + $_.Exception.Message)
        return ""
    }
}

function Dismiss-AfiPopup {
    $popup = Find-TopWindow "#32768"
    if ($popup -eq [IntPtr]::Zero) { return }
    Mark-BkOwnInput 600
    [AfiRum]::keybd_event(0x1B, 0, 0, 0)
    [AfiRum]::keybd_event(0x1B, 0, 2, 0)
    Wait-BkGuard 200
}

function Copy-HeatGraphDif {
    Dismiss-AfiPopup
    Clear-ClipboardSafe
    $pt = Get-GraphCopyPoint
    Write-RumLog ("graph right-click at " + $pt.X + "," + $pt.Y)
    Click-At $pt.X $pt.Y -Right
    $popup = [IntPtr]::Zero
    $deadlineMenu = (Get-Date).AddSeconds(2)
    while ((Get-Date) -lt $deadlineMenu -and $popup -eq [IntPtr]::Zero) {
        Wait-BkGuard 120
        $popup = Find-TopWindow "#32768"
    }
    if ($popup -eq [IntPtr]::Zero) {
        Write-RumLog "graph context menu did not open"
        return $null
    }
    $hmenu = [AfiRum]::SendMessage($popup, 0x01E1, [IntPtr]::Zero, [IntPtr]::Zero)
    $count = [AfiRum]::GetMenuItemCount($hmenu)
    $copyIndex = -1
    $seen = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt $count; $i++) {
        $sb = New-Object System.Text.StringBuilder 128
        [void][AfiRum]::GetMenuString($hmenu, $i, $sb, 128, 0x400)
        $item = $sb.ToString()
        if ($item) { [void]$seen.Add($item) }
        if ($item -eq $TxtCopyExcel -or ($item -and $item.Contains($TxtCopyExcelShort))) { $copyIndex = $i; break }
    }
    if ($copyIndex -lt 0) {
        Write-RumLog ("copy item missing; menu=" + ($seen -join " | "))
        Dismiss-AfiPopup
        return $null
    }
    $ir = New-Object AfiRum+RECT
    [void][AfiRum]::GetMenuItemRect([IntPtr]::Zero, $hmenu, [uint32]$copyIndex, [ref]$ir)
    Click-At ([int](($ir.L + $ir.R) / 2)) ([int](($ir.T + $ir.B) / 2))
    Wait-BkGuard 140
    $deadline = (Get-Date).AddSeconds(8)
    while ((Get-Date) -lt $deadline) {
        $bytes = Get-ClipboardDifBytes
        if ($bytes -and $bytes.Length -gt 80) {
            $text = [Text.Encoding]::GetEncoding(862).GetString($bytes)
            if (($text -split "`r?`n") -contains "DATA") { return $bytes }
        }
        Wait-BkGuard 250
    }
    Write-RumLog "clipboard DIF was not received after copy click"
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
                if ($cur.Count -gt 0) { $rows.Add(@($cur.ToArray())); $cur.Clear() }
                break
            }
            $i++
            continue
        }
        if ($line -eq "1,0") { $i++; $cur.Add($lines[$i].Trim('"')); $i++; continue }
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
    return ,$rows
}

function Save-DifDebug([string]$Cow, [byte[]]$Bytes, $Rows) {
    try {
        $difPath = Join-Path $logDir ("rumination_dif_" + $Cow + "_" + $stamp + ".dif")
        if ($Bytes) { [System.IO.File]::WriteAllBytes($difPath, $Bytes) }
        $header = ""
        $rowCount = Get-RowCount $Rows
        if ($rowCount -gt 0) { $header = (@($Rows[0]) -join ",") }
        $preview = New-Object System.Collections.Generic.List[string]
        $maxPrev = [Math]::Min(4, $rowCount)
        for ($ri = 0; $ri -lt $maxPrev; $ri++) {
            [void]$preview.Add((@($Rows[$ri]) -join ","))
        }
        $shape = Get-DifShape $Bytes
        Write-RumLog ("dif debug cow=" + $Cow + " bytes=" + $(if ($Bytes) { $Bytes.Length } else { 0 }) + " vectors=" + $shape.Vectors + " tuples=" + $shape.Tuples + " headerOnly=" + $shape.HeaderOnly + " parsedRows=" + $rowCount + " header=" + $header + " preview=" + ($preview -join " || ") + " file=" + $difPath)
    } catch {
        Write-RumLog ("dif debug failed: " + $_.Exception.Message)
    }
}

function Save-RuminationCsv([string]$Path, [string]$Cow, $Rows, [datetime]$StartMidnight) {
    $header = @($Rows[0])
    $seriesCols = [Math]::Max(0, $header.Count - 1)
    $outLines = New-Object System.Collections.Generic.List[string]
    $outLines.Add(("cow,hour_index,hour_ts," + (($header | Select-Object -Skip 1) -join ",")))
    for ($ri = 1; $ri -lt $Rows.Count; $ri++) {
        $vals = @($Rows[$ri])
        if ($vals.Count -lt 2) { continue }
        $hour = 0
        if ($vals[0] -match '^\d+$') { $hour = [int]$vals[0] }
        $ts = $StartMidnight.AddHours($hour).ToString("yyyy-MM-dd HH:00")
        $tail = @()
        for ($ci = 1; $ci -lt $vals.Count; $ci++) { $tail += [string]$vals[$ci] }
        $outLines.Add(($Cow + "," + $hour + "," + $ts + "," + ($tail -join ",")))
    }
    [System.IO.File]::WriteAllLines($Path, $outLines, [System.Text.UTF8Encoding]::new($true))
    return $seriesCols
}

$script:LegendVerifiedInRun = $false
$script:LastSavedCow = ""
$script:LastSavedDifHash = ""

function Get-BytesSha256Hex([byte[]]$Bytes) {
    if (-not $Bytes -or $Bytes.Length -eq 0) { return "" }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($sha.ComputeHash($Bytes)) -replace '-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Export-OneCow([string]$Cow, [string]$Group) {
    $csvPath = Join-Path $outDir ($Cow + ".csv")
    if ($SkipExisting -and (Test-Path -LiteralPath $csvPath)) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 3; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = $csvPath; Status = "skipped_existing"; Error = "" }
    }
    if (-not (Open-CowViaFind $Cow)) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "not_opened"; Error = "cow card did not open" }
    }
    if (-not (Test-CowOpen $Cow)) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "not_opened"; Error = "cow verification failed" }
    }
    $alreadyOnHeatGraph = ($null -ne (Find-HeatDaysEditById))
    if ($alreadyOnHeatGraph) {
        Write-RumLog ("cow " + $Cow + " already on heat graph (reused open window)")
        $daysEdit = Find-HeatDaysEditById
    } else {
        $daysEdit = Open-HeatGraphScreen
    }
    if (-not $daysEdit) {
        $daysEdit = Wait-HeatGraphReady
    }
    if (-not $daysEdit) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "error"; Error = "heat graph screen was not found" }
    }
    # When reusing an already-open heat graph (Open-CowViaFind already settled 1.5s), 2.5s settle is sufficient
    # (protected by the SHA-256 stale-graph guard); fresh cow #1 uses full $SettleMs.
    $cowSettleMs = if ($alreadyOnHeatGraph) { [Math]::Min($SettleMs, 2500) } else { $SettleMs }
    $readyEdit = Wait-HeatGraphReady -MinSettleMs $cowSettleMs
    if (-not $readyEdit) {
        [void](Click-HeatGraphTab)
        $readyEdit = Wait-HeatGraphReady -MinSettleMs $SettleMs
    }
    if (-not $readyEdit) {
        [void](Save-AfiShot ("rumination_unfilled_" + $Cow + "_" + $stamp + ".png"))
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "error"; Error = "heat graph did not fill" }
    }
    $daysEdit = $readyEdit

    $needPostSettle = $false
    if ((Get-HeatDaysText $daysEdit) -ne "3") {
        $daysEdit = Set-HeatDays 3 $daysEdit
        $needPostSettle = $true
    } else {
        Write-RumLog "heat days already 3"
    }

    $seriesCount = 3
    if (-not $script:LegendVerifiedInRun) {
        $seriesCount = Ensure-HeatLegendSeries -DaysEdit $daysEdit -MinSeries 3
        if ($script:LegendChangedInCheck -or $seriesCount -lt 3) {
            $needPostSettle = $true
        } else {
            Write-RumLog "legend unchanged (all 3 already checked; skipping extra settle)"
        }
        if ($seriesCount -ge 3) {
            $script:LegendVerifiedInRun = $true
        }
    } else {
        Write-RumLog "legend already verified in this run (skipping)"
    }

    if ($needPostSettle) {
        $readyEdit = Wait-HeatGraphReady
        if ($readyEdit) { $daysEdit = $readyEdit }
        if (-not $readyEdit) {
            [void](Save-AfiShot ("rumination_unfilled_" + $Cow + "_" + $stamp + ".png"))
            return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "error"; Error = "heat graph did not fill after days/legend" }
        }
    }
    if ((Get-HeatDaysText $daysEdit) -ne "3") {
        $daysEdit = Set-HeatDays 3 $daysEdit
        $readyEdit = Wait-HeatGraphReady
        if ($readyEdit) { $daysEdit = $readyEdit }
    }
    if ((Get-HeatDaysText $daysEdit) -ne "3") {
        [void](Save-AfiShot ("rumination_days_" + $Cow + "_" + $stamp + ".png"))
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "error"; Error = "heat days field is not 3" }
    }
    if ($Diagnose) { [void](Save-AfiShot ("rumination_ready_" + $Cow + "_" + $stamp + ".png")) }
    $daysEdit = Refresh-EmptyHeatPlot $daysEdit
    if ($seriesCount -lt 3) {
        $seriesCount = Ensure-HeatLegendSeries -DaysEdit $daysEdit -MinSeries 3
        if ($seriesCount -ge 3) { $script:LegendVerifiedInRun = $true }
        $readyEdit = Wait-HeatGraphReady
        if ($readyEdit) { $daysEdit = $readyEdit }
    }
    $menu = Find-CowMenuBar
    Focus-AfiHwnd (Get-AfiHwnd)
    if ((Get-HeatDaysText $daysEdit) -ne "3") {
        $daysEdit = Set-HeatDays 3 $daysEdit
        $null = Wait-HeatGraphReady
    }
    if ($Diagnose) {
        $inkNow = Get-HeatPlotInk
        Write-RumLog ("heat plot ink before copy=" + $inkNow.Ink + " hasSeries=" + $inkNow.HasSeries)
        [void](Save-AfiShot ("rumination_afterlegend_" + $Cow + "_" + $stamp + ".png"))
    }
    $bytes = Copy-HeatGraphDif
    $copyTry = 0
    while (-not $bytes -and $copyTry -lt 3) {
        $copyTry++
        Write-RumLog ("graph copy retry " + $copyTry)
        $null = Wait-HeatGraphReady
        Focus-AfiHwnd (Get-AfiHwnd)
        $bytes = Copy-HeatGraphDif
    }
    # Stale-graph guard when reusing an open heat-graph window across consecutive cows:
    # if copied DIF is byte-identical to a DIFFERENT previous cow, wait and re-copy once.
    if ($bytes -and $script:LastSavedDifHash -and $script:LastSavedCow -and $Cow -ne $script:LastSavedCow) {
        $curHash = Get-BytesSha256Hex $bytes
        if ($curHash -eq $script:LastSavedDifHash) {
            Write-RumLog ("stale-graph guard: DIF matched previous cow " + $script:LastSavedCow + "; waiting 2.5s and re-copying for cow " + $Cow)
            Wait-BkGuard 2500
            Focus-AfiHwnd (Get-AfiHwnd)
            $retryBytes = Copy-HeatGraphDif
            if ($retryBytes) { $bytes = $retryBytes }
        }
    }
    if (-not $bytes) {
        [void](Save-AfiShot ("rumination_copyfail_" + $Cow + "_" + $stamp + ".png"))
        Dismiss-AfiPopup
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "copy_failed"; Error = "graph copy failed" }
    }
    $rows = Convert-DifRows $bytes
    Save-DifDebug $Cow $bytes $rows
    $shape = Get-DifShape $bytes
    $inkNow = Get-HeatPlotInk
    if ($shape.HeaderOnly -and -not $inkNow.HasSeries) {
        [void](Save-AfiShot ("rumination_nodata_" + $Cow + "_" + $stamp + ".png"))
        Write-RumLog ("no graph data cow=" + $Cow + " vectors=" + $shape.Vectors + " tuples=" + $shape.Tuples + " ink=" + $inkNow.Ink)
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "no_graph_data"; Error = "AfiFarm heat graph has no hourly series for this cow" }
    }
    if ($Diagnose) {
        $hasSeries = Test-DifHasRequiredSeries $rows
        $status = "diagnose_empty"
        if ($hasSeries -and $inkNow.HasSeries) { $status = "diagnose_has_series" }
        elseif ($shape.HeaderOnly) { $status = "no_graph_data" }
        Write-RumLog ("diagnose cow=" + $Cow + " status=" + $status + " vectors=" + $shape.Vectors + " tuples=" + $shape.Tuples + " ink=" + $inkNow.Ink)
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = [Math]::Max(0, @($rows[0]).Count - 1); Rows = [Math]::Max(0, (Get-RowCount $rows) - 1); FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = $status; Error = "" }
    }
    if ($rows.Count -lt 2) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "empty"; Error = "no hourly rows" }
    }
    $headerSeries = [Math]::Max(0, @($rows[0]).Count - 1)
    $headerText = (@($rows[0]) -join ",")
    $missingRequired = @($RequiredSeriesNames | Where-Object { $headerText -notlike ("*" + $_ + "*") })
    $dataRows = @($rows | Select-Object -Skip 1)
    $minRows = Get-ExpectedMinHourRows
    if ($headerSeries -lt 3 -or $missingRequired.Count -gt 0 -or $dataRows.Count -lt $minRows) {
        Write-RumLog ("export incomplete series=" + $headerSeries + " rows=" + $dataRows.Count + " minRows=" + $minRows + " header=" + $headerText + "; retry days/legend")
        $script:LegendVerifiedInRun = $false
        $daysEdit = Set-HeatDays 3 $daysEdit
        $seriesCount = Ensure-HeatLegendSeries -DaysEdit $daysEdit -MinSeries 3
        if ($seriesCount -ge 3) { $script:LegendVerifiedInRun = $true }
        $null = Wait-HeatGraphReady
        Focus-AfiHwnd (Get-AfiHwnd)
        $bytes = Copy-HeatGraphDif
        if ($bytes) {
            $rows = Convert-DifRows $bytes
            Save-DifDebug $Cow $bytes $rows
            $shape = Get-DifShape $bytes
            $inkNow = Get-HeatPlotInk
            if ($shape.HeaderOnly -and -not $inkNow.HasSeries) {
                [void](Save-AfiShot ("rumination_nodata_" + $Cow + "_" + $stamp + ".png"))
                return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "no_graph_data"; Error = "AfiFarm heat graph has no hourly series for this cow" }
            }
            $headerSeries = [Math]::Max(0, @($rows[0]).Count - 1)
            $headerText = (@($rows[0]) -join ",")
            $missingRequired = @($RequiredSeriesNames | Where-Object { $headerText -notlike ("*" + $_ + "*") })
            $dataRows = @($rows | Select-Object -Skip 1)
        }
    }
    $seriesCount = $headerSeries
    if ($seriesCount -lt 3 -or $missingRequired.Count -gt 0) {
        [void](Save-AfiShot ("rumination_series_" + $Cow + "_" + $stamp + ".png"))
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = $dataRows.Count; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "series_incomplete"; Error = "fewer than 3 required graph series" }
    }
    if ($dataRows.Count -lt $minRows) {
        [void](Save-AfiShot ("rumination_hours_" + $Cow + "_" + $stamp + ".png"))
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = $dataRows.Count; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "hours_incomplete"; Error = ("fewer than " + $minRows + " hourly rows for 3 days") }
    }
    $savedSeries = Save-RuminationCsv $csvPath $Cow $rows $hourZero
    $script:LastSavedCow = $Cow
    $script:LastSavedDifHash = Get-BytesSha256Hex $bytes
    $firstTs = ""
    $lastTs = ""
    if ($dataRows.Count -gt 0) {
        $h0 = [int]$dataRows[0][0]
        $h1 = [int]$dataRows[$dataRows.Count - 1][0]
        $firstTs = $hourZero.AddHours($h0).ToString("yyyy-MM-dd HH:00")
        $lastTs = $hourZero.AddHours($h1).ToString("yyyy-MM-dd HH:00")
    }
    if ($firstTs -ne $hourZero.ToString("yyyy-MM-dd HH:00")) {
        return [pscustomobject]@{ Cow = $Cow; Group = $Group; SeriesCount = $seriesCount; Rows = $dataRows.Count; FirstTimestamp = $firstTs; LastTimestamp = $lastTs; File = $csvPath; Status = "hours_incomplete"; Error = "hour 0 timestamp is not run date minus 2 days" }
    }
    return [pscustomobject]@{
        Cow = $Cow; Group = $Group; SeriesCount = $savedSeries; Rows = $dataRows.Count
        FirstTimestamp = $firstTs; LastTimestamp = $lastTs; File = $csvPath; Status = "saved"; Error = ""
    }
}

function Get-ExpectedMinHourRows {
    $elapsed = [int][Math]::Floor(((Get-Date) - $hourZero).TotalHours)
    $minRows = [Math]::Max(24, $elapsed - 5)
    if ((Get-Date).Hour -ge 12 -and $minRows -lt 60) { $minRows = 60 }
    return $minRows
}

try {
    Write-RumLog ("farm " + $farmId + " output " + $outDir + " hour0=" + $hourZero.ToString("yyyy-MM-dd HH:00") + " settleMs=" + $SettleMs + " graphTimeoutSec=" + $GraphTimeoutSec)
    if (-not (Show-BkBanner ("AfiFarm rumination " + $farmId) $outDir)) { exit 20 }
    Start-BkGuardHooks
    Start-BkWarning
    Hide-CoveringWindows
    [void](Restore-AfiKnownPlacement)
    Focus-AfiHwnd (Get-AfiHwnd)
    Hide-CoveringWindows
    Wait-BkGuard 400
    [void](Restore-AfiKnownPlacement)
    Focus-AfiHwnd (Get-AfiHwnd)

    $wanted = New-Object System.Collections.Generic.List[string]
    if ($CowList -and (Test-Path -LiteralPath $CowList)) {
        foreach ($line in (Get-Content -LiteralPath $CowList -Encoding UTF8)) {
            foreach ($part in ([string]$line -split "[,;\s]+")) {
                $n = $part.Trim()
                if ($n -match '^\d+$' -and -not $wanted.Contains($n)) { [void]$wanted.Add($n) }
            }
        }
    }
    foreach ($c in $Cows) {
        foreach ($part in ([string]$c -split "[,;\s]+")) {
            $n = $part.Trim()
            if ($n -match '^\d+$' -and -not $wanted.Contains($n)) { [void]$wanted.Add($n) }
        }
    }
    if ($wanted.Count -eq 0) { throw "no cows in -Cows or -CowList" }
    if ($Limit -gt 0 -and $wanted.Count -gt $Limit) { $wanted = $wanted.GetRange(0, $Limit) }
    Write-RumLog ("cows to export " + $wanted.Count)

    try {
        Dismiss-AfiBlockingDialogs
        Close-AllAfiWindows
    } catch {
        Write-RumLog ("close-all failed: " + $_.Exception.Message)
        Dismiss-AfiBlockingDialogs
        Close-AllAfiWindows
    }
    $manifest = Join-Path $outDir "manifest.csv"
    $results = New-Object System.Collections.Generic.List[object]
    $cowIdx = 0
    $txtCowLabel = Join-BkChars 1508,1512,1492
    foreach ($cow in $wanted) {
        $cowIdx++
        Write-RumLog ("export " + $cow)
        Set-BkBannerStage ($txtCowLabel + " " + $cow + " (" + $cowIdx + "/" + $wanted.Count + ")")
        try {
            $res = Export-OneCow $cow ""
            if ($res.Status -ne "saved" -and $res.Status -ne "no_graph_data" -and $res.Status -ne "skipped_existing") {
                Close-AllAfiWindows
            }
        } catch {
            if ($script:BkGuardStopping) { exit 9 }
            $errMsg = [string]$_.Exception.Message
            if ([string]::IsNullOrWhiteSpace($errMsg)) { $errMsg = [string]$_.Exception.GetType().FullName }
            $res = [pscustomobject]@{ Cow = $cow; Group = ""; SeriesCount = 0; Rows = 0; FirstTimestamp = ""; LastTimestamp = ""; File = ""; Status = "error"; Error = $errMsg }
            Write-RumLog ("error " + $cow + " " + $errMsg)
            [void](Close-AfiErrorDialog)
            Close-AllAfiWindows
        }
        $results.Add($res)
        Write-RumLog ($res.Status + " " + $cow + " series=" + $res.SeriesCount + " rows=" + $res.Rows + " " + $res.FirstTimestamp + ".." + $res.LastTimestamp)
        $results | Export-Csv -LiteralPath $manifest -NoTypeInformation -Encoding UTF8
        $manifestText = [System.IO.File]::ReadAllText($manifest)
        [System.IO.File]::WriteAllText($manifest, $manifestText, [System.Text.UTF8Encoding]::new($true))
        # Keep the cow window open between consecutive cows so the next cow opens directly on the heat graph
    }
    try { Close-AllAfiWindows } catch {}
    $saved = @($results | Where-Object { $_.Status -eq "saved" }).Count
    Write-RumLog ("done saved=" + $saved + " of " + $results.Count)
    if ($saved -lt $results.Count) { exit 2 }
    exit 0
}
finally {
    try { Hide-BkBanner } catch {}
    if (Test-Path -LiteralPath $lockPath) { Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue }
}