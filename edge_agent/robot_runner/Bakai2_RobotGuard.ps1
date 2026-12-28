# Bakai2_RobotGuard.ps1
# Shared run protection for a BakAI robot:
# banner before any UI action, 5 second warning, then keyboard or mouse stops the run.
# The robot's own injected keys and clicks do not count as a person.

$script:BkGuardArmed = $false
$script:BkGuardStopping = $false
$script:BkBanner = $null
$script:BkBannerStage = $null
$script:BkBannerTitle = $null
$script:BkBannerSubject = $null
$script:BkKbMark = Get-Date
$script:BkMouseMark = Get-Date
$script:BkMouseLimitPx = 16
$script:BkSelfUntil = [long]0

$script:BkGuardSubject = "AfiFarm Robot"
$__bkConfirmDlg = Join-Path $PSScriptRoot "Bakai2_ConfirmDialog.ps1"
if (Test-Path -LiteralPath $__bkConfirmDlg) { . $__bkConfirmDlg }

function Join-BkGuardChars([int[]]$Codes) {
    return (-join ($Codes | ForEach-Object { [char]$_ }))
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @"
using System.Windows.Forms;
public class BkGuardBannerForm : Form {
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { var cp = base.CreateParams; cp.ExStyle |= 0x08000000 | 0x00000008 | 0x00000020 | 0x00080000; return cp; }
  }
}
"@

if (-not ('BkGuardHook' -as [type])) {
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public class BkGuardHook {
  delegate IntPtr LowProc(int nCode, IntPtr wParam, IntPtr lParam);
  [StructLayout(LayoutKind.Sequential)]
  public struct KBDLLHOOKSTRUCT { public int vkCode; public int scanCode; public int flags; public int time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)]
  public struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int ptX; public int ptY; }
  [DllImport("user32.dll")] static extern IntPtr SetWindowsHookEx(int idHook, LowProc lpfn, IntPtr hMod, uint threadId);
  [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int n, IntPtr w, IntPtr l);
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);
  [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
  const int WH_KEYBOARD_LL = 13;
  static LowProc _proc;
  static IntPtr _hook = IntPtr.Zero;
  static Thread _thread;
  static long _lastTicks = 0;
  static int _lastVk = 0;
  static bool _lastInjected = false;
  public static void Start() {
    if (_thread != null) return;
    _proc = HookProc;
    _thread = new Thread(delegate() {
      _hook = SetWindowsHookEx(WH_KEYBOARD_LL, _proc, GetModuleHandle(null), 0);
      MSG msg;
      while (GetMessage(out msg, IntPtr.Zero, 0, 0) != 0) { }
    });
    _thread.IsBackground = true;
    _thread.Start();
    Thread.Sleep(150);
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam) {
    try {
      if (nCode >= 0) {
        int msg = wParam.ToInt32();
        if (msg == 0x0100 || msg == 0x0104) {
          KBDLLHOOKSTRUCT k = (KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(KBDLLHOOKSTRUCT));
          _lastTicks = DateTime.Now.Ticks;
          _lastVk = k.vkCode;
          _lastInjected = (k.flags & 0x10) != 0;
        }
      }
    } catch {}
    return CallNextHookEx(_hook, nCode, wParam, lParam);
  }
  public static bool Installed { get { return _hook != IntPtr.Zero; } }
  public static int LastVk { get { return _lastVk; } }
  public static long LastTicks { get { return _lastTicks; } }
  public static bool LastInjected { get { return _lastInjected; } }
}
"@
}

if (-not ('BkGuardMouse' -as [type])) {
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public class BkGuardMouse {
  delegate IntPtr LowProc(int nCode, IntPtr wParam, IntPtr lParam);
  [StructLayout(LayoutKind.Sequential)]
  public struct MSLLHOOKSTRUCT { public int x; public int y; public int mouseData; public int flags; public int time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)]
  public struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int ptX; public int ptY; }
  [DllImport("user32.dll")] static extern IntPtr SetWindowsHookEx(int idHook, LowProc lpfn, IntPtr hMod, uint threadId);
  [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int n, IntPtr w, IntPtr l);
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);
  [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
  const int WH_MOUSE_LL = 14;
  static LowProc _proc;
  static IntPtr _hook = IntPtr.Zero;
  static Thread _thread;
  static long _lastTicks = 0;
  static bool _lastInjected = false;
  static int _lastX = 0;
  static int _lastY = 0;
  static int _lastMsg = 0;
  public static void Start() {
    if (_thread != null) return;
    _proc = HookProc;
    _thread = new Thread(delegate() {
      _hook = SetWindowsHookEx(WH_MOUSE_LL, _proc, GetModuleHandle(null), 0);
      MSG msg;
      while (GetMessage(out msg, IntPtr.Zero, 0, 0) != 0) { }
    });
    _thread.IsBackground = true;
    _thread.Start();
    Thread.Sleep(150);
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam) {
    try {
      if (nCode >= 0) {
        int msg = wParam.ToInt32();
        if (msg == 0x0200 || msg == 0x0201 || msg == 0x0204 || msg == 0x0207 || msg == 0x020A) {
          MSLLHOOKSTRUCT m = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
          _lastTicks = DateTime.Now.Ticks;
          _lastInjected = (m.flags & 0x01) != 0;
          _lastX = m.x; _lastY = m.y; _lastMsg = msg;
        }
      }
    } catch {}
    return CallNextHookEx(_hook, nCode, wParam, lParam);
  }
  public static bool Installed { get { return _hook != IntPtr.Zero; } }
  public static long LastTicks { get { return _lastTicks; } }
  public static bool LastInjected { get { return _lastInjected; } }
  public static int LastX { get { return _lastX; } }
  public static int LastY { get { return _lastY; } }
  public static int LastMsg { get { return _lastMsg; } }
}
"@
}

function Write-BkGuardLog([string]$Message) {
    if (Get-Command Write-LactLog -ErrorAction SilentlyContinue) { Write-LactLog $Message }
    else { Write-Host $Message }
}

function Mark-BkOwnInput([int]$Milliseconds = 1200) {
    $script:BkSelfUntil = (Get-Date).AddMilliseconds($Milliseconds).Ticks
}

function Set-BkBannerTopMost {
    try {
        if ($script:BkBanner -and -not $script:BkBanner.IsDisposed) {
            $script:BkBanner.TopMost = $true
        }
    } catch {}
}

function Wait-BkGuard([int]$Milliseconds) {
    $end = (Get-Date).AddMilliseconds($Milliseconds)
    while ((Get-Date) -lt $end) {
        try { [System.Windows.Forms.Application]::DoEvents() } catch {}
        Test-BkHuman
        Start-Sleep -Milliseconds 50
    }
    Set-BkBannerTopMost
}

function Get-BkBannerScreen {
    try {
        $afi = Get-Process afifarm -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($afi -and $afi.MainWindowHandle -ne [IntPtr]::Zero) {
            return [System.Windows.Forms.Screen]::FromHandle($afi.MainWindowHandle)
        }
    } catch {}
    try {
        $noa = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($noa -and $noa.MainWindowHandle -ne [IntPtr]::Zero) {
            return [System.Windows.Forms.Screen]::FromHandle($noa.MainWindowHandle)
        }
    } catch {}
    return [System.Windows.Forms.Screen]::PrimaryScreen
}

function Show-BkBanner([string]$Subject, [string]$RangeText) {
  $script:BkGuardSubject = ($Subject + " | " + $RangeText)
  try {
    $title = Join-BkGuardChars 1512,1493,1489,1493,1496,32,1488,1508,1497,1502,1497,1500,1511,32,1508,1493,1506,1500,32,45,32,1488,1500,32,1514,1497,1490,1506,1493,32,1489,1506,1499,1489,1512,32,1493,1489,1502,1511,1500,1491,1514
    $scr = (Get-BkBannerScreen).Bounds
    $bandH = 42
    $f = New-Object BkGuardBannerForm
    $f.FormBorderStyle = 'None'
    $f.TopMost = $true
    $f.ShowInTaskbar = $false
    $f.StartPosition = 'Manual'
    $f.RightToLeft = 'Yes'
    $f.BackColor = [System.Drawing.Color]::FromArgb(200, 0, 0)
    $f.Width = $scr.Width
    $f.Height = $bandH
    $f.Left = $scr.Left
    $work = (Get-BkBannerScreen).WorkingArea
    $f.Top = $work.Bottom - $bandH

    $stepW = 56
    $lStep = New-Object System.Windows.Forms.Label
    $lStep.ForeColor = [System.Drawing.Color]::White
    $lStep.BackColor = [System.Drawing.Color]::Transparent
    $lStep.Font = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
    $lStep.AutoSize = $false
    $lStep.Width = $stepW
    $lStep.Height = $bandH
    $lStep.Left = 8
    $lStep.Top = 0
    $lStep.TextAlign = 'MiddleCenter'
    $lStep.Text = "5"

    $lTitle = New-Object System.Windows.Forms.Label
    $lTitle.ForeColor = [System.Drawing.Color]::White
    $lTitle.BackColor = [System.Drawing.Color]::Transparent
    $lTitle.Font = New-Object System.Drawing.Font('Segoe UI', 13, [System.Drawing.FontStyle]::Bold)
    $lTitle.AutoSize = $false
    $lTitle.Width = [Math]::Max(200, $scr.Width - $stepW - 16)
    $lTitle.Height = 22
    $lTitle.Left = $stepW
    $lTitle.Top = 1
    $lTitle.TextAlign = 'MiddleCenter'
    $lTitle.Text = $title

    $lSub = New-Object System.Windows.Forms.Label
    $lSub.ForeColor = [System.Drawing.Color]::White
    $lSub.BackColor = [System.Drawing.Color]::Transparent
    $lSub.Font = New-Object System.Drawing.Font('Segoe UI', 9)
    $lSub.AutoSize = $false
    $lSub.Width = [Math]::Max(200, $scr.Width - $stepW - 16)
    $lSub.Height = 18
    $lSub.Left = $stepW
    $lSub.Top = 22
    $lSub.TextAlign = 'MiddleCenter'
    $lSub.Text = ($Subject + "   |   " + $RangeText)

    $f.Controls.Add($lSub)
    $f.Controls.Add($lTitle)
    $f.Controls.Add($lStep)
    $f.Show()
    [System.Windows.Forms.Application]::DoEvents()
    $script:BkBanner = $f
    $script:BkBannerStage = $lStep
    $script:BkBannerTitle = $lTitle
    $script:BkBannerSubject = $lSub
    Write-BkGuardLog ("banner shown: " + $Subject + " screen=" + $scr.Left + "," + $scr.Top + " " + $scr.Width + "x" + $bandH)
    return $true
  } catch {
    Write-BkGuardLog ("banner failed: " + $_.Exception.Message)
    return $false
  }
}

function Set-BkBannerStage([string]$Text) {
    if (-not $script:BkBannerStage) { return }
    $script:BkBannerStage.Text = $Text
    try { [System.Windows.Forms.Application]::DoEvents() } catch {}
}

function Hide-BkBanner {
    try {
        if ($script:BkBanner -and -not $script:BkBanner.IsDisposed) {
            $script:BkBanner.Close()
            $script:BkBanner.Dispose()
        }
    } catch {}
    $script:BkBanner = $null
    $script:BkBannerStage = $null
    try { [System.Windows.Forms.Application]::DoEvents() } catch {}
}

function Start-BkGuardHooks {
    try { [BkGuardHook]::Start() } catch { Write-BkGuardLog ("keyboard hook failed: " + $_.Exception.Message) }
    try { [BkGuardMouse]::Start() } catch { Write-BkGuardLog ("mouse hook failed: " + $_.Exception.Message) }
    if (-not [BkGuardHook]::Installed) { throw "keyboard hook was not installed" }
    if (-not [BkGuardMouse]::Installed) { throw "mouse hook was not installed" }
    Write-BkGuardLog "keyboard and mouse hooks installed"
}

function Start-BkWarning {
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject $script:BkGuardSubject -WaitSeconds 10 -ApproveGraceSeconds 2)) {
            Write-BkGuardLog "STOPPED: postponed or user active during 10s pre-run dialog"
            Hide-BkBanner
            exit 9
        }
    } else {
        for ($i = 5; $i -ge 1; $i--) {
            Set-BkBannerStage ([string]$i)
            Wait-BkGuard 1000
        }
    }
    Enable-BkHumanGuard
    Set-BkBannerStage (Join-BkGuardChars 1502,1514,1495,1497,1500,32,1506,1489,1493,1491,1492)
}

function Enable-BkHumanGuard {
    if ($script:BkGuardArmed) { return }
    $script:BkKbMark = Get-Date
    $script:BkMouseMark = Get-Date
    $script:BkLastMouse = [System.Windows.Forms.Cursor]::Position
    $script:BkGuardArmed = $true
    Write-BkGuardLog "human guard armed - keyboard or mouse stops the run"
}

function Stop-BkHuman([string]$Reason) {
    if ($script:BkGuardStopping) { exit 9 }
    $script:BkGuardStopping = $true
    Write-BkGuardLog ("STOPPED: " + $Reason)
    Hide-BkBanner
    exit 9
}

function Test-BkHuman {
    if ($script:BkGuardStopping) { return }
    if (-not $script:BkGuardArmed) { return }
    if ([BkGuardMouse]::Installed) {
        $ev = [BkGuardMouse]::LastTicks
        $mine = [BkGuardMouse]::LastInjected -or ($ev -le $script:BkSelfUntil)
        if (($ev -gt $script:BkMouseMark.Ticks) -and -not $mine) {
            $btn = [BkGuardMouse]::LastMsg
            $dx = [Math]::Abs([BkGuardMouse]::LastX - $script:BkLastMouse.X)
            $dy = [Math]::Abs([BkGuardMouse]::LastY - $script:BkLastMouse.Y)
            $moved = [Math]::Max($dx, $dy) -ge $script:BkMouseLimitPx
            $clicked = ($btn -eq 0x0201 -or $btn -eq 0x0204 -or $btn -eq 0x0207)
            if ($moved -or $clicked) { Stop-BkHuman ("mouse x=" + [BkGuardMouse]::LastX + " y=" + [BkGuardMouse]::LastY) }
        }
        if ($ev -gt $script:BkMouseMark.Ticks) { $script:BkMouseMark = Get-Date }
    }
    $script:BkLastMouse = [System.Windows.Forms.Cursor]::Position
    if ([BkGuardHook]::Installed) {
        $kev = [BkGuardHook]::LastTicks
        $keyMine = [BkGuardHook]::LastInjected -or ($kev -le $script:BkSelfUntil)
        if (($kev -gt $script:BkKbMark.Ticks) -and -not $keyMine) {
            Stop-BkHuman ("keyboard vk=0x" + ("{0:X2}" -f [BkGuardHook]::LastVk))
        }
        if ($kev -gt $script:BkKbMark.Ticks) { $script:BkKbMark = Get-Date }
    }
}
