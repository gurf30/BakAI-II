# Bakai2_RobotGuard.ps1
# Shared run protection for BakAI-II AfiFarm UI robots:
# - Full-width prominent red protective banner across ALL monitors (matching NOA_RobotCore standard),
#   click-through & non-activating, using WDA_EXCLUDEFROMCAPTURE so CopyFromScreen pixel scans
#   never see the red banner (with safe bottom-dock fallback on legacy Windows).
# - 10-second pre-run approval dialog (Bakai2_ConfirmDialog.ps1) with live banner pump.
# - Instant-stop low-level keyboard & mouse hooks:
#   * ANY physical (non-injected) keypress stops immediately (never masked by Mark-BkOwnInput).
#   * ANY physical (non-injected) mouse button click or wheel stops immediately (never masked).
#   * ANY physical mouse move away from the robot's expected target stops immediately.

$script:BkGuardArmed = $false
$script:BkGuardArmTicks = [long]0
$script:BkGuardStopping = $false
$script:BkBanner = $null
$script:BkBannerStage = $null
$script:BkBannerTitle = $null
$script:BkBannerSubject = $null
$script:BkBannerMirrors = @()
$script:BkBannerMirrorStages = @()
$script:BkBannerStart = Get-Date
$script:BkBannerLastStageText = ""
$script:BkBannerLastRefresh = [DateTime]::MinValue
$script:BkMouseLimitPx = 12
$script:BkSelfUntil = [long]0

$script:BkGuardSubject = "AfiFarm Robot"
$__bkConfirmDlg = Join-Path $PSScriptRoot "Bakai2_ConfirmDialog.ps1"
if (Test-Path -LiteralPath $__bkConfirmDlg) { . $__bkConfirmDlg }

function Join-BkGuardChars([int[]]$Codes) {
    return (-join ($Codes | ForEach-Object { [char]$_ }))
}

$script:BkTxtTitle   = Join-BkGuardChars @(0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05D0,0x05E4,0x05D9,0x05DE,0x05D9,0x05DC,0x05E7,0x0020,0x05E4,0x05D5,0x05E2,0x05DC,0x0020,0x002D,0x0020,0x05D0,0x05DC,0x0020,0x05EA,0x05D9,0x05D2,0x05E2,0x05D5,0x0020,0x05D1,0x05E2,0x05DB,0x05D1,0x05E8,0x0020,0x05D5,0x05D1,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA)
$script:BkTxtWaiting = Join-BkGuardChars @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05D0,0x05D9,0x05E9,0x05D5,0x05E8,0x0020,0x05D4,0x05E4,0x05E2,0x05DC,0x05D4,0x0020,0x0028,0x0031,0x0030,0x0020,0x05E9,0x05E0,0x05F3,0x0029,0x002E,0x002E,0x002E)
$script:BkTxtStart   = Join-BkGuardChars @(0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05E2,0x05D1,0x05D5,0x05D3,0x05D4,0x0020,0x002D,0x0020,0x05E0,0x05D2,0x05D9,0x05E2,0x05D4,0x0020,0x05D1,0x05E2,0x05DB,0x05D1,0x05E8,0x002F,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA,0x0020,0x05E2,0x05D5,0x05E6,0x05E8,0x05EA,0x0020,0x05DE,0x05D9,0x05D3)
$script:BkTxtPassed  = Join-BkGuardChars @(0x05E2,0x05D1,0x05E8,0x05D5)
$script:BkTxtSec     = Join-BkGuardChars @(0x05E9,0x05E0,0x05F3)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if (-not ('BkGuardBannerForm' -as [type])) {
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public class BkGuardBannerForm : Form {
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get {
      var cp = base.CreateParams;
      // WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_LAYERED
      cp.ExStyle |= 0x08000000 | 0x00000008 | 0x00000020 | 0x00080000;
      return cp;
    }
  }
}
public class BkGuardWin {
  static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
  const uint SWP_NOSIZE = 0x0001;
  const uint SWP_NOMOVE = 0x0002;
  const uint SWP_NOACTIVATE = 0x0010;
  const uint SWP_SHOWWINDOW = 0x0040;
  const uint WDA_EXCLUDEFROMCAPTURE = 0x00000011;
  [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
  [DllImport("user32.dll")] static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint dwAffinity);
  public static void ForceTopMost(IntPtr h) {
    if (h != IntPtr.Zero) SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
  }
  public static bool ExcludeFromCapture(IntPtr h) {
    if (h == IntPtr.Zero) return false;
    try { return SetWindowDisplayAffinity(h, WDA_EXCLUDEFROMCAPTURE); } catch { return false; }
  }
}
"@
}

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
  // Separate human-only channel: injected events NEVER overwrite a real human keypress
  static long _humanTicks = 0;
  static int _humanVk = 0;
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
  public static void ResetHuman() {
    Interlocked.Exchange(ref _humanTicks, 0);
    _humanVk = 0;
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam) {
    try {
      if (nCode >= 0) {
        int msg = wParam.ToInt32();
        if (msg == 0x0100 || msg == 0x0104) {
          KBDLLHOOKSTRUCT k = (KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(KBDLLHOOKSTRUCT));
          long now = DateTime.Now.Ticks;
          bool injected = (k.flags & 0x10) != 0 || (k.flags & 0x02) != 0;
          _lastTicks = now;
          _lastVk = k.vkCode;
          _lastInjected = injected;
          if (!injected) {
            _humanVk = k.vkCode;
            Interlocked.Exchange(ref _humanTicks, now);
          }
        }
      }
    } catch {}
    return CallNextHookEx(_hook, nCode, wParam, lParam);
  }
  public static bool Installed { get { return _hook != IntPtr.Zero; } }
  public static int LastVk { get { return _lastVk; } }
  public static long LastTicks { get { return _lastTicks; } }
  public static bool LastInjected { get { return _lastInjected; } }
  public static long HumanTicks { get { return Interlocked.Read(ref _humanTicks); } }
  public static int HumanVk { get { return _humanVk; } }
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

  // Separate human-only channels so injected clicks/moves can NEVER hide human input
  static long _humanBtnTicks = 0;
  static int _humanBtnMsg = 0;
  static int _humanBtnX = 0;
  static int _humanBtnY = 0;

  static long _humanMoveTicks = 0;
  static int _humanMoveX = 0;
  static int _humanMoveY = 0;

  // Anchor & expected robot SetCursorPos target
  static int _armed = 0;
  static int _anchorX = 0;
  static int _anchorY = 0;
  static int _moveThreshold = 12;
  static long _expectUntilTicks = 0;
  static int _expectHasTarget = 0;
  static int _expectX = 0;
  static int _expectY = 0;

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
  public static void Arm(int curX, int curY, int thresholdPx) {
    _anchorX = curX;
    _anchorY = curY;
    _moveThreshold = thresholdPx > 4 ? thresholdPx : 12;
    Interlocked.Exchange(ref _humanBtnTicks, 0);
    Interlocked.Exchange(ref _humanMoveTicks, 0);
    Interlocked.Exchange(ref _expectUntilTicks, 0);
    _expectHasTarget = 0;
    Interlocked.Exchange(ref _armed, 1);
  }
  public static void ExpectRobotMove(int targetX, int targetY, int windowMs) {
    _expectX = targetX;
    _expectY = targetY;
    _expectHasTarget = 1;
    _anchorX = targetX;
    _anchorY = targetY;
    Interlocked.Exchange(ref _expectUntilTicks, DateTime.Now.AddMilliseconds(windowMs).Ticks);
  }
  public static void ExpectRobotMoveBlind(int windowMs) {
    _expectHasTarget = 0;
    Interlocked.Exchange(ref _expectUntilTicks, DateTime.Now.AddMilliseconds(windowMs).Ticks);
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam) {
    try {
      if (nCode >= 0) {
        int msg = wParam.ToInt32();
        if (msg == 0x0200 || msg == 0x0201 || msg == 0x0204 || msg == 0x0207 || msg == 0x020A || msg == 0x020B) {
          MSLLHOOKSTRUCT m = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
          long now = DateTime.Now.Ticks;
          bool injected = (m.flags & 0x01) != 0 || (m.flags & 0x02) != 0;
          _lastTicks = now;
          _lastInjected = injected;
          _lastX = m.x; _lastY = m.y; _lastMsg = msg;

          if (!injected && Interlocked.CompareExchange(ref _armed, 0, 0) == 1) {
            if (msg == 0x0201 || msg == 0x0204 || msg == 0x0207 || msg == 0x020A || msg == 0x020B) {
              // Real physical button click or scroll wheel: ALWAYS human
              _humanBtnMsg = msg;
              _humanBtnX = m.x;
              _humanBtnY = m.y;
              Interlocked.Exchange(ref _humanBtnTicks, now);
            } else if (msg == 0x0200) {
              bool isExpectedMove = false;
              long until = Interlocked.Read(ref _expectUntilTicks);
              if (now <= until) {
                if (_expectHasTarget == 1) {
                  if (Math.Abs(m.x - _expectX) <= 8 && Math.Abs(m.y - _expectY) <= 8) {
                    isExpectedMove = true;
                  }
                } else {
                  isExpectedMove = true;
                  _anchorX = m.x;
                  _anchorY = m.y;
                }
              }
              if (!isExpectedMove) {
                int dx = Math.Abs(m.x - _anchorX);
                int dy = Math.Abs(m.y - _anchorY);
                if (Math.Max(dx, dy) >= _moveThreshold) {
                  _humanMoveX = m.x;
                  _humanMoveY = m.y;
                  Interlocked.Exchange(ref _humanMoveTicks, now);
                }
              }
            }
          }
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
  public static long HumanBtnTicks { get { return Interlocked.Read(ref _humanBtnTicks); } }
  public static int HumanBtnMsg { get { return _humanBtnMsg; } }
  public static int HumanBtnX { get { return _humanBtnX; } }
  public static int HumanBtnY { get { return _humanBtnY; } }
  public static long HumanMoveTicks { get { return Interlocked.Read(ref _humanMoveTicks); } }
  public static int HumanMoveX { get { return _humanMoveX; } }
  public static int HumanMoveY { get { return _humanMoveY; } }
}
"@
}

function Write-BkGuardLog([string]$Message) {
    if (Get-Command Write-RumLog -ErrorAction SilentlyContinue) { Write-RumLog $Message }
    elseif (Get-Command Write-LactLog -ErrorAction SilentlyContinue) { Write-LactLog $Message }
    else { Write-Host $Message }
}

function Mark-BkOwnInput {
    param(
        [int]$Milliseconds = 1200,
        [int]$TargetX = [int]::MinValue,
        [int]$TargetY = [int]::MinValue
    )
    $script:BkSelfUntil = (Get-Date).AddMilliseconds($Milliseconds).Ticks
    if ([BkGuardMouse]::Installed) {
        if ($TargetX -ne [int]::MinValue -and $TargetY -ne [int]::MinValue) {
            # Tight target-verified window for SetCursorPos; clicks & keyboard are NEVER suppressed
            $winMs = [Math]::Min([Math]::Max(80, $Milliseconds), 260)
            [BkGuardMouse]::ExpectRobotMove($TargetX, $TargetY, $winMs)
        } else {
            # Legacy caller without target coordinates (e.g. lactation robot): short blind window for move only
            $winMs = [Math]::Min([Math]::Max(80, $Milliseconds), 250)
            [BkGuardMouse]::ExpectRobotMoveBlind($winMs)
        }
    }
}

function Format-BkBannerStageLine([string]$Text) {
    $elapsed = [int][Math]::Max(0, ((Get-Date) - $script:BkBannerStart).TotalSeconds)
    if ([string]::IsNullOrWhiteSpace($Text)) {
        return ($script:BkTxtPassed + " " + $elapsed + " " + $script:BkTxtSec)
    }
    return ($Text + "     |     " + $script:BkTxtPassed + " " + $elapsed + " " + $script:BkTxtSec)
}

function Set-BkBannerTopMost {
    try {
        if ($script:BkBanner -and -not $script:BkBanner.IsDisposed) {
            [BkGuardWin]::ForceTopMost($script:BkBanner.Handle)
        }
        foreach ($m in @($script:BkBannerMirrors)) {
            if ($m -and -not $m.IsDisposed) {
                [BkGuardWin]::ForceTopMost($m.Handle)
            }
        }
        if ($script:BkBannerStage -and ((Get-Date) - $script:BkBannerLastRefresh).TotalMilliseconds -ge 1000) {
            $script:BkBannerLastRefresh = Get-Date
            $line = Format-BkBannerStageLine $script:BkBannerLastStageText
            $script:BkBannerStage.Text = $line
            foreach ($lab in @($script:BkBannerMirrorStages)) {
                if ($lab -and -not $lab.IsDisposed) { $lab.Text = $line }
            }
        }
    } catch {}
}

function Wait-BkGuard([int]$Milliseconds) {
    $end = (Get-Date).AddMilliseconds($Milliseconds)
    while ((Get-Date) -lt $end) {
        try { [System.Windows.Forms.Application]::DoEvents() } catch {}
        Test-BkHuman
        Start-Sleep -Milliseconds 25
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

function New-BkBannerWindow([System.Windows.Forms.Screen]$ScreenObj, [string]$SubjectLine, [string]$StageText, [int]$BandH, [bool]$DockBottom) {
    $scr = $ScreenObj.Bounds
    $work = $ScreenObj.WorkingArea
    $f = New-Object BkGuardBannerForm
    $f.FormBorderStyle = 'None'
    $f.TopMost = $true
    $f.ShowInTaskbar = $false
    $f.StartPosition = 'Manual'
    $f.RightToLeft = 'Yes'
    $f.BackColor = [System.Drawing.Color]::FromArgb(200, 0, 0)
    $f.Opacity = 0.94
    $f.Width = $scr.Width
    $f.Height = $BandH
    $f.Left = $scr.Left
    if ($DockBottom) {
        $f.Top = $work.Bottom - $BandH
    } else {
        # Center-band positioned just below the pre-run approval dialog so neither overlaps
        $f.Top = $scr.Top + [int]($scr.Height * 0.47)
    }

    if ($BandH -ge 120) {
        $lSub = New-Object System.Windows.Forms.Label
        $lSub.ForeColor = [System.Drawing.Color]::White
        $lSub.BackColor = [System.Drawing.Color]::Transparent
        $lSub.Font = New-Object System.Drawing.Font('Segoe UI', 12)
        $lSub.AutoSize = $false
        $lSub.Width = $scr.Width
        $lSub.Height = 26
        $lSub.Left = 0
        $lSub.Top = 6
        $lSub.TextAlign = 'MiddleCenter'
        $lSub.Text = $SubjectLine

        $lTitle = New-Object System.Windows.Forms.Label
        $lTitle.ForeColor = [System.Drawing.Color]::White
        $lTitle.BackColor = [System.Drawing.Color]::Transparent
        $lTitle.Font = New-Object System.Drawing.Font('Segoe UI', 26, [System.Drawing.FontStyle]::Bold)
        $lTitle.AutoSize = $false
        $lTitle.Width = $scr.Width
        $lTitle.Height = 60
        $lTitle.Left = 0
        $lTitle.Top = 32
        $lTitle.TextAlign = 'MiddleCenter'
        $lTitle.Text = $script:BkTxtTitle

        $lStep = New-Object System.Windows.Forms.Label
        $lStep.ForeColor = [System.Drawing.Color]::White
        $lStep.BackColor = [System.Drawing.Color]::Transparent
        $lStep.Font = New-Object System.Drawing.Font('Segoe UI', 19)
        $lStep.AutoSize = $false
        $lStep.Width = $scr.Width
        $lStep.Height = 50
        $lStep.Left = 0
        $lStep.Top = 94
        $lStep.TextAlign = 'MiddleCenter'
        $lStep.Text = $StageText

        $f.Controls.Add($lSub)
        $f.Controls.Add($lTitle)
        $f.Controls.Add($lStep)
    } else {
        $lTitle = New-Object System.Windows.Forms.Label
        $lTitle.ForeColor = [System.Drawing.Color]::White
        $lTitle.BackColor = [System.Drawing.Color]::Transparent
        $lTitle.Font = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
        $lTitle.AutoSize = $false
        $lTitle.Width = $scr.Width
        $lTitle.Height = 24
        $lTitle.Left = 0
        $lTitle.Top = 2
        $lTitle.TextAlign = 'MiddleCenter'
        $lTitle.Text = $script:BkTxtTitle

        $lStep = New-Object System.Windows.Forms.Label
        $lStep.ForeColor = [System.Drawing.Color]::White
        $lStep.BackColor = [System.Drawing.Color]::Transparent
        $lStep.Font = New-Object System.Drawing.Font('Segoe UI', 10)
        $lStep.AutoSize = $false
        $lStep.Width = $scr.Width
        $lStep.Height = 20
        $lStep.Left = 0
        $lStep.Top = 26
        $lStep.TextAlign = 'MiddleCenter'
        $lStep.Text = ($SubjectLine + "   |   " + $StageText)

        $lSub = $lStep
        $f.Controls.Add($lTitle)
        $f.Controls.Add($lStep)
    }

    $f.Show()
    [System.Windows.Forms.Application]::DoEvents()
    [BkGuardWin]::ForceTopMost($f.Handle)
    $excl = [BkGuardWin]::ExcludeFromCapture($f.Handle)
    return [pscustomobject]@{ Form = $f; Stage = $lStep; Title = $lTitle; Subject = $lSub; Excluded = $excl }
}

function Show-BkBanner([string]$Subject, [string]$RangeText) {
    $script:BkGuardSubject = ($Subject + " | " + $RangeText)
    $script:BkBannerStart = Get-Date
    $script:BkBannerLastStageText = $script:BkTxtWaiting
    $script:BkBannerLastRefresh = Get-Date
    try {
        Hide-BkBanner
        $targetScreen = Get-BkBannerScreen
        $subjectLine = ($Subject + "   |   " + $RangeText)
        $initStage = Format-BkBannerStageLine $script:BkBannerLastStageText
        $bandH = 150

        $main = New-BkBannerWindow -ScreenObj $targetScreen -SubjectLine $subjectLine -StageText $initStage -BandH $bandH -DockBottom $false
        if (-not $main.Excluded) {
            # Legacy OS without WDA_EXCLUDEFROMCAPTURE: fall back to bottom dock so pixel scans stay unobstructed
            try { $main.Form.Close(); $main.Form.Dispose() } catch {}
            $bandH = 48
            $main = New-BkBannerWindow -ScreenObj $targetScreen -SubjectLine $subjectLine -StageText $initStage -BandH $bandH -DockBottom $true
        }

        $script:BkBanner = $main.Form
        $script:BkBannerStage = $main.Stage
        $script:BkBannerTitle = $main.Title
        $script:BkBannerSubject = $main.Subject
        $script:BkBannerMirrors = @()
        $script:BkBannerMirrorStages = @()

        # Mirror protective banner on ALL other monitors so user sees it regardless of active screen
        foreach ($scr in [System.Windows.Forms.Screen]::AllScreens) {
            if ($scr.DeviceName -eq $targetScreen.DeviceName) { continue }
            $mir = New-BkBannerWindow -ScreenObj $scr -SubjectLine $subjectLine -StageText $initStage -BandH 150 -DockBottom $false
            $script:BkBannerMirrors += $mir.Form
            $script:BkBannerMirrorStages += $mir.Stage
        }

        Write-BkGuardLog ("banner shown: " + $Subject + " screens=" + (1 + $script:BkBannerMirrors.Count) + " band=" + $bandH + " captureExcluded=" + $main.Excluded)
        return $true
    } catch {
        Write-BkGuardLog ("banner failed: " + $_.Exception.Message)
        return $false
    }
}

function Set-BkBannerStage([string]$Text) {
    $script:BkBannerLastStageText = $Text
    $script:BkBannerLastRefresh = Get-Date
    if (-not $script:BkBannerStage) { return }
    try {
        $line = Format-BkBannerStageLine $Text
        $script:BkBannerStage.Text = $line
        foreach ($lab in @($script:BkBannerMirrorStages)) {
            if ($lab -and -not $lab.IsDisposed) { $lab.Text = $line }
        }
        [System.Windows.Forms.Application]::DoEvents()
        Set-BkBannerTopMost
    } catch {}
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
    $script:BkBannerTitle = $null
    $script:BkBannerSubject = $null
    foreach ($m in @($script:BkBannerMirrors)) {
        try {
            if ($m -and -not $m.IsDisposed) {
                $m.Close()
                $m.Dispose()
            }
        } catch {}
    }
    $script:BkBannerMirrors = @()
    $script:BkBannerMirrorStages = @()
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
    Set-BkBannerStage $script:BkTxtWaiting
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject $script:BkGuardSubject -WaitSeconds 10 -ApproveGraceSeconds 2 -PumpCallback { Set-BkBannerTopMost })) {
            Write-BkGuardLog "STOPPED: postponed or user active during 10s pre-run dialog"
            Hide-BkBanner
            exit 9
        }
    } else {
        for ($i = 5; $i -ge 1; $i--) {
            Set-BkBannerStage ("..." + [string]$i)
            Wait-BkGuard 1000
        }
    }
    Enable-BkHumanGuard
    Set-BkBannerStage $script:BkTxtStart
}

function Enable-BkHumanGuard {
    if ($script:BkGuardArmed) { return }
    $pos = [System.Windows.Forms.Cursor]::Position
    $script:BkGuardArmTicks = (Get-Date).Ticks
    if ([BkGuardHook]::Installed) { [BkGuardHook]::ResetHuman() }
    if ([BkGuardMouse]::Installed) { [BkGuardMouse]::Arm($pos.X, $pos.Y, $script:BkMouseLimitPx) }
    $script:BkGuardArmed = $true
    Write-BkGuardLog ("human guard armed at cursor=" + $pos.X + "," + $pos.Y + " - any keyboard or mouse touch stops immediately")
}

function Stop-BkHuman([string]$Reason) {
    if ($script:BkGuardStopping) { exit 9 }
    $script:BkGuardStopping = $true
    Write-BkGuardLog ("STOPPED: " + $Reason)
    Hide-BkBanner
    exit 9
}

function Test-BkHuman {
    if ($script:BkGuardStopping) { exit 9 }
    if (-not $script:BkGuardArmed) { return }

    if ([BkGuardHook]::Installed) {
        $hkt = [BkGuardHook]::HumanTicks
        if ($hkt -gt $script:BkGuardArmTicks) {
            Stop-BkHuman ("keyboard vk=0x" + ("{0:X2}" -f [BkGuardHook]::HumanVk))
        }
    }

    if ([BkGuardMouse]::Installed) {
        $hbt = [BkGuardMouse]::HumanBtnTicks
        if ($hbt -gt $script:BkGuardArmTicks) {
            Stop-BkHuman ("mouse button/wheel msg=0x" + ("{0:X4}" -f [BkGuardMouse]::HumanBtnMsg) + " x=" + [BkGuardMouse]::HumanBtnX + " y=" + [BkGuardMouse]::HumanBtnY)
        }
        $hmt = [BkGuardMouse]::HumanMoveTicks
        if ($hmt -gt $script:BkGuardArmTicks) {
            Stop-BkHuman ("mouse move x=" + [BkGuardMouse]::HumanMoveX + " y=" + [BkGuardMouse]::HumanMoveY)
        }
    }
}
