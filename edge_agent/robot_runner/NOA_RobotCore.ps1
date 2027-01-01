# NOA_RobotCore.ps1 - v1.21.2 (02/12/2026, CANDIDATE - not installed, owner approval required): Get-IdleSeconds measured Windows idle through a [uint32] cast that THROWS in Windows PowerShell 5.1 once [Environment]::TickCount goes negative (uptime over 24.86 days) - measured 02/12/2026 on 320013 (tick -1,697,045,171) and 155100 (tick -2,073,233,671), every idle gate returned -1 and answered BUSY forever. The delta is now an unsigned 32-bit subtraction in [long] with wrap correction, and a GetLastInputInfo failure is detected (LastInputMs returns -1) instead of reading dwTime=0 as 'idle since boot'. Thresholds 600 s day / 0 s night and the foreground/mouse/keyboard guards are unchanged. rev b 02/12/2026: GetLastInputInfo is declared uint (it returns BOOL as 0/nonzero) - '!uint' does not compile, so the failure test is '== 0'; caught by the 320013 pilot job 6b0fe0c5 before it could stay installed)
# NOA_RobotCore.ps1 - v1.21.1 (29/11/2026, owner-approved #909: GetCurrentThreadId is a KERNEL32 export - the BkGridFocus class asked user32 for it, threw on every call, and every report export that needs a confirmed grid focus died at exit 43 with no reason; measured 320013 11:32 job 6b0bf0b65484262ee265586b)
# NOA_RobotCore.ps1 - v1.21.0 (29/11/2026, owner-approved #909: a date is read from the handle of the box it was typed into - the PowerBuilder caret AUTO-ADVANCES to the end box, so "the focused box" holds the OTHER date (measured 291126) - and the pair carries the box it came from; a value from the wrong box stops the run at 41 before Show. The report-grid focus gate now says WHY it failed and retries the same confirmed focus 3 times)
# NOA_RobotCore.ps1 - v1.13.0 (25/11/2026, owner: the entry robot must not stop on its own ALT+kof+samekh - an injected key event is never a human one) (24/11/2026, rule 7: stages 1-4 are ONE shared procedure - Start-NoaSession - that
# every NOA robot calls, export and data entry alike; Start-NoaExport is only a thin wrapper over it)
# NOA_RobotCore.ps1 - v1.11.3 (24/11/2026, owner: after NOA is restarted its pid changes - the focus gate refreshes the stored identity instead of refusing every keystroke)
# NOA_RobotCore.ps1 - v1.11.2 (24/11/2026, owner: after the two exit dialogs NOA really closes - the routine starts it again; a process without a main window is never cast blindly)
# NOA_RobotCore.ps1 - v1.11.1 (24/11/2026: a dialog that became the process main window was skipped by the enumeration, so the BKR exit message was never answered - the real frame is identified by its title, not by MainWindowHandle)
# NOA_RobotCore.ps1 - v1.11.0 (24/11/2026, owner: the BKR message that NOA raises on exit is answered by selecting it and pressing TAB then alef, then the follow-up dialog is closed with ESC; a message dialog is never accepted as the NOA main frame)
# NOA_RobotCore.ps1 - v1.10.1 (24/11/2026, owner: every close attempt sweeps GBL0005 - closing a window with unsaved changes raises it - and answers it with the agreed method)
# NOA_RobotCore.ps1 - v1.10.0 (24/11/2026, owner: select the GBL0005 dialog itself, then TAB and the kaf mnemonic of its visible yes button - never another window)
# NOA_RobotCore.ps1 - v1.9.9 (24/11/2026: a NOA top window counts as a dialog only when it is visible and at least 200x60 - the 15px toolbar strip was being treated as a dialog that never closes)
# NOA_RobotCore.ps1 - v1.9.8 (24/11/2026, owner: GBL0005 / close-without-saving is answered by TAB and then ENTER, on the active dialog)
# NOA_RobotCore.ps1 - v1.9.7 (24/11/2026, owner: a key press anywhere stops the robot, exactly like a mouse move)
# NOA_RobotCore.ps1 - v1.9.6 (24/11/2026, owner: a NOA dialog closes only after it is made the ACTIVE window and then ENTER is pressed on it)
# NOA_RobotCore.ps1 - v1.9.5 (24/11/2026: ENTER is posted straight to the dialog window - focus independent - and dialog buttons are logged before any click)
# NOA_RobotCore.ps1 - v1.9.4 (24/11/2026: an unsaved-changes window ignores ESC; the core answers it with ENTER, per the owner)
# NOA_RobotCore.ps1 - v1.9.3 (24/11/2026: banner restored to the agreed format - red band 150px vertically centred on VirtualScreen, Segoe UI 26 bold warning + 20pt live stage line; Wait-Pump keeps it alive during long waits)
# NOA_RobotCore.ps1 - v1.9.2 (24/11/2026: banner window born topmost - WS_EX_TOPMOST set in CreateParams)
# NOA_RobotCore.ps1 - v1.9.1 (24/11/2026: banner forced topmost by SetWindowPos; ENTER/affirmative-button fallback for modal NOA dialogs; Front-Win handle cast)
# NOA_RobotCore.ps1 - v1.9.0 (24/11/2026: banner lifetime - one form per run, message pump, so the banner stays up to the end)
# NOA_RobotCore.ps1 - v1.8 (23/11/2026: grid focus by largest pbdw regardless of visible + focus verification; stale Excel save dialog helper)
# NOA_RobotCore.ps1 - v1.1 (23/11/2026: stuck top-level NOA dialog closed by pid with ESC, no class dependency; stuck keys released)
# NOA_RobotCore.ps1 - v1.0 (22/11/2026, owner request)
# ONE rule set for every NOA robot. A robot script must NOT re-implement any of this.
# Owner: "the robot must stop if the mouse is moved or the keyboard is touched" and
# "the gibberish typing was seen before and was fixed - same rules for all robots".
#
# Standard Bakai rules implemented here (identical for every robot):
#   R1 identity  - Assert-BakaiFarm before the first action; wrong farm = exit 8, screen untouched.
#   R2 human     - before EVERY keystroke: a mouse move beyond 200px, a click, or a foreign
#                  keystroke stops the run (exit 9). No robot may disable this.
#   R3 focus     - before EVERY keystroke: the foreground window must belong to the NOA process.
#                  If another window holds the foreground it is MINIMIZED and NOA is restored;
#                  two failures = stop (exit 13). Keys are never sent into a foreign window.
#   R4 typing    - text goes into a control HANDLE, never by blind TAB order, and is read back
#                  with WM_GETTEXT; ASCII codes are used for filters so no Hebrew is typed.
#   R5 exit codes- 0 ok, 1 no NOA, 7 bad parameters, 8 farm mismatch, 9 human input
#                  (mouse moved >250px, a click, or a key read as held that was not down at start),
#                  11 list/grid not found, 12 report did not open, 13 focus lost, 39/40 dialog.
#   R6 diag      - a screenshot is written locally on every stage; nothing is base64'd into the
#                  job log (that trips AMSI/antivirus and the whole script is blocked).

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms

Add-Type @"
using System; using System.Text; using System.Runtime.InteropServices;
public class NOACore {
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int c);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
 [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr p);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
 [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
 [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool SetFocus(IntPtr h);
 [DllImport("user32.dll")] public static extern IntPtr GetFocus();
 [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
 [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
 [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr extra);
 [DllImport("user32.dll", CharSet=CharSet.Auto)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
 [DllImport("user32.dll", CharSet=CharSet.Auto)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
 [DllImport("user32.dll", CharSet=CharSet.Auto)] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, StringBuilder l);
 [DllImport("user32.dll", CharSet=CharSet.Auto, EntryPoint="SendMessage")] public static extern IntPtr SendMessageStr(IntPtr h, uint m, IntPtr w, string l);
 public static bool SetText(IntPtr h, string t){ return SendMessageStr(h, 0x000C, IntPtr.Zero, t) != IntPtr.Zero; }
 [DllImport("user32.dll")] public static extern uint GetLastInputInfo(ref LASTINPUTINFO li);
 public delegate bool EnumProc(IntPtr h, IntPtr p);
 public struct RECT { public int L,T,R,B; }
 public struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
 [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO { public int cbSize; public int flags; public IntPtr hwndActive; public IntPtr hwndFocus; public IntPtr hwndCapture; public IntPtr hwndMenuOwner; public IntPtr hwndMoveSize; public IntPtr hwndCaret; public RECT rcCaret; }
 [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO g);
 public static IntPtr FocusedHandle(){
   GUITHREADINFO g = new GUITHREADINFO(); g.cbSize = Marshal.SizeOf(typeof(GUITHREADINFO));
   if(!GetGUIThreadInfo(0, ref g)) return IntPtr.Zero;
   return g.hwndFocus;
 }
 public static uint LastInput(){ LASTINPUTINFO li = new LASTINPUTINFO(); li.cbSize = (uint)Marshal.SizeOf(li); GetLastInputInfo(ref li); return li.dwTime; }
 public static long LastInputMs(){ LASTINPUTINFO li = new LASTINPUTINFO(); li.cbSize = (uint)Marshal.SizeOf(li); if(GetLastInputInfo(ref li) == 0) return -1L; return (long)li.dwTime; }
 public static string Norm(string s){
   if(s == null) return "";
   var sb = new StringBuilder();
   foreach(char c in s){
     if(c == '"' || c == '\u05F4' || c == '\u201C' || c == '\u201D' || c == '\'' || c == '\u05F3') continue;
     if(char.IsWhiteSpace(c)){ if(sb.Length > 0 && sb[sb.Length-1] != ' ') sb.Append(' '); continue; }
     sb.Append(char.ToLowerInvariant(c));
   }
   return sb.ToString().Trim();
 }
 public static IntPtr FindChild(IntPtr root, string clsPart, int minW, int minH, bool biggest){
   IntPtr best = IntPtr.Zero; long area = 0;
   EnumChildWindows(root, delegate(IntPtr h, IntPtr p){
     if(!IsWindowVisible(h)) return true;
     var c = new StringBuilder(64); GetClassName(h, c, 64);
     if(c.ToString().ToUpperInvariant().Contains(clsPart)){
       RECT r; GetWindowRect(h, out r);
       int w = r.R-r.L, hh = r.B-r.T;
       if(w >= minW && hh >= minH){
         long a = (long)w*hh;
         if(biggest){ if(a > area){ area = a; best = h; } }
         else { best = h; return false; }
       }
     }
     return true;
   }, IntPtr.Zero);
   return best;
 }
 public static IntPtr FindEdit(IntPtr root, int minW, int maxH){
   IntPtr best = IntPtr.Zero;
   EnumChildWindows(root, delegate(IntPtr h, IntPtr p){
     if(!IsWindowVisible(h)) return true;
     var c = new StringBuilder(64); GetClassName(h, c, 64);
     if(c.ToString().ToUpperInvariant().Contains("EDIT")){
       RECT r; GetWindowRect(h, out r);
       int w = r.R-r.L, hh = r.B-r.T;
       if(w >= minW && hh <= maxH && hh > 8){ best = h; return false; }
     }
     return true;
   }, IntPtr.Zero);
   return best;
 }
 public static IntPtr FindByTitleNorm(IntPtr root, string part){
   string want = Norm(part);
   if(want.Length == 0) return IntPtr.Zero;
   IntPtr found = IntPtr.Zero;
   EnumChildWindows(root, delegate(IntPtr h, IntPtr p){
     if(!IsWindowVisible(h)) return true;
     var t = new StringBuilder(256); GetWindowText(h, t, 256);
     string s = Norm(t.ToString());
     if(s.Length > 0 && s.IndexOf(want, StringComparison.Ordinal) >= 0){ found = h; return false; }
     return true;
   }, IntPtr.Zero);
   return found;
 }
 public static string Text(IntPtr h){ var sb = new StringBuilder(512); SendMessage(h, 0x000D, (IntPtr)512, sb); return sb.ToString(); }
 public static string Title(IntPtr h){ var sb = new StringBuilder(256); GetWindowText(h, sb, 256); return sb.ToString(); }
 public static bool FocusIt(IntPtr target){
   uint pid; uint tid = GetWindowThreadProcessId(target, out pid);
   uint mine = GetCurrentThreadId();
   if(tid != 0 && tid != mine){ AttachThreadInput(mine, tid, true); }
   bool ok = false;
   try { SetActiveWindow(target); SetFocus(target); ok = (GetFocus() == target); }
   finally { if(tid != 0 && tid != mine){ AttachThreadInput(mine, tid, false); } }
   return ok;
 }
 public static void DoubleClick(IntPtr h, int x, int y){
   IntPtr lp = (IntPtr)((y << 16) | (x & 0xFFFF));
   PostMessage(h, 0x0201, (IntPtr)1, lp); PostMessage(h, 0x0202, IntPtr.Zero, lp);
   PostMessage(h, 0x0203, (IntPtr)1, lp); PostMessage(h, 0x0202, IntPtr.Zero, lp);
 }
}
"@

$script:__bk_CoreVersion = '1.22.0'

# ---------------------------------------------------------------------------
# BACKWARD COMPATIBILITY (v1.3.0). A stable robot must never break because of the core.
# Anything the robot already defines wins: we snapshot those definitions here and
# restore them at the end of the file, so the core can only ADD what is missing.
$script:__bk_preCore = @{}
foreach($__n in @('Send','Test-Human','Test-NoaFocus','Set-ControlText','Show-Banner','Set-Stage',
                  'Hide-Banner','Log','Save-Diag','Connect-Noa','Wait-Safe','Assert-NoaForeground',
                  'Clear-StaleExcel','Mark-Self','Assert-Identity')){
  $__c = Get-Command $__n -ErrorAction SilentlyContinue
  if($__c -and $__c.ScriptBlock){ $script:__bk_preCore[$__n] = $__c.ScriptBlock }
}
# ---------------------------------------------------------------------------

# A second dot-source (robots load the core, then a library loads it again) must not
# drop the banner that is already on screen.
if (-not $script:__bk_CoreBannerInit) {
  $script:__bk_BannerForm  = $null
  $script:__bk_BannerStage = $null
  $script:__bk_BannerStart = Get-Date
  $script:__bk_CoreBannerInit = $true
}

# R0 (standard sections 1-3): the banner is shown BEFORE any action and never steals focus from NOA.
# It lists the subject, the date range and every stage, and highlights the current stage.
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @"
using System; using System.Windows.Forms; using System.Drawing;
public class NoaBanner {
  public static Form Make(){
    var f = new Form();
    f.FormBorderStyle = FormBorderStyle.None;
    f.StartPosition = FormStartPosition.Manual;
    f.TopMost = true;
    f.BackColor = Color.FromArgb(24, 32, 44);
    f.ShowInTaskbar = false;
    f.Width = 760; f.Height = 250;
    var scr = Screen.PrimaryScreen.WorkingArea;
    f.Left = scr.Left + (scr.Width - f.Width) / 2;
    f.Top = scr.Top + 12;
    var l = new Label();
    l.Name = "body";
    l.Dock = DockStyle.Fill;
    l.ForeColor = Color.White;
    l.BackColor = Color.Transparent;
    l.Font = new Font("Segoe UI", 12F);
    l.Padding = new Padding(18);
    l.TextAlign = ContentAlignment.TopRight;
    f.Controls.Add(l);
    return f;
  }
}
public class NoaBannerForm : Form {
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { var cp = base.CreateParams; cp.ExStyle |= 0x08000000 | 0x00000008 | 0x00000020; return cp; }
  }
}
"@

$__noaConfirmDlg = Join-Path $PSScriptRoot 'Bakai2_ConfirmDialog.ps1'
if (Test-Path -LiteralPath $__noaConfirmDlg) { . $__noaConfirmDlg }

function __bkS($c){ return ([char[]]$c -join '') }
$script:__bk_BannerTitle = (__bkS @(0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x004E,0x004F,0x0041,0x0020,0x05E4,0x05D5,0x05E2,0x05DC,0x0020,0x002D,0x0020,0x05D0,0x05DC,0x0020,0x05EA,0x05D9,0x05D2,0x05E2,0x05D5,0x0020,0x05D1,0x05E2,0x05DB,0x05D1,0x05E8,0x0020,0x05D5,0x05D1,0x05DE,0x05E7,0x05DC,0x05D3,0x05D4))
$script:__bk_BannerIdle  = (__bkS @(0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05E2,0x05D1,0x05D5,0x05D3,0x05D4,0x0020,0x002D,0x0020,0x05E0,0x05D0,0x0020,0x05DC,0x05D0,0x0020,0x05DC,0x05D2,0x05E2,0x05EA))
$script:__bk_WStep    = (__bkS @(0x05E9,0x05DC,0x05D1))
$script:__bk_WPassed  = (__bkS @(0x05E2,0x05D1,0x05E8,0x05D5))
$script:__bk_WSec     = (__bkS @(0x05E9,0x05E0,0x0027))

function Wait-Pump([int]$ms){
  # v1.9.3: the banner lives on the script thread, which has no message loop. During a long wait
  # without DoEvents the window stops repainting and Windows can drop its topmost state or blank
  # it - that is why the banner "broke every few minutes". Every wait goes through here.
  # Human keyboard/mouse is checked on every slice so a touch stops the run during the wait.
  $end = (Get-Date).AddMilliseconds($ms)
  while((Get-Date) -lt $end){
    try { [System.Windows.Forms.Application]::DoEvents() } catch {}
    Test-Human
    Start-Sleep -Milliseconds 50
  }
  [void](Set-BannerTopMost)
}

function Show-Banner($subject, $rangeText, $stages){
  if($env:NOA_NO_BANNER -eq '1'){ Log 'banner skipped (NOA_NO_BANNER=1)'; return $true }
  try {
    # one banner form per run; never recreate it per stage (orphan forms used to stay on screen)
    if($script:__bk_BannerForm -and -not $script:__bk_BannerForm.IsDisposed){ Wait-Pump 100; return $true }
    $scr = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bandH = 150
    $f = New-Object NoaBannerForm
    $f.FormBorderStyle = 'None'; $f.TopMost = $true; $f.ShowInTaskbar = $false; $f.StartPosition = 'Manual'
    $f.RightToLeft = 'Yes'
    $f.BackColor = [System.Drawing.Color]::FromArgb(200,0,0)
    $f.Width = $scr.Width; $f.Height = $bandH
    $f.Left = $scr.Left; $f.Top = $scr.Top + [int](($scr.Height - $bandH)/2)

    $lSub = New-Object System.Windows.Forms.Label
    $lSub.ForeColor = [System.Drawing.Color]::White; $lSub.BackColor = [System.Drawing.Color]::Transparent
    $lSub.Font = New-Object System.Drawing.Font('Segoe UI', 12)
    $lSub.AutoSize = $false; $lSub.Width = $scr.Width; $lSub.Height = 24; $lSub.Top = 4
    $lSub.TextAlign = 'MiddleCenter'; $lSub.Text = ($subject + "   |   " + $rangeText)

    $lTitle = New-Object System.Windows.Forms.Label
    $lTitle.ForeColor = [System.Drawing.Color]::White; $lTitle.BackColor = [System.Drawing.Color]::Transparent
    $lTitle.Font = New-Object System.Drawing.Font('Segoe UI', 26, [System.Drawing.FontStyle]::Bold)
    $lTitle.AutoSize = $false; $lTitle.Width = $scr.Width; $lTitle.Height = 62; $lTitle.Top = 28
    $lTitle.TextAlign = 'MiddleCenter'; $lTitle.Text = $script:__bk_BannerTitle

    $lStep = New-Object System.Windows.Forms.Label
    $lStep.ForeColor = [System.Drawing.Color]::White; $lStep.BackColor = [System.Drawing.Color]::Transparent
    $lStep.Font = New-Object System.Drawing.Font('Segoe UI', 20)
    $lStep.AutoSize = $false; $lStep.Width = $scr.Width; $lStep.Height = 52; $lStep.Top = 92
    $lStep.TextAlign = 'MiddleCenter'; $lStep.Text = $script:__bk_BannerIdle

    $f.Controls.Add($lSub); $f.Controls.Add($lTitle); $f.Controls.Add($lStep)
    $script:__bk_BannerForm = $f
    $script:__bk_BannerStage = $lStep
    $script:__bk_BannerTitleLbl = $lTitle
    $script:__bk_BannerSubjectLbl = $lSub
    $script:__bk_BannerHead = @()
    $script:__bk_BannerWarn = ''
    $f.Show()
    [System.Windows.Forms.Application]::DoEvents()
    try { [BkTop]::TopMost($f.Handle) } catch {}
    Log ('BANNER topmost=' + $(try { [BkTop]::IsTopMost($f.Handle) } catch { $false }) + ' band=' + $bandH + ' top=' + $f.Top + ' width=' + $f.Width)
    Log ("BANNER: " + $subject + " | " + $rangeText)
    Show-BannerMirrors $subject $rangeText
    return $true
  } catch { Log ("WARN: banner could not be shown: " + $_.Exception.Message); return $false }
}
function Show-BannerMirrors($subject, $rangeText){
  $script:__bk_BannerMirrors = @()
  $script:__bk_BannerMirrorStages = @()
  foreach($screen in [System.Windows.Forms.Screen]::AllScreens){
    if($screen.Primary){ continue }
    $area = $screen.Bounds
    $bandH = 150
    $m = New-Object NoaBannerForm
    $m.FormBorderStyle = 'None'; $m.TopMost = $true; $m.ShowInTaskbar = $false; $m.StartPosition = 'Manual'
    $m.RightToLeft = 'Yes'
    $m.BackColor = [System.Drawing.Color]::FromArgb(200,0,0)
    $m.Width = $area.Width; $m.Height = $bandH
    $m.Left = $area.Left; $m.Top = $area.Top + [int](($area.Height - $bandH)/2)
    $lab = New-Object System.Windows.Forms.Label
    $lab.ForeColor = [System.Drawing.Color]::White; $lab.BackColor = [System.Drawing.Color]::Transparent
    $lab.Font = New-Object System.Drawing.Font('Segoe UI', 18, [System.Drawing.FontStyle]::Bold)
    $lab.Dock = 'Fill'; $lab.TextAlign = 'MiddleCenter'
    $lab.Text = $script:__bk_BannerTitle
    $m.Controls.Add($lab)
    $m.Show()
    $script:__bk_BannerMirrors += $m
    $script:__bk_BannerMirrorStages += $lab
  }
}
function Set-Stage($n, $total, $text){
  if(-not $script:__bk_BannerStage){ return }
  try {
    $elapsed = [int]((Get-Date) - $script:__bk_BannerStart).TotalSeconds
    $script:__bk_BannerStage.Text = ($script:__bk_WStep + " " + $n + "/" + $total + " : " + $text + "     |     " + $script:__bk_WPassed + " " + $elapsed + " " + $script:__bk_WSec)
    foreach($lab in @($script:__bk_BannerMirrorStages)){ if($lab){ $lab.Text = $script:__bk_BannerStage.Text } }
    [System.Windows.Forms.Application]::DoEvents()
    [void](Set-BannerTopMost)
    Log ("STAGE " + $n + "/" + $total + ": " + $text)
  } catch {}
}
function Hide-Banner(){
  try {
    if($script:__bk_BannerForm){
      # v1.12.1: record how long the banner actually stayed - a robot may only hide it when it is done.
      $life = [int]((Get-Date) - $script:__bk_BannerStart).TotalSeconds
      Log ("banner closed after " + $life + "s of run")
      $script:__bk_BannerForm.Close(); $script:__bk_BannerForm = $null; $script:__bk_BannerStage = $null
    }
    foreach($m in @($script:__bk_BannerMirrors)){ try { if($m -and -not $m.IsDisposed){ $m.Close() } } catch {} }
    $script:__bk_BannerMirrors = @()
    $script:__bk_BannerMirrorStages = @()
  } catch {}
  try { [System.Windows.Forms.Application]::DoEvents() } catch {}
}
function Assert-CoreVersion($min){
  if([version]$script:__bk_CoreVersion -lt [version]$min){
    Log ("WARN: NOA_RobotCore " + $script:__bk_CoreVersion + " is older than " + $min + " - continuing (never blocks an old robot)")
  }
  return $true
}

if (-not $script:__bk_NoaLogFile) {
  $logDir = $script:BakaiLogDir
  if (-not $logDir) { $logDir = $script:BakaiNoaShare }
  if (-not $logDir) { $logDir = 'C:\BakAI2_Data\logs' }
  if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
  $script:__bk_NoaLogFile = Join-Path $logDir 'noa_export_robot.log'
}
$script:__bk_NoaFocusHwnd = [IntPtr]::Zero
$script:__bk_NoaPid       = [uint32]0
$script:__bk_LastMouse    = [System.Windows.Forms.Cursor]::Position
$script:__bk_LastInput    = 0
$script:__bk_MouseLimitPx = 16      # ignore a single sensor jitter; a real grab crosses this

function Log($m){
  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"
  try { Add-Content -Path $script:__bk_NoaLogFile -Value $line -Encoding UTF8 } catch {}
  Write-Host $m
}
function Test-Human {
  if ($script:__bk_Stopping) { return }
  if ($script:__bk_HandsOffWait) { return }
  # Arm human stop check the moment the warning banner or run is active.
  if (-not $script:__bk_HumanGuardArmed) { return }
  # Low-level mouse hook: ANY real physical mouse move/click stops IMMEDIATELY (never masked by Mark-OwnInput).
  if(('BkMouse' -as [type]) -and [BkMouse]::Installed){
    $btnTicks = [BkMouse]::HumanBtnTicks
    if($btnTicks -gt $script:__bk_MouseMark.Ticks){
      Stop-Human ("mouse clicked msg=0x" + ('{0:X}' -f [BkMouse]::HumanBtnMsg) + " x=$([BkMouse]::HumanBtnX) y=$([BkMouse]::HumanBtnY)") 9
    }
    $moveTicks = [BkMouse]::HumanMoveTicks
    if($moveTicks -gt $script:__bk_MouseMark.Ticks){
      Stop-Human ("mouse moved x=$([BkMouse]::HumanMoveX) y=$([BkMouse]::HumanMoveY)") 9
    }
  } else {
    $pos = [System.Windows.Forms.Cursor]::Position
    $dx = [math]::Abs($pos.X - $script:__bk_LastMouse.X)
    $dy = [math]::Abs($pos.Y - $script:__bk_LastMouse.Y)
    if([math]::Max($dx,$dy) -gt $script:__bk_MouseLimitPx){
      Stop-Human "mouse moved dx=$dx dy=$dy px" 9
    }
    $script:__bk_LastMouse = $pos
  }
  Test-Keyboard
}
function Check-Human { Test-Human }
function Mark-Self(){
  Test-Human
  $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position
  $script:__bk_MouseMark = Get-Date
}

if(-not ('BkKb' -as [type])){
  Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
public class BkKb {
  [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vk);
  public static bool Down(int vk){ return (GetAsyncKeyState(vk) & 0x8000) != 0; }
}
"@
}

# v1.8.5: a real keyboard hook. GetAsyncKeyState only sees a key that is DOWN at the moment we look,
# so a quick tap during a one second wait was missed. The hook fires on every key event and ignores
# injected ones, which is exactly what we want: a human at the keyboard stops the robot, while the
# robot's own SendKeys (and any remote tool) never stops it.
if(-not ('BkHook' -as [type])){
  Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;
public class BkHook {
  delegate IntPtr LowProc(int nCode, IntPtr wParam, IntPtr lParam);
  [StructLayout(LayoutKind.Sequential)]
  public struct KBDLLHOOKSTRUCT { public int vkCode; public int scanCode; public int flags; public int time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)]
  public struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int ptX; public int ptY; }
  [DllImport("user32.dll")] static extern IntPtr SetWindowsHookEx(int idHook, LowProc lpfn, IntPtr hMod, uint threadId);
  [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int n, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] static extern bool UnhookWindowsHookEx(IntPtr h);
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);
  [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
  const int WH_KEYBOARD_LL = 13;
  static LowProc _proc;
  static IntPtr _hook = IntPtr.Zero;
  static Thread _thread;
  static long _lastTicks = 0;
  static int _lastVk = 0;
  static bool _lastInjected = false;
  static long _humanTicks = 0;
  static int _humanVk = 0;
  public static void Start(){
    if(_thread != null) return;
    _proc = HookProc;
    _thread = new Thread(delegate(){
      _hook = SetWindowsHookEx(WH_KEYBOARD_LL, _proc, GetModuleHandle(null), 0);
      MSG msg;
      while(GetMessage(out msg, IntPtr.Zero, 0, 0) != 0) { }
    });
    _thread.IsBackground = true;
    _thread.Start();
    Thread.Sleep(150);
  }
  public static void ResetHuman(){
    Interlocked.Exchange(ref _humanTicks, 0);
    _humanVk = 0;
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam){
    try {
      if(nCode >= 0){
        int msg = wParam.ToInt32();
        if(msg == 0x0100 || msg == 0x0104){
          KBDLLHOOKSTRUCT k = (KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(KBDLLHOOKSTRUCT));
          long now = DateTime.Now.Ticks;
          bool injected = (k.flags & 0x10) != 0 || (k.flags & 0x02) != 0;
          _lastTicks = now; _lastVk = k.vkCode; _lastInjected = injected;
          if(!injected){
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
  public static double SecondsSince(){
    long t = _lastTicks;
    if(t == 0) return 99999.0;
    return (DateTime.Now.Ticks - t) / 10000000.0;
  }
}
"@
}

# v1.8.4: the key list and the robot's own presses live here once, so the guard can run on EVERY
# check instead of only where a robot remembered to call it. Owner 24/11: "typing does not stop it".
$script:__bk_KbKeys = @(0x08,0x09,0x0D,0x1B,0x20,0x25,0x26,0x27,0x28,0x2D,0x2E,0x10,0x11,0x12) + @(0x30..0x39) + @(0x41..0x5A) + @(0x70..0x7B)
$script:__bk_SelfKeys = @{}
function Register-SelfKeys($keys){
  if(-not $keys){ return }
  $now = Get-Date
  $map = @{ '{TAB}'=0x09; '{ENTER}'=0x0D; '~'=0x0D; '{ESC}'=0x1B; '{BACKSPACE}'=0x08; '{DELETE}'=0x2E;
            '{UP}'=0x26; '{DOWN}'=0x28; '{LEFT}'=0x25; '{RIGHT}'=0x27; '{HOME}'=0x24; '{END}'=0x23 }
  $u = $keys.ToUpper()
  foreach($k in $map.Keys){ if($u.Contains($k.ToUpper())){ $script:__bk_SelfKeys[$map[$k]] = $now } }
  if($u.Contains('^')){ foreach($k in @(0x11,0xA2,0xA3)){ $script:__bk_SelfKeys[$k] = $now } }
  if($u.Contains('+')){ foreach($k in @(0x10,0xA0,0xA1)){ $script:__bk_SelfKeys[$k] = $now } }
  if($u.Contains('%')){ foreach($k in @(0x12,0xA4,0xA5)){ $script:__bk_SelfKeys[$k] = $now } }
  foreach($ch in $keys.ToCharArray()){
    if($ch -match '^[0-9A-Za-z]$'){ $script:__bk_SelfKeys[[int][char]([string]$ch).ToUpper()] = $now }
  }
}
if (-not $script:__bk_KbMark) { $script:__bk_KbMark = Get-Date }
try { if(-not $script:__bk_NoKeyboard){ [BkHook]::Start(); if([BkHook]::Installed){ Log 'keyboard hook installed - any key press that is not the robot own stops the run' } else { Log 'keyboard hook NOT installed - falling back to key-state polling' } } } catch { Log ('keyboard hook failed: ' + $_.Exception.Message) }

# Any human mouse move or button, from the moment the core loads until the run ends.
# Injected events (the robot's own mouse_event) and events inside Mark-OwnInput's window are ignored.
if(-not ('BkMouse' -as [type])){
  Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public class BkMouse {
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
  static long _humanBtnTicks = 0;
  static int _humanBtnMsg = 0;
  static int _humanBtnX = 0;
  static int _humanBtnY = 0;
  static long _humanMoveTicks = 0;
  static int _humanMoveX = 0;
  static int _humanMoveY = 0;
  static int _anchorX = 0;
  static int _anchorY = 0;
  static int _moveThreshold = 16;
  public static void Start(){
    if(_thread != null) return;
    _proc = HookProc;
    _thread = new Thread(delegate(){
      _hook = SetWindowsHookEx(WH_MOUSE_LL, _proc, GetModuleHandle(null), 0);
      MSG msg;
      while(GetMessage(out msg, IntPtr.Zero, 0, 0) != 0) { }
    });
    _thread.IsBackground = true;
    _thread.Start();
    Thread.Sleep(150);
  }
  public static void ResetHuman(int curX, int curY, int thresholdPx){
    _anchorX = curX; _anchorY = curY;
    _moveThreshold = thresholdPx > 4 ? thresholdPx : 16;
    Interlocked.Exchange(ref _humanBtnTicks, 0);
    Interlocked.Exchange(ref _humanMoveTicks, 0);
  }
  static IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam){
    try {
      if(nCode >= 0){
        int msg = wParam.ToInt32();
        if(msg == 0x0200 || msg == 0x0201 || msg == 0x0204 || msg == 0x0207 || msg == 0x020A || msg == 0x020B){
          MSLLHOOKSTRUCT m = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
          long now = DateTime.Now.Ticks;
          bool injected = (m.flags & 0x01) != 0 || (m.flags & 0x02) != 0;
          _lastTicks = now; _lastInjected = injected; _lastX = m.x; _lastY = m.y; _lastMsg = msg;
          if(!injected){
            if(msg == 0x0201 || msg == 0x0204 || msg == 0x0207 || msg == 0x020A || msg == 0x020B){
              _humanBtnMsg = msg; _humanBtnX = m.x; _humanBtnY = m.y;
              Interlocked.Exchange(ref _humanBtnTicks, now);
            } else if(msg == 0x0200){
              int dx = Math.Abs(m.x - _anchorX);
              int dy = Math.Abs(m.y - _anchorY);
              if(Math.Max(dx, dy) >= _moveThreshold){
                _humanMoveX = m.x; _humanMoveY = m.y;
                Interlocked.Exchange(ref _humanMoveTicks, now);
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
if (-not $script:__bk_MouseMark) { $script:__bk_MouseMark = Get-Date }
try { [BkMouse]::Start(); if([BkMouse]::Installed){ Log 'mouse hook installed - armed only after the 5s warning' } else { Log 'mouse hook NOT installed - falling back to cursor polling' } } catch { Log ('mouse hook failed: ' + $_.Exception.Message) }
if (-not $script:__bk_HumanGuardInit) {
  $script:__bk_HumanGuardArmed = $false
  $script:__bk_HumanGuardInit = $true
}
function Enable-HumanGuard {
  if ($script:__bk_HumanGuardArmed) { return }
  # Drop every key and mouse event that happened during the warning. Only input from this moment counts.
  $pos = [System.Windows.Forms.Cursor]::Position
  $script:__bk_KbMark = Get-Date
  $script:__bk_MouseMark = Get-Date
  $script:__bk_LastMouse = $pos
  try { if ('BkHook' -as [type]) { [BkHook]::ResetHuman() } } catch {}
  try { if ('BkMouse' -as [type]) { [BkMouse]::ResetHuman($pos.X, $pos.Y, $script:__bk_MouseLimitPx) } } catch {}
  $script:__bk_HumanGuardArmed = $true
  Log 'human guard armed - keyboard or mouse now stops the run'
}
$script:__bk_SelfUntilTicks = [long]0
function Test-Keyboard {
  if($script:__bk_NoKeyboard){ return }
  if (-not $script:__bk_HumanGuardArmed) { return }
  if([BkHook]::Installed){
    $ht = [BkHook]::HumanTicks
    if($ht -gt $script:__bk_KbMark.Ticks){
      $vk = [BkHook]::HumanVk
      Stop-Human ("keyboard key pressed vk=0x" + ('{0:X2}' -f $vk)) 9
    }
    return
  }
  # v1.13.0: when the hook is not installed the polling path had no self-input window at all, so
  # the robot's own ALT+menu chord read as a human key press. Same rule, both paths.
  if($script:__bk_SelfUntilTicks -gt (Get-Date).Ticks){ return }
  if($null -eq $script:__bk_KbBaseline){ $script:__bk_KbBaseline = @(); foreach($vk in @(0x08,0x09,0x0D,0x1B,0x20,0x25,0x26,0x27,0x28)+@(0x30..0x39)+@(0x41..0x5A)){ if([BkKb]::Down($vk)){ $script:__bk_KbBaseline += $vk } }; if($script:__bk_KbBaseline.Count -gt 0){ Log ('keyboard baseline: keys already down at start = ' + ($script:__bk_KbBaseline -join ',')) } }
  $now = Get-Date
  $hit = 0
  foreach($k in $script:__bk_KbKeys){
    if([BkKb]::Down($k)){
      if($script:__bk_KbBaseline -contains $k){ continue }
      $t = $script:__bk_SelfKeys[$k]
      if($t -and (($now - $t).TotalSeconds -lt 2)){ continue }
      $hit = $k; break
    }
  }
  if($hit -eq 0){ return }
  Start-Sleep -Milliseconds 120
  if([BkKb]::Down($hit)){ Stop-Human ("keyboard key pressed vk=0x" + ('{0:X2}' -f $hit)) 9 }
}
function Stop-Human($reason, $code){
  if ($script:__bk_Stopping) { exit $code }
  $script:__bk_Stopping = $true
  try { Release-StuckKeys } catch {}
  Log "STOPPED: $reason"
  # v1.17.0 (owner 28/11/2026: "I touched the keyboard and got no alert, or it was too short"):
  # a stop used to be a log line only - the banner closed with the run and the person at the PC
  # never saw why. The stop notice now replaces the banner text, stays topmost for 5 seconds
  # (NOA_STOP_SECONDS overrides) and counts down, so it is impossible to miss.
  try {
    if($script:__bk_BannerForm -and -not $script:__bk_BannerForm.IsDisposed){
      try { $script:__bk_BannerTitleLbl.Text = ([char]0x05D4 + [char]0x05E8 + [char]0x05D5 + [char]0x05D1 + [char]0x05D5 + [char]0x05D8 + ' ' + [char]0x05E0 + [char]0x05E2 + [char]0x05E6 + [char]0x05E8) } catch {}
      try { $script:__bk_BannerStage.Text = ([char]0x05D0 + [char]0x05D9 + [char]0x05DF + ' ' + [char]0x05DC + [char]0x05D2 + [char]0x05E2 + [char]0x05EA + ' ' + [char]0x05D1 + [char]0x05DE + [char]0x05E7 + [char]0x05DC + [char]0x05D3 + [char]0x05D4 + ' ' + [char]0x05D5 + [char]0x05D1 + [char]0x05E2 + [char]0x05DB + [char]0x05D1 + [char]0x05E8 + ' ' + [char]0x05D1 + [char]0x05D6 + [char]0x05DE + [char]0x05DF + ' ' + [char]0x05E9 + [char]0x05D4 + [char]0x05E8 + [char]0x05D5 + [char]0x05D1 + [char]0x05D5 + [char]0x05D8 + ' ' + [char]0x05E2 + [char]0x05D5 + [char]0x05D1 + [char]0x05D3) } catch {}
      try { [BkTop]::TopMost($script:__bk_BannerForm.Handle) } catch {}
    }
  } catch {}
  $secs = 0
  if($env:NOA_STOP_SECONDS){ try { $secs = [Math]::Max(0, [int]$env:NOA_STOP_SECONDS) } catch {} }
  for($i=$secs; $i -gt 0; $i--){
    try { if($script:__bk_BannerForm -and -not $script:__bk_BannerForm.IsDisposed){ $script:__bk_BannerSubjectLbl.Text = $reason + '  |  ' + $i + ' ' + $script:__bk_WSec } } catch {}
    Wait-Pump 1000
  }
  # Immediate banner dismissal and immediate exit when user touches mouse/keyboard.
  try { Hide-Banner } catch {}
  try { if($script:__bk_BannerForm -and -not $script:__bk_BannerForm.IsDisposed){ $script:__bk_BannerForm.Close(); $script:__bk_BannerForm.Dispose() } } catch {}
  exit $code
}
# R2 - identical for every robot, cannot be disabled by a switch
# R3 - keys only ever go to the NOA process
function Test-NoaKeyboardWindow([IntPtr]$h){
  # Call only after verifying the foreground window belongs to the current NOA process.
  if(-not [NOACore]::IsWindowVisible($h)){ return $false }
  if($h -eq $script:__bk_NoaFocusHwnd){ return $true }
  # The untitled FNWNS3 status strip is not a keyboard destination. The named export
  # dialog can share that class, so identify the window by its title, not its dimensions.
  return (-not [string]::IsNullOrWhiteSpace((Get-NoaTitle $h)))
}
function Test-NoaFocus(){
  $fg = [NOACore]::GetForegroundWindow()
  if($fg -eq [IntPtr]::Zero){ return $false }
  $fgpid = [uint32]0
  [void][NOACore]::GetWindowThreadProcessId($fg, [ref]$fgpid)
  if($fgpid -eq 0){ return $false }
  if($fgpid -eq $script:__bk_NoaPid){
    if(Test-NoaKeyboardWindow $fg){ return $true }
    Log ('focus gate: foreground is not a visible, identified NOA keyboard window hwnd=' + $fg.ToInt64())
    return $false
  }
  # v1.11.3: NOA restarted after its exit dialogs - the stored pid is dead, refresh it once
  $live = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
  if($live -and ([uint32]$live.Id -ne $script:__bk_NoaPid)){
    Log ('focus gate: NOA pid changed ' + $script:__bk_NoaPid + ' -> ' + $live.Id + ' - refreshing identity')
    Set-NoaIdentity $live
    if($fgpid -eq [uint32]$live.Id){ return (Test-NoaKeyboardWindow $fg) }
  }
  return $false
}
function Restore-Focus(){
  # v1.14.0: raw SetForegroundWindow is refused whenever another app owns the foreground, and the
  # run then typed into nothing. Front() taps ALT and attaches the thread input first, and the
  # strict focus test decides whether the restore really worked.
  $liveP = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
  if($liveP -and ([uint32]$liveP.Id -ne $script:__bk_NoaPid)){ Set-NoaIdentity $liveP }
  $h = $script:__bk_NoaFocusHwnd
  if($h -eq [IntPtr]::Zero -and $liveP){ $h = Get-NoaMainHandle $liveP; if($h -ne [IntPtr]::Zero){ $script:__bk_NoaFocusHwnd = $h } }
  if($h -eq [IntPtr]::Zero){ Log 'restore-focus: no NOA main window handle - cannot restore'; return $false }
  $fg = [NOACore]::GetForegroundWindow()
  if($fg -ne [IntPtr]::Zero -and $fg -ne $h){
    $fgpid = [uint32]0
    [void][NOACore]::GetWindowThreadProcessId($fg, [ref]$fgpid)
    if($fgpid -ne $script:__bk_NoaPid){
      Log "restore-focus: foreground belongs to pid=$fgpid - bringing NOA forward without touching it"
    }
  }
  Mark-OwnInput 1500
  try { [void][BkNoaWin]::Front($h); Start-Sleep -Milliseconds 250 } catch { Log ('restore-focus: Front failed: ' + $_.Exception.Message) }
  [void][NOACore]::ShowWindow($h, 9); Start-Sleep -Milliseconds 200
  [void][NOACore]::SetForegroundWindow($h); Start-Sleep -Milliseconds 250
  # our own ALT keystroke changed LastInput - rebaseline so the human guard does not read it as a person
  Mark-Self
  $ok = Test-NoaFocus
  if(-not $ok){
    try {
      $f2 = [NOACore]::GetForegroundWindow()
      Log ('restore-focus: still not focused - fg hwnd=' + $f2.ToInt64() + ' cls=' + [BkNoaWin]::Cls($f2) + ' rect=' + [BkNoaWin]::Rect($f2) + ' main=' + $h.ToInt64())
    } catch {}
  }
  return $ok
}
function Assert-NoaForeground($why){
  if(Test-NoaFocus){ return $true }
  Log "focus gate: foreground is not NOA before '$why' - strong restore"
  if(Restore-Focus){ return $true }
  Start-Sleep -Milliseconds 400
  if(Restore-Focus){ Log 'focus gate: restored on the second attempt'; return $true }
  Log "ERROR: refusing to send keys into a foreign window ('$why')"
  return $false
}
# the ONLY way a robot may press a key
# v1.8.9: physical key presses belong here too. keybd_event looks exactly like a human key to the
# hook, so every physical press declares its own window first. A robot must never call keybd_event
# itself - the guard cannot tell it apart from the owner.
function Phys-Key([byte]$vk){
  Test-Human
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds(900).Ticks
  [NOACore]::keybd_event($vk,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 70
  [NOACore]::keybd_event($vk,0,2,[UIntPtr]::Zero); Wait-Pump 60
}
function Alt-Phys-Key([byte]$vk){
  Test-Human
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds(1300).Ticks
  [NOACore]::keybd_event(0x12,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 90
  [NOACore]::keybd_event($vk,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 70
  [NOACore]::keybd_event($vk,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 70
  [NOACore]::keybd_event(0x12,0,2,[UIntPtr]::Zero); Wait-Pump 60
}
function Ctrl-Phys-Key([byte]$vk){
  Test-Human
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds(1300).Ticks
  [NOACore]::keybd_event(0x11,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 80
  [NOACore]::keybd_event($vk,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 80
  [NOACore]::keybd_event($vk,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 80
  [NOACore]::keybd_event(0x11,0,2,[UIntPtr]::Zero); Wait-Pump 60
}
function Alt-Key(){
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds(700).Ticks
  [NOACore]::keybd_event(0x12,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 60
  [NOACore]::keybd_event(0x12,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 60
}
# v1.8.12: form diagnostics in the core. When a field refuses the text, the control tree
# answers why (wrong control, read-only, hidden) - no guessing from screenshots.
function Dump-FormControls($root, [string]$tag = 'form'){
  try {
    $kids = [BkNoaWin]::Children($root)
    Log ('DUMP ' + $tag + ' root=' + $root.ToInt64() + ' children=' + $kids.Count)
    $i = 0
    foreach($h in $kids){
      $i++
      $cls = ''; $tx = ''; $en = ''; $vis = ''
      try { $cls = [BkNoaWin]::Cls($h) } catch {}
      try { $tx = [NOACore]::Text($h) } catch {}
      try { $en = [BkNoaWin]::IsWindowEnabled($h) } catch {}
      try { $vis = [BkNoaWin]::IsWindowVisible($h) } catch {}
      Log ('  [' + $i + '] h=' + $h.ToInt64() + ' cls=' + $cls + ' vis=' + $vis + ' en=' + $en + ' rect=' + [BkNoaWin]::Rect($h) + " txt='" + $tx + "'")
    }
  } catch { Log ('DUMP failed: ' + $_.Exception.Message) }
}
function Mark-OwnInput([int]$ms = 1200){ $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds($ms).Ticks }
# Front taps ALT to steal the foreground, which the keyboard hook cannot tell from a human.
# Every foreground switch therefore declares itself first.
function Front-Win($h){
  # v1.14.0: a handle written inside a double-quoted string ("[IntPtr]$p.MainWindowHandle") reaches
  # here as text and used to throw "cannot convert System.String to IntPtr", which silently left NOA
  # in the background. A bad handle is now logged and ignored, never thrown.
  Mark-OwnInput 1800
  $hw = [IntPtr]::Zero
  if($h -is [IntPtr]){ $hw = $h }
  else {
    try { $hw = [IntPtr]([int64](("" + $h).Trim())) } catch { Log ('Front-Win: bad handle "' + $h + '" - ignored'); return }
  }
  if($hw -eq [IntPtr]::Zero){ Log 'Front-Win: zero handle - ignored'; return }
  try { [void][BkNoaWin]::Front($hw) } catch { Log ('Front-Win failed: ' + $_.Exception.Message) }
}
function Send($keys, $ms = 400){
  Test-Human
  if(-not (Assert-NoaForeground 'keystroke')){ exit 13 }
  Register-SelfKeys $keys
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds($ms + 800).Ticks
  [System.Windows.Forms.SendKeys]::SendWait($keys)
  Wait-Pump $ms
}
function Send-AltMenu($letter, $letter2, [int]$ms = 900){
  Test-Human
  if(-not (Assert-NoaForeground 'menu')){ exit 13 }
  $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds($ms + 1500).Ticks
  [System.Windows.Forms.SendKeys]::SendWait('%' + $letter)
  Wait-Pump 350
  [System.Windows.Forms.SendKeys]::SendWait($letter2)
  Wait-Pump $ms
}
function Wait-Safe($sec){
  $end = (Get-Date).AddSeconds($sec)
  while((Get-Date) -lt $end){ Start-Sleep -Milliseconds 250; try { [System.Windows.Forms.Application]::DoEvents() } catch {}; Test-Human }
}
# R4 - text into a control handle with read-back
# R4 - the ONLY way text enters a control.
# The text is delivered with WM_SETTEXT, not by keystrokes: keystrokes depend on the Windows keyboard
# layout, which is exactly what turned Hebrew into gibberish in the NOA filter box. WM_SETTEXT is
# layout-independent, so it can never produce garbage. Read-back with WM_GETTEXT proves it landed.
# Type into whatever control currently has the caret, without touching the keyboard layout.
# Falls back to keystrokes only if the direct write does not verify, so behaviour never regresses.
function Type-Focused($text){
  $h = [NOACore]::FocusedHandle()
  if($h -ne [IntPtr]::Zero){
    if(Set-ControlText $h $text){ return $true }
    Log 'type-focused: direct write failed, falling back to keystrokes'
  }
  Send $text 150
  return $true
}
function Set-ControlText($control, $text){
  if(-not (Test-Handle $control)){ Log 'typing: no control handle'; return $false }
  [void][NOACore]::SetText($control, '')
  Start-Sleep -Milliseconds 150
  [void][NOACore]::SetText($control, $text)
  Start-Sleep -Milliseconds 400
  $got = [NOACore]::Text($control)
  if($got -match [regex]::Escape($text)){
    Log ("typing: control holds '" + $got + "' (WM_SETTEXT)")
    return $true
  }
  Log ("typing: WM_SETTEXT did not stick ('" + $got + "') - falling back to keystrokes")
  if(-not [NOACore]::FocusIt($control)){ Log 'typing: focus on the control failed' }
  Start-Sleep -Milliseconds 250
  Send '^a' 150
  Send $text 600
  Start-Sleep -Milliseconds 400
  $got = [NOACore]::Text($control)
  Log ("typing: control now holds '" + $got + "' (keystrokes)")
  return ($got -match [regex]::Escape($text))
}
# PowerShell turns a returned IntPtr.Zero into $null, and $null -ne [IntPtr]::Zero is TRUE -
# every handle test must go through this helper, never through -eq [IntPtr]::Zero.
function Test-Handle($h){ return ($h -is [IntPtr] -and $h.ToInt64() -ne 0) }
function Save-Diag($tag){
  try {
    $dir = $script:BakaiLogDir
    if (-not $dir) { $dir = 'C:\BakAI2_Data\logs' }
    $dir = Join-Path $dir '_robot_test'
    New-Item -ItemType Directory -Force $dir | Out-Null
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size)
    $f = Join-Path $dir ("diag_" + (Get-Date).ToString('HHmmss') + "_" + $tag + ".png")
    $bmp.Save($f,[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    Log "DIAG screenshot: $f"
  } catch { Log "DIAG screenshot failed: $($_.Exception.Message)" }
}
# R1 - farm identity only (standard section 1)
function Get-BakaiFarmGuardPath {
  if ($script:BakaiFarmGuard -and (Test-Path -LiteralPath $script:BakaiFarmGuard)) { return $script:BakaiFarmGuard }
  $local = Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1'
  if (Test-Path -LiteralPath $local) { return $local }
  return $null
}
function Assert-Identity(){
  $guard = Get-BakaiFarmGuardPath
  if(-not $guard){ Log 'ERROR: Bakai_FarmGuard.ps1 not found - refusing to touch NOA (exit 8)'; exit 8 }
  . $guard
  $null = Assert-BakaiFarm -Quiet
}
# R1 - farm identity, then attach to NOA
function Connect-Noa(){
  if (Get-Command Enable-HumanGuard -ErrorAction SilentlyContinue) { Enable-HumanGuard }
  $guard = Get-BakaiFarmGuardPath
  if(-not $guard){ Log 'ERROR: Bakai_FarmGuard.ps1 not found - refusing to touch NOA (exit 8)'; exit 8 }
  . $guard
  $null = Assert-BakaiFarm -Quiet
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  if(-not $p){
    Log 'section 3: noa.exe is closed - starting it and waiting for the password dialog'
    $null = Start-NoaFront
    $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  }
  if(-not $p){ Log 'ERROR: noa.exe could not be started (exit 1)'; exit 1 }
  [void][NOACore]::ShowWindow($p.MainWindowHandle, 9)
  [void][NOACore]::SetForegroundWindow($p.MainWindowHandle)
  Start-Sleep -Milliseconds 800
  $script:__bk_NoaFocusHwnd = $p.MainWindowHandle
  $script:__bk_NoaPid = [uint32]$p.Id
  Mark-Self
  Log "NOA attached (PID $($p.Id))"
  return $p
}
# The standard entry point every export robot calls (sections 1-3):
#   identity -> banner -> init. Nothing else may run before the banner is on screen.
function Start-NoaSession($subject, $rangeText, $stages){
  # Rule 7 (owner 24/11/2026): stages 1-4 - identity, banner, NOA startup, window cleanup with its hard
  # gate - are ONE shared procedure. Every robot, export or data entry, starts with this single call and
  # holds no private copy of it. A fix made here reaches every robot on every farm.
  Log ("=== " + $subject + " | core " + $script:__bk_CoreVersion + " ===")
  Assert-Identity
  # v1.18.0 (#908, owner-approved 29/11/2026): the banner is a precondition, not a decoration.
  # A run without a banner is a run the owner cannot see or stop, so it must not touch the UI.
  # Fail closed HERE - before any NOA window, key or click - and say so in the log.
  if(-not (Show-Banner $subject $rangeText $stages)){
    Log 'ERROR: the banner could not be shown - refusing to touch NOA (exit 20)'
    try { Save-Diag 'banner_unavailable' } catch {}
    try { Hide-Banner } catch {}
    exit 20
  }
  $__confirmScript = Join-Path $PSScriptRoot 'Bakai2_ConfirmDialog.ps1'
  if (Test-Path -LiteralPath $__confirmScript) { . $__confirmScript }
  if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
    if (-not (Invoke-BakaiPreRunApproval -Subject ($subject + ' ' + $rangeText) -WaitSeconds 10 -ApproveGraceSeconds 2)) {
      Log 'Pre-run confirmation rejected/postponed or user active during 10s warning (exit 9)'
      try { Hide-Banner } catch {}
      exit 9
    }
  } else {
    Wait-Pump 10000
  }
  Enable-HumanGuard
  Set-Stage 1 $stages.Count (([char]0x05D1).ToString() + [char]0x05D3 + [char]0x05D9 + [char]0x05E7 + [char]0x05EA + ' ' + [char]0x05D6 + [char]0x05D4 + [char]0x05D5 + [char]0x05EA)
  $p = Enter-NoaReady
  if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
  return $p
}
function Start-NoaExport($subject, $rangeText, $stages){
  $p = Start-NoaSession $subject $rangeText $stages
  Clear-StaleExcel
  # 23/11/2026: a leftover Excel שמירה בשם dialog eats the export keystrokes (measured at Avidan).
  # At this point nothing has been saved in this run, so closing it is allowed.
  try { if(Get-Command Close-StaleSaveDialog -ErrorAction SilentlyContinue){ [void](Close-StaleSaveDialog 'שמירה בשם' 2) } } catch { Log ('save dialog check failed: ' + $_.Exception.Message) }
  if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
  return $p
}
# close export workbooks a previous run left open - they steal the foreground (18/11 incident)
function Clear-StaleExcel(){
  # 22/11/2026: a robot closed an Excel window that was NOT left by a robot (owner report).
  # Rule now: only an untouched, never-saved workbook named exactly hoveretN / BookN may be closed.
  # Anything with a date range in its name is a saved report, and a foreign app window is never touched.
  $n = 0
  $apps = New-Object System.Collections.Generic.List[object]
  try {
    $rotApp = [Runtime.InteropServices.Marshal]::GetActiveObject('Excel.Application')
    if($rotApp){ [void]$apps.Add($rotApp) }
  } catch {}
  if(-not ('BkExcelProbe' -as [type])){
    try {
      Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
public class BkExcelProbe {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, EnumProc fn, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int m);
  [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwId, ref Guid riid, [MarshalAs(UnmanagedType.IDispatch)] out object ppv);
  public static object AppFromMain(IntPtr mainHwnd) {
    if (mainHwnd == IntPtr.Zero) return null;
    IntPtr desk = IntPtr.Zero;
    EnumChildWindows(mainHwnd, (h, _) => {
      var sb = new System.Text.StringBuilder(64);
      GetClassName(h, sb, 64);
      if (sb.ToString() == "EXCEL7") { desk = h; return false; }
      return true;
    }, IntPtr.Zero);
    if (desk == IntPtr.Zero) return null;
    Guid g = new Guid("00020400-0000-0000-C000-000000000046");
    object obj = null;
    if (AccessibleObjectFromWindow(desk, 0xFFFFFFF0u, ref g, out obj) == 0 && obj != null) return obj;
    return null;
  }
}
"@ -ErrorAction SilentlyContinue
    } catch {}
  }
  if(('BkExcelProbe' -as [type])){
    foreach($ep in @(Get-Process -Name EXCEL -ErrorAction SilentlyContinue)){
      if($ep.MainWindowHandle -eq [IntPtr]::Zero){ continue }
      try {
        $winObj = [BkExcelProbe]::AppFromMain($ep.MainWindowHandle)
        if($winObj -and $winObj.Application){ [void]$apps.Add($winObj.Application) }
      } catch {}
    }
  }
  $seenWb = @{}
  foreach($xlApp in $apps){
    if(-not $xlApp){ continue }
    foreach($wb in @($xlApp.Workbooks)){
      $nm = ''; $pth = 'x'
      try { $nm = [string]$wb.Name; $pth = [string]$wb.Path } catch { continue }
      if($seenWb.ContainsKey($nm)){ continue }
      $seenWb[$nm] = $true
      if($nm -match '^(\u05D7\u05D5\u05D1\u05E8\u05EA|Book)\s*\d+$' -and [string]::IsNullOrEmpty($pth)){
        try { $wb.Close($false); $n++; Log ('stale workbook closed: ' + $nm) } catch {}
      }
    }
  }
  if($n -eq 0){ Log 'stale excel: none to close' }
}

# ---------------------------------------------------------------------------
# Restore every function the robot defined before it dot-sourced the core.
foreach($__k in @($script:__bk_preCore.Keys)){
  Set-Item -Path ("function:global:" + $__k) -Value $script:__bk_preCore[$__k] -ErrorAction SilentlyContinue
  Write-Host ("core compat: kept the robot's own " + $__k)
}
# ---------------------------------------------------------------------------


# ---- Focus-NoaGrid (added 22/11/2026): the report grid, not the NOA frame, receives the export shortcut
function Focus-NoaGrid {
  param($procObj)
  try {
    if(-not ('BkGridFocus' -as [type])){
      Add-Type -TypeDefinition @"
using System; using System.Text; using System.Runtime.InteropServices;
public class BkGridFocus {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
  [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
    public int cbSize; public int flags; public IntPtr hwndActive; public IntPtr hwndFocus;
    public IntPtr hwndCapture; public IntPtr hwndMenuOwner; public IntPtr hwndMoveSize; public IntPtr hwndCaret;
    public int rcCaretLeft; public int rcCaretTop; public int rcCaretRight; public int rcCaretBottom;
  }
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr p);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint tid, ref GUITHREADINFO gi);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  // v1.21.1 (#909, measured 320013 29/11/2026 11:32): GetCurrentThreadId lives in
  // kernel32.dll. Declared against user32 it threw "Unable to find an entry point" on
  // every call, so Focus-NoaGrid could never confirm the grid and exports died at 43.
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  public static IntPtr Grid = IntPtr.Zero;
  public static long GridArea = 0;
  public static void Find(IntPtr main){
    Grid = IntPtr.Zero; GridArea = 0;
    EnumChildWindows(main, delegate(IntPtr h, IntPtr l){
      var sb = new StringBuilder(64); GetClassNameW(h, sb, 64);
      if(!sb.ToString().StartsWith("pbdw")) return true;
      RECT r; if(!GetWindowRect(h, out r)) return true;
      long a = (long)(r.Right - r.Left) * (long)(r.Bottom - r.Top);
      if(a > GridArea){ GridArea = a; Grid = h; }
      return true;
    }, IntPtr.Zero);
  }
  public static IntPtr FocusedOf(uint tid){
    GUITHREADINFO gi = new GUITHREADINFO();
    gi.cbSize = Marshal.SizeOf(typeof(GUITHREADINFO));
    if(!GetGUIThreadInfo(tid, ref gi)) return IntPtr.Zero;
    return gi.hwndFocus;
  }
}
"@
    }
    $np = $procObj
    if(-not $np){ $np = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1 }
    if(-not $np){ return $false }
    $mainH = Get-NoaMainHandle $np
    [BkGridFocus]::Find($mainH)
    # v1.21.0 (#909, measured 320013 29/11/2026 10:12): the title gate passed and the run stopped at
    # exit 43 with no reason at all, because this path returned $false silently.
    Log ("grid focus: main=" + $mainH + " visible grids=" + (@(Get-NoaGrids $mainH).Count) +
         " chosen=" + [BkGridFocus]::Grid + " area=" + [BkGridFocus]::GridArea +
         " foreground=" + [BkGridFocus]::GetForegroundWindow())
    if([BkGridFocus]::Grid -eq [IntPtr]::Zero){ Log 'grid focus: no pbdw grid was found under the NOA frame'; return $false }
    $fpid = 0
    $fgT = [BkGridFocus]::GetWindowThreadProcessId([BkGridFocus]::GetForegroundWindow(), [ref]$fpid)
    $gridPid = 0
    $gridT = [BkGridFocus]::GetWindowThreadProcessId([BkGridFocus]::Grid, [ref]$gridPid)
    $my = [BkGridFocus]::GetCurrentThreadId()
    # v1.18.0 (#908): SetFocus works only on a window whose thread this thread is attached to.
    # Attaching to the foreground thread alone left the grid's own thread unattached, so the
    # SetFocus could silently fail (or the confirmation below read a stale focus). Attach to the
    # grid thread as well and verify through that same thread.
    [void][BkGridFocus]::AttachThreadInput($my, $fgT, $true)
    if($gridT -ne $fgT){ [void][BkGridFocus]::AttachThreadInput($my, $gridT, $true) }
    [void][BkGridFocus]::SetForegroundWindow((Get-NoaMainHandle $np))
    [void][BkGridFocus]::SetFocus([BkGridFocus]::Grid)
    if($gridT -ne $fgT){ [void][BkGridFocus]::AttachThreadInput($my, $gridT, $false) }
    [void][BkGridFocus]::AttachThreadInput($my, $fgT, $false)
    Start-Sleep -Milliseconds 150
    $gpid = 0
    $gtid = [BkGridFocus]::GetWindowThreadProcessId([BkGridFocus]::Grid, [ref]$gpid)
    $foc = [BkGridFocus]::FocusedOf($gtid)
    if($foc -ne [BkGridFocus]::Grid){
      Log ("grid focus NOT confirmed (area=" + [BkGridFocus]::GridArea + ", focus=" + $foc + ")")
      return $false
    }
    Log ("grid focus confirmed (area=" + [BkGridFocus]::GridArea + ")")
    return $true
  } catch { Log ('grid focus ERROR: ' + $_.Exception.Message); return $false }
}

# v1.18.0 (#908, owner-approved 29/11/2026): the export shortcut is read by the REPORT GRID, not by
# the NOA frame. Measured: the pbdw grid can be absent for T+1..3s after the report is shown (wait up
# to 15s for it), and Ctrl+E sent while the frame holds focus does nothing. One shared gate - a robot
# must never carry its own copy of this.
function Assert-NoaGridFocus {
  param($procObj, [int]$WaitSec = 15)
  $end = (Get-Date).AddSeconds($WaitSec)
  $grids = @()
  while($true){
    $main = Get-NoaMainHandle $procObj
    if($main -ne [IntPtr]::Zero){ $grids = @(Get-NoaGrids $main) }
    if($grids.Count -gt 0){ break }
    if((Get-Date) -ge $end){ break }
    Start-Sleep -Milliseconds 500
  }
  if($grids.Count -le 0){
    Log ('grid gate: no pbdw grid appeared within ' + $WaitSec + 's - the report is not on screen')
    return $false
  }
  # v1.21.0 (#909): a single attempt hid a transient. Three attempts, each one still requiring a
  # CONFIRMED focus - the guard is retried, never weakened: no confirmed focus = exit 43 as before.
  for($try = 1; $try -le 3; $try++){
    if(Focus-NoaGrid $procObj){ return $true }
    Log ('grid gate: focus attempt ' + $try + ' of 3 did not confirm the report grid')
    if($try -lt 3){ Start-Sleep -Milliseconds 900 }
  }
  Log 'grid gate: the report grid could not be focused - Ctrl+E would be ignored'
  return $false
}

# ---- step 1 and step 2 of the official process (added 22/11/2026, verified live) ----
# Start-NoaFront : NOA open, logged in, maximized, verified in the foreground.
# Close-NoaWindows : closes only NOA's own windows and dialogs (WM_CLOSE, never a keystroke).
if(-not ('BkNoaWin' -as [type])){
Add-Type -TypeDefinition @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkNoaWin {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr p);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, IntPtr extra);
  public static string Cls(IntPtr h){ var sb=new StringBuilder(64); GetClassNameW(h,sb,64); return sb.ToString(); }
  public static string Rect(IntPtr h){ RECT r; if(!GetWindowRect(h, out r)) return "?"; return r.Left + "," + r.Top + " " + (r.Right-r.Left) + "x" + (r.Bottom-r.Top); }
  public static List<IntPtr> TopWindows(uint pid){
    var res = new List<IntPtr>();
    EnumWindows(delegate(IntPtr h, IntPtr l){ uint p; GetWindowThreadProcessId(h, out p); if(p == pid && IsWindowVisible(h)) res.Add(h); return true; }, IntPtr.Zero);
    return res;
  }
  public static List<IntPtr> Children(IntPtr main){
    var res = new List<IntPtr>();
    EnumChildWindows(main, delegate(IntPtr h, IntPtr l){ if(IsWindowVisible(h)) res.Add(h); return true; }, IntPtr.Zero);
    return res;
  }
  public static int GridCount(IntPtr main){
    int n = 0;
    foreach(IntPtr h in Children(main)){ if(Cls(h).StartsWith("pbdw")) n++; }
    return n;
  }
  public static void Front(IntPtr h){
    if(IsIconic(h)) ShowWindow(h, 9);
    keybd_event(0x12, 0, 0, IntPtr.Zero); keybd_event(0x12, 0, 2, IntPtr.Zero);
    System.Threading.Thread.Sleep(300);
    uint fg; GetWindowThreadProcessId(GetForegroundWindow(), out fg);
    uint my = GetCurrentThreadId();
    AttachThreadInput(my, fg, true); SetForegroundWindow(h); AttachThreadInput(my, fg, false);
    System.Threading.Thread.Sleep(800);
  }
  public static IntPtr FindReportWindow(IntPtr main){
    foreach(IntPtr h in Children(main)){ if(Cls(h).StartsWith("FNWND") && GridCount(h) > 0) return h; }
    return IntPtr.Zero;
  }  public static bool IsFront(IntPtr h){ return GetForegroundWindow() == h; }
}
"@
}

# ---------------------------------------------------------------------------
# W257/W270 date readback gate (#909, 29/11/2026)
# MEASURED (320013, 29/11/2026 08:49): both W257 date boxes on screen were correct, the readback said
# the field was empty, and the run stopped at exit 41 before Show. The v55 readback called the robot's
# own SG::Text, which is GetWindowTextW - and Windows returns '' for a control owned by ANOTHER
# process. The same run logs the report filter box as '' although its Hebrew text really did filter the
# list, so the blindness is the read method, not the screen. The honest cross-process read is
# WM_GETTEXT through SendMessageTimeout (core rule R4), proven on NOA's own PBEDIT fields:
# noa_last.txt 04/11/2026 logs "TAB TAB TAB -> focus: PBEDIT | wmtext='04/11/26'", and
# NOA_Import_VetVisit v2.9 (29/10/2026) fixed the same "read-back was structurally blind" defect.
# Everything here only READS handles. Typing stays keyboard-only in the robot: nothing writes to NOA.
if(-not ('BkField' -as [type])){
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkField {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L; public int T; public int R; public int B; }
  [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
    public int cbSize; public int flags;
    public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
    public RECT rcCaret;
  }
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="GetWindowTextW")] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="SendMessageTimeoutW")] public static extern IntPtr SendMessageTimeoutW(IntPtr h, uint m, IntPtr w, StringBuilder l, uint f, uint t, out IntPtr r);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint tid, ref GUITHREADINFO g);
  public static string WmText(IntPtr h){
    var sb = new StringBuilder(512); IntPtr r = IntPtr.Zero;
    try { SendMessageTimeoutW(h, 0x000D, (IntPtr)512, sb, 0x0002, 1500, out r); } catch {}
    return sb.ToString();
  }
  public static string WinText(IntPtr h){ var sb = new StringBuilder(512); try { GetWindowTextW(h, sb, 512); } catch {} return sb.ToString(); }
  public static string Cls(IntPtr h){ var sb = new StringBuilder(64); GetClassName(h, sb, 64); return sb.ToString(); }
  public static int Id(IntPtr h){ return GetDlgCtrlID(h); }
  public static bool Vis(IntPtr h){ return IsWindowVisible(h); }
  public static RECT Box(IntPtr h){ RECT r; GetWindowRect(h, out r); return r; }
  public static int W(IntPtr h){ RECT r; GetWindowRect(h, out r); return r.R - r.L; }
  public static int H(IntPtr h){ RECT r; GetWindowRect(h, out r); return r.B - r.T; }
  public static string Rect(IntPtr h){ RECT r; GetWindowRect(h, out r); return r.L + "," + r.T + "," + (r.R-r.L) + "x" + (r.B-r.T); }
  public static List<IntPtr> Kids(IntPtr root){
    var o = new List<IntPtr>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){ o.Add(h); return true; }, IntPtr.Zero);
    return o;
  }
  public static IntPtr FocusOf(IntPtr any){
    uint pid; uint tid = GetWindowThreadProcessId(any, out pid);
    if(tid == 0) return IntPtr.Zero;
    var g = new GUITHREADINFO(); g.cbSize = Marshal.SizeOf(typeof(GUITHREADINFO));
    if(!GetGUIThreadInfo(tid, ref g)) return IntPtr.Zero;
    return g.hwndFocus;
  }
}
"@
}

# One field, read honestly. WM_GETTEXT first (the only cross-process read), GetWindowText as the
# documented secondary. Returns the digits NOA really holds and which method produced them.
function Read-NoaFieldText($h){
  if(-not (Test-Handle $h)){ return [pscustomobject]@{ Wm=''; Gwt=''; Digits=''; Method='nohandle' } }
  $wm = ''; $gt = ''
  try { $wm = [BkField]::WmText($h) } catch {}
  try { $gt = [BkField]::WinText($h) } catch {}
  $digits = ($wm -replace '\D',''); $method = 'WM_GETTEXT'
  if([string]::IsNullOrEmpty($digits)){ $digits = ($gt -replace '\D',''); $method = 'GetWindowText' }
  if([string]::IsNullOrEmpty($digits)){ $method = 'empty' }
  return [pscustomobject]@{ Wm=$wm; Gwt=$gt; Digits=$digits; Method=$method }
}

# The box that actually owns the keyboard. PowerBuilder realizes a real edit window only for the
# column that has focus, so this is the only box whose live text can be read at that moment.
# Read-only: handles and text are read, nothing is sent or written.
function Read-NoaFocusedDigits($dlg){
  $res = [pscustomobject]@{ Handle=[IntPtr]::Zero; Id=0; Class=''; Digits=''; IsEdit=$false }
  if(-not (Test-Handle $dlg)){ return $res }
  $foc = [IntPtr]::Zero
  try { $foc = [BkField]::FocusOf($dlg) } catch { return $res }
  if($foc -eq [IntPtr]::Zero){ return $res }
  $cls = ''
  try { $cls = [BkField]::Cls($foc) } catch {}
  $id = 0
  try { $id = [BkField]::Id($foc) } catch {}
  $r = Read-NoaFieldText $foc
  return [pscustomobject]@{ Handle=$foc; Id=$id; Class=$cls; Digits=$r.Digits; IsEdit=($cls -match '^(PBEDIT|Edit)$') }
}

# Every visible edit-like child of the dialog with its REAL geometry (GetWindowRect, not
# GetClientRect: a PBEDIT reports a 0x0 client rect and the old filter dropped the second box).
function Get-NoaDateFields($dlg){
  $out = @()
  if(-not (Test-Handle $dlg)){ return @() }
  foreach($h in @([BkField]::Kids($dlg))){
    try { if(-not [BkField]::Vis($h)){ continue } } catch { continue }
    $cls = [BkField]::Cls($h)
    if($cls -notmatch '^(PBEDIT|Edit)$'){ continue }
    $w = [BkField]::W($h); $hh = [BkField]::H($h)
    if($w -lt 20 -or $w -gt 400 -or $hh -lt 8 -or $hh -gt 40){ continue }
    $r = Read-NoaFieldText $h
    $out += [pscustomobject]@{ Handle=$h; Class=$cls; Id=[BkField]::Id($h); Rect=[BkField]::Rect($h);
                               Digits=$r.Digits; Method=$r.Method; Wm=$r.Wm; Gwt=$r.Gwt }
  }
  return @($out)
}

# --------------------------------------------------------------------------- #909 v58 role reads
# MEASURED (320013, 29/11/2026 09:07, job 6b0beb5c7041797995338193): typing the start date into the
# start box (id=10) makes PowerBuilder move the caret to the END box (id=11) at once. Reading "the box
# that owns the keyboard" therefore returned the end box's OLD value (291126) as if it were the start
# date, and a correct screen stopped at exit 41. MEASURED in the 08:10 run (6b0bde10b011abb848185428):
# reading each box by ITS OWN handle at typing time returned id=10='010422' id=11='070422'.
# So: a date value is only ever read from the handle of the box it was typed into, and the pair carries
# the role (start / end) it was read in. Read-only - nothing here sends a key or writes to NOA.
function Read-NoaDateBox($dlg, [IntPtr]$Box, [string]$Role = 'start'){
  $res = [pscustomobject]@{ Role=$Role; Handle=$Box; Id=0; Class=''; Digits=''; Method=''; IsDate=$false }
  if(-not (Test-Handle $Box)){ return $res }
  $id = 0; $cls = ''
  try { $id = [BkField]::Id($Box) } catch {}
  try { $cls = [BkField]::Cls($Box) } catch {}
  $r = Read-NoaFieldText $Box
  return [pscustomobject]@{ Role=$Role; Handle=$Box; Id=$id; Class=$cls; Digits=$r.Digits;
                            Method=$r.Method; IsDate=($cls -match '^(PBEDIT|Edit)$') }
}

# The date box that is not the known one: first from the dialog's own visible fields, then from the box
# that owns the keyboard. [IntPtr]::Zero means no second box can be named - the role gate then refuses
# instead of guessing (a guess is how 291126 reached the gate).
function Get-NoaOtherDateBox($dlg, [IntPtr]$Known){
  foreach($f in @(Get-NoaDateFields $dlg)){ if($f.Handle -ne $Known){ return $f.Handle } }
  $foc = [IntPtr]::Zero
  try { $foc = [BkField]::FocusOf($dlg) } catch {}
  if($foc -ne [IntPtr]::Zero -and $foc -ne $Known){
    $cls = ''
    try { $cls = [BkField]::Cls($foc) } catch {}
    if($cls -match '^(PBEDIT|Edit)$'){ return $foc }
  }
  return [IntPtr]::Zero
}

# The pair: the start value from the start box's own handle, the end value from the end box's own
# handle. $StartFallback is that same start box's own reading taken right after the start date was
# typed - PowerBuilder can stop realising a column later in the dialog's life (measured at gate time),
# so the typing-time reading of the SAME box is kept. It is never used for the end box.
function Capture-NoaDatePair($dlg, [IntPtr]$StartBox, [IntPtr]$EndBox, [string]$StartFallback = ''){
  $a = Read-NoaDateBox $dlg $StartBox 'start'
  $b = Read-NoaDateBox $dlg $EndBox 'end'
  $s = ([string]$a.Digits) -replace '\D',''
  if([string]::IsNullOrEmpty($s)){ $s = ([string]$StartFallback) -replace '\D','' }
  $same = ($StartBox -eq $EndBox) -or ($StartBox -eq [IntPtr]::Zero) -or ($EndBox -eq [IntPtr]::Zero)
  return [pscustomobject]@{ Start=$s; End=(([string]$b.Digits) -replace '\D','');
                            StartId=$a.Id; EndId=$b.Id; StartHandle=$StartBox; EndHandle=$EndBox;
                            StartFrom=($(if([string]::IsNullOrEmpty($a.Digits)){'fallback'}else{'box'}));
                            Same=[bool]$same }
}

# THE ROLE DECISION - pure, no Windows calls, so Test-W257Gate.ps1 can run the shipped code.
# Ok only when the two values came from two DIFFERENT boxes and together are exactly the requested
# range: start box = from and end box = to ('pair'), or the proven RTL order ('pair-rtl' - the left/
# right order of the boxes is not a measured fact). One box holding the whole 12 digits is the other
# measured shape. Empty, half-read, same box, or any value that is not the requested range: refused.
function Test-NoaDateRoleValues {
  param([string]$StartDigits, [string]$EndDigits, [string]$FromDigits, [string]$ToDigits,
        [bool]$SameBox = $false)
  if($FromDigits -notmatch '^[0-9]{6}$' -or $ToDigits -notmatch '^[0-9]{6}$'){
    return [pscustomobject]@{ Ok=$false; Reason='badparam'; Got=@() }
  }
  $s = ([string]$StartDigits) -replace '\D',''
  $e = ([string]$EndDigits) -replace '\D',''
  $want = '' + $FromDigits + $ToDigits
  if($s.Length -eq 12 -and $s -eq $want -and $e.Length -eq 0){
    return [pscustomobject]@{ Ok=$true; Reason='single-12'; Got=@($s) }
  }
  if($SameBox){ return [pscustomobject]@{ Ok=$false; Reason='samebox'; Got=@($s,$e) } }
  if($s.Length -ne 6 -or $e.Length -ne 6){
    return [pscustomobject]@{ Ok=$false; Reason='incomplete'; Got=@($s,$e) }
  }
  if($s -eq $FromDigits -and $e -eq $ToDigits){
    return [pscustomobject]@{ Ok=$true; Reason='pair'; Got=@($s,$e) }
  }
  if($s -eq $ToDigits -and $e -eq $FromDigits){
    return [pscustomobject]@{ Ok=$true; Reason='pair-rtl'; Got=@($s,$e) }
  }
  return [pscustomobject]@{ Ok=$false; Reason='wrong'; Got=@($s,$e) }
}

# The logging wrapper the robot calls before the shared date gate. False = do NOT press Show.
function Assert-NoaDateRoles($pair, [string]$FromDigits, [string]$ToDigits, [string]$Tag = 'W257'){
  $chk = Test-NoaDateRoleValues -StartDigits $pair.Start -EndDigits $pair.End `
           -FromDigits $FromDigits -ToDigits $ToDigits -SameBox ([bool]$pair.Same)
  Log ("{0} date roles: start box id={1} holds '{2}' (from {3}), end box id={4} holds '{5}' (same box: {6})" -f `
        $Tag, $pair.StartId, $pair.Start, $pair.StartFrom, $pair.EndId, $pair.End, $pair.Same)
  if($chk.Ok){ Log ("{0} date roles confirmed ({1})" -f $Tag, $chk.Reason); return $true }
  Log ("{0} date roles FAILED - wanted the range {1}/{2}, the two boxes held [{3}] (reason {4})" -f `
        $Tag, $FromDigits, $ToDigits, (@($chk.Got) -join '|'), $chk.Reason)
  return $false
}

# THE DECISION - pure, no Windows calls, so it can be tested offline (Test-W257Gate.ps1).
# Two shapes are accepted, both real UI shapes of this dialog:
#   * ONE field holding the whole range as 12 digits (ddmmyy start + ddmmyy end), or
#   * TWO fields holding 6 digits each whose pair equals exactly {from, to} - in any order, because
#     the form is RTL and the left/right order of the boxes is NOT a measured fact.
# Empty, half-read, a different range, a stray extra date field: all FAIL (fail closed).
function Test-NoaDateValues {
  param([string[]]$Texts, [string]$FromDigits, [string]$ToDigits)
  # A caller that does not hand in two 6-digit ddmmyy values cannot be verified - refuse, never guess.
  if($FromDigits -notmatch '^[0-9]{6}$' -or $ToDigits -notmatch '^[0-9]{6}$'){
    return [pscustomobject]@{ Ok=$false; Reason='badparam'; Got=@() }
  }
  $want = '' + $FromDigits + $ToDigits
  $got = @()
  foreach($x in @($Texts)){
    $d = ([string]$x) -replace '\D',''
    if($d.Length -gt 0){ $got += $d }
  }
  if($got.Count -eq 0){ return [pscustomobject]@{ Ok=$false; Reason='empty'; Got=@() } }
  if($got.Count -eq 1 -and $got[0] -eq $want){ return [pscustomobject]@{ Ok=$true; Reason='single-12'; Got=$got } }
  $six = @($got | Where-Object { $_.Length -eq 6 })
  if($six.Count -eq 2){
    $a = (@($six) | Sort-Object) -join ','
    $b = (@($FromDigits, $ToDigits) | Sort-Object) -join ','
    if($a -eq $b){ return [pscustomobject]@{ Ok=$true; Reason='pair'; Got=$got } }
  }
  return [pscustomobject]@{ Ok=$false; Reason='wrong'; Got=$got }
}

# Full inventory of a dialog: every visible child, its real rect, both readings, and where the
# keyboard focus is. Written on a gate failure and in -ProbeDates mode - one line set that settles
# the question without another guessing round.
function Show-NoaFieldInventory($dlg, [string]$Tag = 'W257'){
  if(-not (Test-Handle $dlg)){ Log ($Tag + ' inventory: no dialog handle'); return }
  $foc = [IntPtr]::Zero
  try { $foc = [BkField]::FocusOf($dlg) } catch {}
  Log ("{0} inventory: dialog '{1}' focus={2}" -f $Tag, (Get-NoaTitle $dlg), $foc)
  foreach($h in @([BkField]::Kids($dlg))){
    try { if(-not [BkField]::Vis($h)){ continue } } catch { continue }
    $mark = ''
    if($foc -ne [IntPtr]::Zero -and $h -eq $foc){ $mark = ' <== FOCUS' }
    Log ("{0} child {1} id={2} {3} WM_GETTEXT='{4}' GetWindowText='{5}'{6}" -f $Tag, [BkField]::Cls($h), [BkField]::Id($h), [BkField]::Rect($h), [BkField]::WmText($h), [BkField]::WinText($h), $mark)
  }
}

# The gate the robot calls before Show. False means: do NOT press Show, do NOT export.
function Assert-NoaDateRange($dlg, [string]$FromDigits, [string]$ToDigits, [string]$Tag = 'W257', [int]$Tries = 3, [string[]]$Observed = @()){
  $fields = @(); $check = $null
  for($i = 1; $i -le $Tries; $i++){
    $fields = @(Get-NoaDateFields $dlg)
    # v1.20.0 (#909, measured 320013 29/11/2026 09:48): a correct start date can be unreadable at gate
    # time because PowerBuilder keeps an edit window only for the focused column. The robot therefore
    # reads each date from its own box right after typing it and hands the values in as $Observed.
    # Observed and live reads are merged WITHOUT duplicates; the decision function is unchanged.
    $texts = @()
    foreach($x in @(@($Observed) + @($fields | ForEach-Object { $_.Digits }))){
      $d = ([string]$x) -replace '\D',''
      if($d.Length -gt 0 -and ($texts -notcontains $d)){ $texts += $d }
    }
    $want = '' + $FromDigits + $ToDigits
    if($texts -contains $want){ $check = [pscustomobject]@{ Ok=$true; Reason='single-12'; Got=$texts } }
    else { $check = Test-NoaDateValues -Texts $texts -FromDigits $FromDigits -ToDigits $ToDigits }
    # v1.20.0 (#909, 29/11/2026): an observed read is evidence only while the live box agrees.
    # Without this, a box that was right one second ago and has since been cleared would still pass.
    if($check.Ok -and @($Observed).Count -gt 0){
      $live = @($fields | ForEach-Object { ([string]$_.Digits) -replace '\D','' } | Where-Object { $_.Length -gt 0 })
      if($live.Count -eq 0){
        $check = [pscustomobject]@{ Ok=$false; Reason='unreadable'; Got=$texts }
      } elseif(-not ($live -contains $want)){
        $drift = @($live | Where-Object { @($Observed) -notcontains $_ })
        if($drift.Count -gt 0){ $check = [pscustomobject]@{ Ok=$false; Reason='drift'; Got=$texts } }
      }
    }
    if($check.Ok){ break }
    if($i -lt $Tries){ Start-Sleep -Milliseconds 600 }
  }
  foreach($f in $fields){
    Log ("{0} date field id={1} {2} {3} holds '{4}' via {5} (WM_GETTEXT='{6}' GetWindowText='{7}')" -f $Tag, $f.Id, $f.Class, $f.Rect, $f.Digits, $f.Method, $f.Wm, $f.Gwt)
  }
  # Where the keyboard is: after the last typed digit NOA leaves focus on the last date box, so this
  # line says which of the discovered fields actually received the typing. Logged, never gated on.
  $foc = [IntPtr]::Zero
  try { $foc = [BkField]::FocusOf($dlg) } catch {}
  $focOnField = $false
  foreach($f in $fields){ if($f.Handle -eq $foc){ $focOnField = $true } }
  Log ("{0} date gate: keyboard focus {1} is on a discovered field = {2} (fields read: {3})" -f $Tag, $foc, $focOnField, $fields.Count)
  if(@($Observed).Count -gt 0){ Log ("{0} date gate: observed reads from the robot [{1}]" -f $Tag, (@($Observed) -join '|')) }
  if($check.Ok){
    Log ("{0} date readback confirmed '{1}' ({2} - {3} field(s))" -f $Tag, ($FromDigits + $ToDigits), $check.Reason, $fields.Count)
    return $true
  }
  Log ("{0} date readback FAILED - wanted '{1}', fields held [{2}] (reason {3})" -f $Tag, ($FromDigits + $ToDigits), (@($check.Got) -join '|'), $check.Reason)
  Show-NoaFieldInventory $dlg $Tag
  return $false
}

function Start-NoaFront {
  param([int]$WaitStart = 15, [int]$WaitEnter = 8, [int]$Tries = 3)
  $exe = if ($script:BakaiNoaExe) { $script:BakaiNoaExe } else { 'C:\Program Files\NOA\hlv\application\noa.exe' }
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  if(-not $p){
    Write-Host 'step1: NOA is closed - starting it'
    Start-Process -FilePath $exe -ArgumentList 'hlv' -WorkingDirectory (Split-Path $exe)
    Wait-Pump ([int]($WaitStart*1000))
    $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  }
  if(-not $p){ Write-Host 'step1: FAIL - NOA did not open'; return $null }
  $i = 0
  while($p.MainWindowTitle.Length -eq 0 -and $i -lt $Tries){
    $i++
    Write-Host "step1: password dialog - pressing Enter ($i/$Tries)"
    Front-Win $p.MainWindowHandle
    Start-Sleep -Milliseconds 300
    Phys-Key 0x0D
    Wait-Pump ([int]($WaitEnter*1000))
    $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    if(-not $p){ Write-Host 'step1: FAIL - NOA disappeared'; return $null }
  }
  if($p.MainWindowTitle.Length -eq 0){ Write-Host 'step1: FAIL - no working screen'; return $null }
  Front-Win $p.MainWindowHandle
  Write-Host ('step1: pid=' + $p.Id + ' rect=' + [BkNoaWin]::Rect($p.MainWindowHandle) + ' inFront=' + [BkNoaWin]::IsFront($p.MainWindowHandle) + ' grids=' + [BkNoaWin]::GridCount($p.MainWindowHandle))
  return $p
}
function Count-NoaInner {
  param($procObj)
  $p = $procObj
  if(-not $p){ $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1 }
  if(-not $p){ return 0 }
  $n = 0
  foreach($h in [BkNoaWin]::Children($p.MainWindowHandle)){ if([BkNoaWin]::Cls($h).StartsWith('FNWND')){ $n++ } }
  return $n
}
function Get-NoaInnerList($procObj){
  $p = $procObj
  if(-not $p){ $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1 }
  if(-not $p){ return @() }
  $out = @()
  foreach($h in [BkNoaWin]::Children($p.MainWindowHandle)){ if([BkNoaWin]::Cls($h).StartsWith('FNWND')){ $out += ,$h } }
  return $out
}
function Sweep-NoaDialogs($procObj, [switch]$DiscardUnsaved){
  # v1.10.1 (owner 24/11/2026): closing a NOA window whose content has unsaved changes raises
  # GBL0005. This can happen on ANY close, so every close attempt sweeps the real dialogs first and
  # answers them with the agreed method - select that dialog, TAB, kaf, its visible yes button.
  $answered = 0
  $preferDiscard = [bool]$DiscardUnsaved
  for($k=0; $k -lt 6; $k++){
    Test-Human
    $dlgs = @(Get-NoaDialogs $procObj)
    if($dlgs.Count -le 0){ break }
    $did = $false
    foreach($h in $dlgs){
      Test-Human
      if(Test-NoaWindowAlive $h $procObj){
        $dt = Get-NoaTitle $h
        Log ('close-sweep: dialog "' + $dt + '" appeared after closing a window - answering it')
        if($dt -match 'BKR6451|GBL0508'){ $preferDiscard = $true }
        [void](Answer-NoaDialog $h $dt $preferDiscard)
        $answered++
        $did = $true
        Wait-Pump 400
      }
    }
    if(-not $did){ break }
  }
  return $answered
}
function Close-NoaWindows {
  param($procObj, [int]$MaxTries = 6, [switch]$DiscardUnsaved)
  $p = $procObj
  if(-not $p){ $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1 }
  if(-not $p){ Write-Host 'step2: NOA not running'; return 0 }
  $kof = [string][char]0x05E7
  $samekh = [string][char]0x05E1
  $sent = 0
  for($i=0; $i -lt $MaxTries; $i++){
    $list = Get-NoaInnerList $p
    if($list.Count -le 0){ break }
    $target = $list[0]
    Front-Win $target
    Send-AltMenu $kof $samekh 900
    $sent++
    [void](Sweep-NoaDialogs $p -DiscardUnsaved:$DiscardUnsaved)
    Write-Host ('step2: alt+kof+samekh ' + $sent + ' - inner windows were ' + $list.Count)
  }
  $left = Get-NoaInnerList $p
  if($left.Count -gt 0){
    # 24/11/2026 (owner report): some NOA report-list windows (FNWND3, e.g. the events list) ignore
    # ALT+kof+samekh, survived 6 rounds and blocked the hard gate after a crashed run. Fallback:
    # WM_CLOSE to that window only, and only after verifying it belongs to the NOA process.
    foreach($h in $left){
      try {
        [uint32]$wpid = 0
        [void][NOACore]::GetWindowThreadProcessId($h, [ref]$wpid)
        if([int]$wpid -eq [int]$p.Id){
          [void][NOACore]::PostMessage($h, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
          Write-Host ('step2: wm_close sent to NOA child h=' + $h.ToInt64())
        } else {
          Write-Host ('step2: skip wm_close - window is not NOA h=' + $h.ToInt64() + ' pid=' + $wpid)
        }
      } catch { Write-Host ('step2: wm_close failed: ' + $_.Exception.Message) }
      Wait-Pump 700
    }
    Wait-Pump 900
    [void](Sweep-NoaDialogs $p -DiscardUnsaved:$DiscardUnsaved)
    $left = Get-NoaInnerList $p
    Write-Host ('step2: after wm_close remaining=' + $left.Count)
  }
  Write-Host ('step2: closed with alt+kof+samekh, sent=' + $sent + ' remaining=' + $left.Count)
  foreach($h in $left){
    $t = ''
    try { $t = [NOACore]::Text($h) } catch {}
    $codes = (($t.ToCharArray() | Select-Object -First 16 | ForEach-Object { [int]$_ }) -join '.')
    Write-Host ('step2: STILL OPEN h=' + $h.ToInt64() + ' cls=' + [BkNoaWin]::Cls($h) + ' codes=' + $codes)
  }
  return $sent
}
# The hard gate the owner asked for: a robot never starts work on a NOA that still has an inner
# window open. Returns $true only when the window count is zero.
function Assert-NoaZeroWindows {
  param($procObj, [int]$rounds = 3)
  for($r=1; $r -le $rounds; $r++){
    $n = (Get-NoaInnerList $procObj).Count
    if($n -le 0){ Write-Host ('zero-windows: NOA open with 0 inner windows (round ' + $r + ')'); return $true }
    Write-Host ('zero-windows: round ' + $r + ' - ' + $n + ' inner windows, closing')
    [void](Close-NoaWindows $procObj)
    Wait-Pump 1200
  }
  $n = (Get-NoaInnerList $procObj).Count
  if($n -le 0){ Write-Host 'zero-windows: NOA open with 0 inner windows'; return $true }
  Write-Host ('zero-windows: FAILED - ' + $n + ' inner windows still open, robot must not run')
  return $false
}
# A modal NOA dialog ("save as", "print") is a TOP-LEVEL window of the NOA process, not a child of
# the main window and not class FNWND - so Count-NoaInner never saw it, while it held the foreground
# and hid the report (23/11 incident, MilkReviewDetail). Detection is by pid and window position in
# the tree, never by class name: the class of that dialog read back empty.
function Get-NoaTopWindows($procObj){
  $p = $procObj
  if(-not $p){ $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1 }
  if(-not $p){ return @() }
  $out = @()
  foreach($h in [BkNoaWin]::TopWindows([uint32]$p.Id)){
    # v1.11.1: skip only the real NOA frame. When the frame is gone, a message box becomes the
    # process MainWindowHandle and used to be skipped as if it were the frame - so BKR9989 was
    # never answered and the run stopped with exit 16.
    if(Test-NoaMainTitle (Get-NoaTitle $h)){ continue }
    if([BkNoaWin]::Cls($h).StartsWith('FNWND')){ continue }
    # v1.14.0: a 694x15 status strip (FNWNS3) was counted as a dialog and hid real ones. A dialog is
    # a real window: at least 200 wide and 60 high.
    $rr = ''
    try { $rr = [BkNoaWin]::Rect($h) } catch {}
    if($rr -match '(-?\d+),(-?\d+) (\d+)x(\d+)'){
      if(([int]$Matches[3] -lt 200) -or ([int]$Matches[4] -lt 60)){ continue }
    }
    $out += $h
  }
  return $out
}
function Count-NoaDialogs($procObj){ return @(Get-NoaTopWindows $procObj).Count }
# >>> BK_IDLE_PURE_BEGIN
function ConvertTo-IdleSeconds([long]$TickCount, [long]$LastInputMs){
  # v1.21.2 (02/12/2026): PURE arithmetic, no Windows calls, so it can be tested with explicit boundary
  # values on any PowerShell (Test-IdleArithmetic.ps1 reads THIS block out of this file - one source of truth).
  # [Environment]::TickCount is a SIGNED Int32 (negative after 24.86 days of uptime) and
  # GetLastInputInfo's dwTime is an UNSIGNED 32-bit tick on the SAME modulo-2^32 millisecond clock.
  # A [uint32] cast of a negative Int32 THROWS in Windows PowerShell 5.1 - that is what used to send every
  # call to the catch. Here both values are kept as raw 32-bit patterns in [long]: mask, subtract, and add
  # 2^32 back when the subtraction goes negative (unsigned wrap).
  if($LastInputMs -lt 0 -or $LastInputMs -gt 4294967295L){ return -1 }   # GetLastInputInfo failed / bad value
  $uTick = $TickCount -band 4294967295L                                  # -1,697,045,171 -> 2,597,922,125
  $d = $uTick - $LastInputMs
  if($d -lt 0){ $d += 4294967296L }                                      # tick passed 0xFFFFFFFF and wrapped
  if($d -lt 0 -or $d -gt 2147483647L){ return -1 }                       # >= 24.86 d is wrap-ambiguous: fail closed
  return [int][math]::Floor($d / 1000)
}
# >>> BK_IDLE_PURE_END
function Get-IdleSeconds(){
  # v1.16.0 (26/11/2026, owner request): the only approved use of Windows idle time. It is NOT a
  # robot guard - the robots keep the focus-based guard - but the gate that decides whether the
  # farm computer is free to start a backfill run. 10 minutes of no keyboard or mouse = free.
  # v1.21.2 (02/12/2026): the measurement is ConvertTo-IdleSeconds. -1 still means 'cannot measure',
  # and both gates (600 s day / 0 s night) still read -1 as BUSY. No failure path can pass a gate.
  try {
    return (ConvertTo-IdleSeconds ([Environment]::TickCount) ([NOACore]::LastInputMs()))
  } catch { return -1 }
}
function Get-NoaReportsListHandle($procObj){
  # v1.17.0 (28/11/2026): stage 3 already recognised the reports list by its title, but stage 4
  # still asked for a FNWND3 child of at least 800x500 and on AVIDAN-AFI the list is 1053x414 -
  # 86 pixels too short - so a list that was open read as "list window not found" (exit 9).
  # Size never decides. The title does. Returns the handle, or zero.
  $main = Get-NoaMainHandle $procObj
  if($main -eq [IntPtr]::Zero){ return [IntPtr]::Zero }
  $pat = [string][char]0x05D3 + [string][char]0x05D5 + [string][char]0x05D7 + [string][char]0x05D5 + [string][char]0x05EA
  foreach($h in @([BkNoaWin]::Children($main))){
    $cls = ''
    try { $cls = [BkNoaWin]::Cls($h) } catch {}
    if(-not $cls.StartsWith('FNWND')){ continue }
    $tx = ''
    try { $tx = [NOACore]::Text($h) } catch {}
    if($tx -notlike ('*' + $pat + '*')){ continue }
    $r = ''
    try { $r = [BkNoaWin]::Rect($h) } catch {}
    Log ('reports list found: hwnd=' + $h.ToInt64() + ' ' + $r + " '" + $tx + "'")
    return $h
  }
  return [IntPtr]::Zero
}
function Test-NoaReportsListOpen($procObj){
  # v1.17.0: one source of truth - the handle function does the matching and the logging.
  return ((Get-NoaReportsListHandle $procObj) -ne [IntPtr]::Zero)
}
function Release-StuckKeys {
  foreach($vk in @(0x12,0x10,0x11,0x51,0x53,0x1B)){
    try { [NOACore]::keybd_event([byte]$vk,0,2,[UIntPtr]::Zero) } catch {}
  }
  Start-Sleep -Milliseconds 120
  Mark-Self
}
# Close a stuck NOA dialog with ESC only - keyboard, no mouse, no WM_CLOSE, no other process touched.
function Get-NoaDialogs($procObj){
  # v1.9.9 (24/11/2026 diagnosis): NOA keeps permanent FNWNS3 strips - a 694x15 toolbar at the
  # bottom of the screen and a 512x213 GBL0005 message. The strip can never be closed, so counting
  # it as a dialog burned 3 ESC rounds plus TAB+ENTER on every run and reported a false warning.
  # A dialog must be visible and at least 200x60.
  $out = @()
  foreach($h in (Get-NoaTopWindows $procObj)){
    $vis = $false; $w = 0; $hh = 0
    try { $vis = [BkAct]::Visible($h); $w = [BkAct]::Width($h); $hh = [BkAct]::Height($h) } catch {}
    $cls = ''
    try { $cls = [BkNoaWin]::Cls($h) } catch {}
    if($vis -and $w -ge 200 -and $hh -ge 60 -and $cls.StartsWith('FNWN')){ $out += ,$h }
  }
  return $out
}
function Close-NoaDialogs($procObj, [int]$MaxTries = 3){
  $rounds = 0
  for($i=0; $i -lt $MaxTries; $i++){
    $list = @(Get-NoaDialogs $procObj)
    if($list.Count -le 0){ break }
    $rounds++
    foreach($h in $list){
      Log ('dialogs: pid top window cls="' + [BkNoaWin]::Cls($h) + '" title="' + (Get-NoaTitle $h) + '" - sending ESC')
      Front-Win $h
      Start-Sleep -Milliseconds 300
      Send '{ESC}' 700
      Release-StuckKeys
      Start-Sleep -Milliseconds 500
      if(-not (Test-NoaWindowAlive $h $procObj)){
        Log 'dialogs: closed with ESC'
      } else {
        # v1.9.4 (owner 24/11/2026): a window that holds unsaved changes ignores ESC - ESC means
        # cancel there. That state is normal and expected; ENTER answers "close without saving".
        Log ('dialogs: ESC did not close it - unsaved-changes window, activating it and answering ENTER')
        if(-not (Answer-NoaDialog $h (Get-NoaTitle $h))){ Start-Sleep -Milliseconds 900 }
        if(-not (Test-NoaWindowAlive $h $procObj)){ Log 'dialogs: closed with ENTER (without saving)' }
        else { Log 'dialogs: still open after ENTER' }
      }
    }
  }
  # v1.9.1: ESC does not close a modal NOA confirmation (GBL0005 "close the window?").
  # Owner measured 24/11/2026: ENTER closes it. Then try the affirmative button.
  $still = @(Get-NoaDialogs $procObj)
  if($still.Count -gt 0){
    foreach($h in $still){ [void](Dismiss-NoaDialog $h $procObj) }
  }
  $left = @(Get-NoaDialogs $procObj).Count
  Log ('dialogs: ESC rounds=' + $rounds + ' remaining=' + $left)
  return $left
}
function Test-NoaWindowAlive($h, $procObj){
  foreach($w in (Get-NoaTopWindows $procObj)){ if($w -eq $h){ return $true } }
  return $false
}
if(-not ('BkAct' -as [type])){
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class BkAct {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public struct RECT { public int L, T, R, B; }
  public static int Width(IntPtr h){ RECT r; if(!GetWindowRect(h, out r)){ return 0; } return r.R - r.L; }
  public static int Height(IntPtr h){ RECT r; if(!GetWindowRect(h, out r)){ return 0; } return r.B - r.T; }
  public static bool Visible(IntPtr h){ return IsWindowVisible(h); }
  public static bool Activate(IntPtr h){
    if(h == IntPtr.Zero){ return false; }
    uint pid; uint tid = GetWindowThreadProcessId(h, out pid);
    uint mine = GetCurrentThreadId();
    bool attached = false;
    try {
      if(tid != 0 && tid != mine){ attached = AttachThreadInput(mine, tid, true); }
      IntPtr fg = GetForegroundWindow();
      if(fg != IntPtr.Zero && fg != h){
        uint fpid; uint ftid = GetWindowThreadProcessId(fg, out fpid);
        if(ftid != 0 && ftid != mine && ftid != tid){ AttachThreadInput(mine, ftid, true); }
      }
      ShowWindow(h, 5);
      BringWindowToTop(h);
      SetForegroundWindow(h);
      SetActiveWindow(h);
      System.Threading.Thread.Sleep(200);
      bool ok = (GetForegroundWindow() == h);
      if(!ok){
        SetForegroundWindow(h);
        SetActiveWindow(h);
        System.Threading.Thread.Sleep(250);
        ok = (GetForegroundWindow() == h);
      }
      return ok;
    } finally {
      if(attached && tid != 0 && tid != mine){ AttachThreadInput(mine, tid, false); }
    }
  }
}
"@
}
function Activate-Win($h){
  if($h -eq [IntPtr]::Zero){ return $false }
  Mark-OwnInput 2500
  $ok = $false
  try { $ok = [BkAct]::Activate($h) } catch { Log ('activate: error ' + $_.Exception.Message) }
  Log ('activate: hwnd=' + $h + ' isForeground=' + $ok)
  return $ok
}
function Test-NoaMainTitle($title){
  # v1.11.0: a message box ("הודעה מספר ...") is never the NOA main frame.
  if([string]::IsNullOrWhiteSpace($title)){ return $false }
  if($title -match '^\s*הודעה מספר'){ return $false }
  return ($title -match 'מערכת ניהול')
}
function Get-NoaExitMnemonic($title){
  # v1.11.0 (owner 24/11/2026): the dialog NOA raises on exit (BKR####) is answered with alef,
  # the unsaved-changes dialog (GBL####) with kaf - both after selecting the dialog and TAB.
  if($title -match 'BKR'){ return [string][char]0x05D0 }
  return [string][char]0x05DB
}
function Answer-NoaDialog($h, $title, [bool]$PreferDiscard = $false){
  $ok = Activate-Win $h
  if(-not $ok){
    Log ('dialog "' + $title + '": could not be activated - nothing is pressed'); return $false
  }
  $ishurText = ([string][char]0x05D0) + ([string][char]0x05D9) + ([string][char]0x05E9) + ([string][char]0x05D5) + ([string][char]0x05E8)
  $khenText  = ([string][char]0x05DB) + ([string][char]0x05DF)
  $loText    = ([string][char]0x05DC) + ([string][char]0x05D0)
  $printText = ([string][char]0x05D4) + ([string][char]0x05D3) + ([string][char]0x05E4) + ([string][char]0x05E1)
  $bOkDirect = [IntPtr]::Zero
  $bYesDirect = [IntPtr]::Zero
  $bNoDirect = [IntPtr]::Zero
  $bPrint = [IntPtr]::Zero
  try { $bOkDirect = [BkBtn]::FindByText($h, $ishurText) } catch {}
  try { $bYesDirect = [BkBtn]::FindByText($h, $khenText) } catch {}
  try { $bNoDirect = [BkBtn]::FindByText($h, $loText) } catch {}
  try { $bPrint = [BkBtn]::FindByText($h, $printText) } catch {}

  # Never send ENTER on an info/error dialog whose default button is הדפס (e.g. GBL0508): click אישור directly
  if($bOkDirect -ne [IntPtr]::Zero -and $bYesDirect -eq [IntPtr]::Zero){
    Log ('dialog "' + $title + '": clicking אישור button directly')
    try { [BkBtn]::Click($bOkDirect) } catch {}
    Wait-Pump 450
    return $true
  }
  # If a save error (BKR6451/GBL0508) or -DiscardUnsaved occurred while sweeping, answer כן (kaf = exit without saving) on GBL0005
  if($PreferDiscard -and $bYesDirect -ne [IntPtr]::Zero){
    Log ('dialog "' + $title + '": clicking כן button directly (discard unsaved edits)')
    try { [BkBtn]::Click($bYesDirect) } catch {}
    Wait-Pump 450
    return $true
  }

  $key = Get-NoaExitMnemonic $title
  Wait-Pump 250
  try { Send '{TAB}' 450 } catch { Log ('dialog "' + $title + '": TAB failed') }
  try { Send ('%' + $key) 700 } catch { Log ('dialog "' + $title + '": mnemonic failed') }
  if(-not (Test-NoaWindowAlive $h $procObj)){ Log ('dialog "' + $title + '": closed with TAB + mnemonic'); }
  else {
    $yes = [IntPtr]::Zero
    try { $yes = [BkBtn]::FindByText($h, $key) } catch {}
    if($yes -ne [IntPtr]::Zero){
      Log ('dialog "' + $title + '": pressing its visible button')
      try { [BkBtn]::Click($yes) } catch {}
      Wait-Pump 700
    }
    if((Test-NoaWindowAlive $h $procObj) -and ($bPrint -eq [IntPtr]::Zero)){
      try { Send '{ENTER}' 900 } catch {}
      Wait-Pump 450
    }
  }
  # the exit message is followed by a second dialog - the owner closes that one with ESC
  if($title -match 'BKR'){
    Wait-Pump 1000
    $after = @(Get-NoaDialogs $procObj)
    foreach($d in $after){
      if($d -ne $h -and (Test-NoaWindowAlive $d $procObj)){
        $t2 = Get-NoaTitle $d
        if(Activate-Win $d){
          try { Send '{ESC}' 700 } catch {}
          Log ('dialog "' + $t2 + '": follow-up dialog after the exit message closed with ESC')
        }
      }
    }
  }
  return $true
}
function Dismiss-NoaDialog($h, $procObj){
  if($h -eq [IntPtr]::Zero){ return $false }
  $title = Get-NoaTitle $h
  $cls = ''
  try { $cls = [BkNoaWin]::Cls($h) } catch {}
  $btns = ''
  try { $btns = [BkBtn]::Texts($h) } catch {}
  Log ('dialogs: window cls=' + $cls + ' title="' + $title + '" buttons=' + $btns)
  # v1.9.6 (owner 24/11/2026): the dialog closes only when it is the ACTIVE window and ENTER is
  # pressed on it. Activate it first (AttachThreadInput + SetForegroundWindow), then ENTER.
  if(Answer-NoaDialog $h $title){
    if(-not (Test-NoaWindowAlive $h $procObj)){ Log ('dialogs: closed "' + $title + '" with TAB+ENTER on the active dialog'); return $true }
  }
  $printText = ([string][char]0x05D4) + ([string][char]0x05D3) + ([string][char]0x05E4) + ([string][char]0x05E1)
  $khen = ([string][char]0x05DB) + ([string][char]0x05DF)
  $ishur = ([string][char]0x05D0) + ([string][char]0x05D9) + ([string][char]0x05E9) + ([string][char]0x05D5) + ([string][char]0x05E8)
  $hasPrint = $false
  try { $hasPrint = ([BkBtn]::FindByText($h, $printText) -ne [IntPtr]::Zero) } catch {}
  if(-not $hasPrint){
    try { [BkBtn]::PostEnter($h) } catch {}
    Start-Sleep -Milliseconds 900
    if(-not (Test-NoaWindowAlive $h $procObj)){ Log ('dialogs: closed "' + $title + '" with posted ENTER'); return $true }
  }
  foreach($needle in @($khen, $ishur)){
    $b = [BkBtn]::FindByText($h, $needle)
    if($b -ne [IntPtr]::Zero){
      [BkBtn]::Click($b)
      Start-Sleep -Milliseconds 800
      if(-not (Test-NoaWindowAlive $h $procObj)){ Log ('dialogs: closed "' + $title + '" with the affirmative button'); return $true }
    }
  }
  Log ('dialogs: could not close "' + $title + '" - buttons were ' + $btns)
  return $false
}

function Get-NoaTitle($h){
  if($h -eq [IntPtr]::Zero){ return '' }
  try { return [NOACore]::Title($h) } catch { return '' }
}

# Enter-NoaReady - the single routine every export robot uses. It reaches
# "NOA open, in front, no inner windows" from any state: NOA closed, NOA sitting on the
# password dialog, or NOA open with windows left over from a previous run.
# It never kills NOA and never restarts it just to get a clean screen.
function Set-NoaIdentity($procObj){
  # v1.11.3 (owner 24/11/2026): NOA is restarted after its exit dialogs and comes back with a new
  # pid. Everything that guards keystrokes compares against this stored identity, so it must be
  # refreshed on every restart - not only on the first connect.
  if(-not $procObj){ return }
  try { $procObj.Refresh() } catch {}
  $script:__bk_NoaPid = [uint32]$procObj.Id
  $h = Get-NoaMainHandle $procObj
  if($h -ne [IntPtr]::Zero){ $script:__bk_NoaFocusHwnd = $h }
  Log ('identity: NOA pid=' + $script:__bk_NoaPid + ' hwnd=' + $script:__bk_NoaFocusHwnd)
}
function Get-NoaMainHandle($procObj){
  # v1.11.2: after NOA closes, MainWindowHandle comes back null and a blind [IntPtr] cast throws.
  # A popup menu or shadow window can also become MainWindowHandle while the real frame is still open.
  if(-not $procObj){ return [IntPtr]::Zero }
  try { $procObj.Refresh() } catch {}
  $h = [IntPtr]::Zero
  try { if($null -ne $procObj.MainWindowHandle){ $h = [IntPtr]$procObj.MainWindowHandle } } catch { $h = [IntPtr]::Zero }
  $title = ''
  try { if($h -ne [IntPtr]::Zero){ $title = Get-NoaTitle $h } } catch {}
  if(Test-NoaMainTitle $title){ return $h }
  try {
    foreach($w in @([BkNoaWin]::TopWindows([uint32]$procObj.Id))){
      $wt = ''
      try { $wt = Get-NoaTitle $w } catch {}
      if(Test-NoaMainTitle $wt){ return [IntPtr]$w }
    }
  } catch {}
  return $h
}
function Enter-NoaReady(){
  $p = Connect-Noa
  if(-not $p){ Log 'ERROR: NOA could not be attached (exit 1)'; Hide-Banner; exit 1 }
  $tries = 0
  while($tries -lt 3){
    $p.Refresh()
    $h = (Get-NoaMainHandle $p)
    $title = Get-NoaTitle $h
    if($title -ne ''){ break }
    $tries++
    Log ('section 3: NOA has no main window yet (password dialog) - pressing Enter (' + $tries + '/3)')
    Front-Win $h
    Start-Sleep -Milliseconds 600
    Send '{ENTER}' 1500
    Wait-Pump 8000
  }
  $waited = 0
  while($waited -lt 90){
    $p.Refresh()
    if((Get-NoaTitle ((Get-NoaMainHandle $p))) -ne ''){ break }
    Wait-Pump 2000; $waited += 2
  }
  $p.Refresh()
  $title = Get-NoaTitle ((Get-NoaMainHandle $p))
  if($title -eq ''){
    Log 'ERROR: NOA main window never came up (exit 1)'
    Save-Diag 'noa_no_main'
    Hide-Banner
    exit 1
  }
  # v1.11.0: a message box left over from a previous exit (BKR####) becomes the process main window
  # when the NOA frame is gone. It must never be accepted as "NOA is ready": answer it the way the
  # owner does (select, TAB, alef, then ESC for the follow-up) and wait for the real frame.
  if(-not (Test-NoaMainTitle $title)){
    Log ('section 3: window "' + $title + '" is a message dialog, not the NOA frame - answering it')
    $frameWait = 0
    while($frameWait -lt 120){
      foreach($d in @(Get-NoaDialogs $p)){ [void](Answer-NoaDialog $d (Get-NoaTitle $d)) }
      # v1.11.2 (owner 24/11/2026): answering the two exit dialogs makes NOA close. That is the
      # normal flow, not a failure - NOA is started again and the routine keeps going.
      $pLive = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
      if((-not $pLive) -or ((Get-NoaMainHandle $pLive) -eq [IntPtr]::Zero)){
        Log 'section 3: NOA closed after its exit dialogs - starting it again'
        $pNew = Start-NoaFront
        if($pNew){ $p = $pNew; Set-NoaIdentity $p } else { Log 'section 3: NOA did not come back after the exit dialogs' }
      }
      $tNow = Get-NoaTitle (Get-NoaMainHandle $p)
      if(Test-NoaMainTitle $tNow){ $title = $tNow; break }
      Wait-Pump 2000; $frameWait += 2
    }
    if(-not (Test-NoaMainTitle $title)){
      Log ('ERROR: NOA has no main frame after answering its message dialogs (title="' + $title + '") - exit 16')
      Save-Diag 'noa_no_frame'
      Hide-Banner
      exit 16
    }
    Log ('section 3: NOA main frame is up after answering the dialog - ' + $title)
  }
  Log ('section 3: NOA main window is up - ' + $title)
  # a modal dialog left open by a previous run is a top-level window of the NOA pid and hides the
  # report; close it first, by pid, with ESC (never WM_CLOSE, never the mouse)
  $dlgLeft = Close-NoaDialogs $p
  if($dlgLeft -gt 0){ Log ('section 3: WARNING ' + $dlgLeft + ' NOA dialogs survived ESC') }
  # ALT kof samekh closes normal inner windows; a modal dialog ignores the menu, so ESC first
  $round = 0
  do {
    $round++
    $null = Close-NoaWindows $p
    $left = Count-NoaInner $p
    if($left -gt 0){
      Log ('section 3: ' + $left + ' inner windows left after ALT kof samekh - sending ESC (round ' + $round + ')')
      $innerH = [IntPtr]::Zero
      foreach($h in [BkNoaWin]::Children((Get-NoaMainHandle $p))){ if([BkNoaWin]::Cls($h).StartsWith('FNWND')){ $innerH = $h; break } }
      if($innerH -ne [IntPtr]::Zero){ Front-Win $innerH }
      Start-Sleep -Milliseconds 400
      Send '{ESC}' 900
      Wait-Pump 1500
      if((Count-NoaInner $p) -gt 0){
        # v1.9.4: unsaved-changes window - ESC cancels, ENTER closes it without saving
        if($innerH -ne [IntPtr]::Zero){ Front-Win $innerH; Start-Sleep -Milliseconds 250 }
        Log 'section 3: window still open after ESC - activating it and answering ENTER (close without saving)'
        if($innerH -ne [IntPtr]::Zero){
          [void](Answer-NoaDialog $innerH 'inner window')
        }
        Wait-Pump 1500
      }
      $null = Close-NoaWindows $p
      $left = Count-NoaInner $p
    }
  } while($left -gt 0 -and $round -lt 4)
  $dlgLeft = Close-NoaDialogs $p
  if($dlgLeft -gt 0){ Log ('section 3: WARNING ' + $dlgLeft + ' NOA dialogs survived ESC before the run') }
  Log ('section 3: NOA ready - inner windows = ' + $left + ' dialogs = ' + $dlgLeft)
  if($left -gt 0){
    try {
      if(-not ('BkInnerList' -as [type])){
        Add-Type -TypeDefinition @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkInnerList {
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public struct RECT { public int L,T,R,B; }
  public static List<string> All(IntPtr root){
    var o = new List<string>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(!IsWindowVisible(h)){ return true; }
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      var tx = new StringBuilder(160); GetWindowTextW(h, tx, 160);
      RECT r; GetWindowRect(h, out r);
      int w = r.R-r.L, hh = r.B-r.T;
      if(w >= 120 && hh >= 60){
        o.Add(cn.ToString() + "|id=" + GetDlgCtrlID(h) + "|" + w + "x" + hh + "|" + tx.ToString());
      }
      return true;
    }, IntPtr.Zero);
    return o;
  }
}
"@
      }
      foreach($w in [BkInnerList]::All((Get-NoaMainHandle $p))){ Log ('inner window: ' + $w) }
    } catch { Log ('inner window listing failed: ' + $_.Exception.Message) }
    Log 'ERROR: NOA inner windows could not be closed (exit 14)'
    Save-Diag 'noa_windows_left'
    Hide-Banner
    exit 14
  }
  Front-Win ((Get-NoaMainHandle $p))
  Start-Sleep -Milliseconds 600
  Mark-Self
  return $p
}

# --- section 6 helper: every visible EDIT control under a window, in creation order ---
if(-not ('BkEdits' -as [type])){
  Add-Type -TypeDefinition @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkEdits {
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public struct RECT { public int L,T,R,B; }
  public static List<IntPtr> Edits(IntPtr root){
    var o = new List<IntPtr>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      if(cn.ToString().IndexOf("EDIT", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h)){
        RECT r; GetWindowRect(h, out r);
        if((r.B - r.T) >= 10){ o.Add(h); }
      }
      return true;
    }, IntPtr.Zero);
    return o;
  }
}
"@
}
function Get-NoaEdits($root){ return @([BkEdits]::Edits($root)) }

# --- section 7 helper: press a dialog button by its control id, as a message, without the mouse ---
if(-not ('BkBtn' -as [type])){
  Add-Type -TypeDefinition @"
using System; using System.Text; using System.Runtime.InteropServices;
public class BkBtn {
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static IntPtr Find(IntPtr root, int id){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      if(cn.ToString().IndexOf("Button", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h) && GetDlgCtrlID(h) == id){
        found = h; return false;
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  public static IntPtr FindByText(IntPtr root, string needle){
    IntPtr found = IntPtr.Zero;
    string cleanNeedle = (needle ?? "").Replace("&", "");
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      var tx = new StringBuilder(128); GetWindowText(h, tx, 128);
      if(cn.ToString().IndexOf("Button", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h) && tx.ToString().Replace("&", "").Contains(cleanNeedle)){
        found = h; return false;
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static void Click(IntPtr h){ SendMessage(h, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static void PostEnter(IntPtr h){
    PostMessage(h, 0x0100, (IntPtr)0x0D, IntPtr.Zero);
    System.Threading.Thread.Sleep(60);
    PostMessage(h, 0x0101, (IntPtr)0x0D, IntPtr.Zero);
  }
  public static string Texts(IntPtr root){
    var sb = new StringBuilder();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      if(cn.ToString().IndexOf("Button", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h)){
        var tx = new StringBuilder(128); GetWindowText(h, tx, 128);
        if(sb.Length > 0){ sb.Append(" | "); }
        sb.Append("[" + GetDlgCtrlID(h) + "]" + tx.ToString());
      }
      return true;
    }, IntPtr.Zero);
    return sb.ToString();
  }
}
"@
}
if(-not ('BkTop' -as [type])){
  Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
public class BkTop {
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
  public static void TopMost(IntPtr h){ SetWindowPos(h, (IntPtr)(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010); }
  public static bool IsTopMost(IntPtr h){ return (GetWindowLong(h, -20) & 0x8) != 0; }
}
"@
}
function Set-BannerTopMost(){
  try {
    if($script:__bk_BannerForm -and -not $script:__bk_BannerForm.IsDisposed){
      [BkTop]::TopMost($script:__bk_BannerForm.Handle)
      foreach($m in @($script:__bk_BannerMirrors)){ try { if($m -and -not $m.IsDisposed){ [BkTop]::TopMost($m.Handle) } } catch {} }
      return [BkTop]::IsTopMost($script:__bk_BannerForm.Handle)
    }
  } catch {}
  return $false
}
function Get-NoaButton($root, $id){ return [BkBtn]::Find($root, [int]$id) }
function Invoke-NoaButton($root, $id){ $b = [BkBtn]::Find($root, [int]$id); if($b -ne [IntPtr]::Zero){ [BkBtn]::Click($b); return $true } return $false }

# --- section 7 helper: every visible pbdw grid under a window ---
if(-not ('BkGrids' -as [type])){
  Add-Type -TypeDefinition @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkGrids {
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  public struct RECT { public int L,T,R,B; }
  public static List<IntPtr> Grids(IntPtr root){
    var o = new List<IntPtr>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      if(cn.ToString().Equals("pbdw", StringComparison.OrdinalIgnoreCase) && IsWindowVisible(h)){
        RECT r; GetClientRect(h, out r);
        if((r.R - r.L) >= 300 && (r.B - r.T) >= 100){ o.Add(h); }
      }
      return true;
    }, IntPtr.Zero);
    return o;
  }
}
"@
}
function Get-NoaGrids($root){ return @([BkGrids]::Grids($root)) }

# ---------------------------------------------------------------- routine 4: export
# The ONE export entry point for every NOA robot. It does not re-implement anything:
# it calls the export routine of the robot that exports every day, in its ExportOnly mode
# (Ctrl+E as a physical key, then 'a', a NEW EXCEL process, save into NOAShare).
function Invoke-NoaExportStage {
  param([string]$ReportName = '', [IntPtr]$Content = [IntPtr]::Zero, $NoaProcess = $null)
  $robot = ''
  if($PSScriptRoot){ $robot = Join-Path $PSScriptRoot 'NOA_Export_AllEvents_v23.ps1' }
  if(-not $robot -or -not (Test-Path -LiteralPath $robot)){
    Log 'ERROR: the shared export robot NOA_Export_AllEvents_v23.ps1 was not found inside BakAI-II robot_runner (exit 46)'
    return 46
  }
  Log ('export stage: handing over to the shared routine ExportOnly (' + (Split-Path $robot -Leaf) + ') for ' + $ReportName)
  & $robot -Report ExportOnly -Name $ReportName
  $rc = $LASTEXITCODE
  Log ('export stage: shared routine finished with exit ' + $rc)
  return $rc
}

# ---- Close-StaleSaveDialog (added 23/11/2026, measured at Avidan): a leftover Excel
# "Save As" dialog blocks the next export. Allowed ONLY as a close, never as typing:
#   * the window must be a TOP-LEVEL dialog, class #32770, title exactly as given
#   * it must belong to an EXCEL process
#   * it is closed with WM_CLOSE to that one handle, never Alt-F4 or Ctrl-F4 or keys
#   * the caller must have verified that no file was saved in the current run
# Returns $true only when the dialog is gone afterwards.
function Close-StaleSaveDialog {
  param([string]$Title = 'שמירה בשם', [int]$Retries = 2)
  try {
    if(-not ('BkSaveDlg' -as [type])){
      Add-Type -TypeDefinition @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkSaveDlg {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static string Cls(IntPtr h){ var sb=new StringBuilder(64); GetClassNameW(h,sb,64); return sb.ToString(); }
  public static string Txt(IntPtr h){ var sb=new StringBuilder(512); GetWindowTextW(h,sb,512); return sb.ToString(); }
  public static List<IntPtr> Find(string title){
    var res = new List<IntPtr>();
    EnumWindows(delegate(IntPtr h, IntPtr l){
      if(!IsWindowVisible(h)) return true;
      if(Cls(h) != "#32770") return true;
      if(Txt(h) != title) return true;
      res.Add(h);
      return true;
    }, IntPtr.Zero);
    return res;
  }
  public static uint PidOf(IntPtr h){ uint p; GetWindowThreadProcessId(h, out p); return p; }
  public static void Close(IntPtr h){ PostMessage(h, 0x0010, IntPtr.Zero, IntPtr.Zero); }
  public static bool Alive(IntPtr h){ return IsWindow(h); }
}
"@
    }
    $done = $false
    for($i = 1; $i -le $Retries; $i++){
      $hits = [BkSaveDlg]::Find($Title)
      if($hits.Count -eq 0){ $done = $true; break }
      foreach($h in $hits){
        $dpid = [BkSaveDlg]::PidOf($h)
        $pname = ''
        try { $pname = (Get-Process -Id $dpid -ErrorAction Stop).ProcessName } catch { $pname = '' }
        if($pname -ne 'EXCEL'){
          Log ("save dialog refused: pid " + $dpid + " is '" + $pname + "', not EXCEL")
          continue
        }
        Log ("closing stale save dialog: hwnd " + $h + " pid " + $dpid + " (attempt " + $i + ")")
        [BkSaveDlg]::Close($h)
      }
      Start-Sleep -Milliseconds 500
    }
    if(-not $done){ $done = ([BkSaveDlg]::Find($Title).Count -eq 0) }
    Log ("stale save dialog closed: " + $done)
    return $done
  } catch { return $false }
}


function Get-IsolatedPath {
    param(
        [string]$BaseDir,
        [string]$FileName = '',
        [switch]$New
    )
    if ([string]::IsNullOrWhiteSpace($BaseDir)) { throw "Empty isolated directory" }
    $fullBase = [System.IO.Path]::GetFullPath($BaseDir)
    if ($fullBase -match '(?i)(AIShare|OneDrive|bkr_v1|Afimilk)') {
        throw "Refused production or sync path: $fullBase"
    }
    if (-not (Test-Path -LiteralPath $fullBase -PathType Container)) {
        throw "Isolated directory does not exist: $fullBase"
    }
    if ([string]::IsNullOrWhiteSpace($FileName)) { return $fullBase }
    return (Join-Path $fullBase $FileName)
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
function Test-NoaScreenTitle {
    param($proc, [string]$expectedTitle)
    if (-not $proc -or $proc.MainWindowHandle -eq [IntPtr]::Zero) { return $false }
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($proc.MainWindowHandle)
        if (-not $root) { return $false }
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($el in $all) {
            if ($el.Current.Name -like "*$expectedTitle*") { return $true }
        }
    } catch {}
    return $false
}

function Wait-Until {
  param(
    [scriptblock]$Condition,
    [int]$TimeoutMs = 8000,
    [int]$SliceMs = 150,
    [string]$Why = 'condition'
  )
  $end = (Get-Date).AddMilliseconds($TimeoutMs)
  while ((Get-Date) -lt $end) {
    try { if (& $Condition) { return $true } } catch {}
    Wait-Pump $SliceMs
  }
  Log ("Wait-Until timed out: " + $Why)
  return $false
}

function Wait-HandsOff {
  param([int]$TimeoutSec = 120, [int]$QuietMs = 2000)
  $script:__bk_HandsOffWait = $true
  $quietFrom = Get-Date
  $deadline = (Get-Date).AddSeconds($TimeoutSec)
  $mouse0 = [System.Windows.Forms.Cursor]::Position
  $kb0 = 0
  try { if ('BkHook' -as [type]) { $kb0 = [BkHook]::LastTicks } } catch {}
  Log 'waiting until the keyboard and mouse are idle'
  while ((Get-Date) -lt $deadline) {
    Wait-Pump 200
    $pos = [System.Windows.Forms.Cursor]::Position
    $moved = ([math]::Abs($pos.X - $mouse0.X) + [math]::Abs($pos.Y - $mouse0.Y)) -ge $script:__bk_MouseLimitPx
    $keyed = $false
    try { if (('BkHook' -as [type]) -and [BkHook]::LastTicks -gt $kb0 -and -not [BkHook]::LastInjected) { $keyed = $true } } catch {}
    if ($moved -or $keyed) {
      $quietFrom = Get-Date
      $mouse0 = $pos
      try { if ('BkHook' -as [type]) { $kb0 = [BkHook]::LastTicks } } catch {}
    } elseif (((Get-Date) - $quietFrom).TotalMilliseconds -ge $QuietMs) {
      $script:__bk_HandsOffWait = $false
      $script:__bk_KbMark = Get-Date
      $script:__bk_MouseMark = Get-Date
      $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position
      Log 'hands off - robot continues'
      return $true
    }
  }
  $script:__bk_HandsOffWait = $false
  Log 'hands-off wait timed out'
  return $false
}

function Assert-NoaHebrewLayout {
  param($procObj)
  if (-not ('BkLang' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class BkLang {
  [DllImport("user32.dll")] public static extern IntPtr GetKeyboardLayout(uint idThread);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr LoadKeyboardLayout(string klid, uint flags);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  public static int LangOf(IntPtr h){
    uint pid; uint tid = GetWindowThreadProcessId(h, out pid);
    return (int)(GetKeyboardLayout(tid).ToInt64() & 0xFFFF);
  }
}
"@
  }
  $h = Get-NoaMainHandle $procObj
  if ($h -eq [IntPtr]::Zero) { Log 'Hebrew layout: NOA window missing'; return $false }
  $heb = [BkLang]::LoadKeyboardLayout('0000040D', 1)
  [void][BkLang]::PostMessage($h, 0x0050, [IntPtr]::Zero, $heb)
  $ok = Wait-Until -TimeoutMs 2500 -Why 'hebrew keyboard 0x040D' -Condition { ([BkLang]::LangOf($h) -eq 0x040D) }
  if (-not $ok) { Log ('Hebrew layout not active, current=0x' + ('{0:X4}' -f [BkLang]::LangOf($h))) }
  return $ok
}

function Enter-BakaiRobotLock {
  param([string]$FarmId)
  $name = 'Global\BakAI2_NoaDrive'
  if ($FarmId) { $name = $name + '_' + (($FarmId -replace '\D','').TrimStart('0')) }
  $script:__bk_RobotMutex = New-Object System.Threading.Mutex($false, $name)
  $got = $false
  try { $got = $script:__bk_RobotMutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $got = $true }
  if (-not $got) {
    Log 'another BakAI robot holds the NOA lock - exit 10'
    return $false
  }
  $parentId = 0
  try { $parentId = [int](Get-CimInstance Win32_Process -Filter ("ProcessId=" + $PID)).ParentProcessId } catch {}
  $robotFile = '-File\s+\S*(Bakai2_InsemEntry|Bakai2_TreatmentEntry|Bakai2_BcsEntry|Bakai2_Export|Bakai2_MilkDaily|Bakai2_MilkReviewDetail|Bakai2_HerdData|Bakai2_AfimilkLactation|Bakai2_AfimilkRumination|Run-AfimilkLactation|Run-AfimilkRumination|NOA_Export|NOA_Import|Run-DailyExports|Run-MilkReviewSync|Run-VetVisitSync|Run-HerdData)\.ps1'
  $others = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessId -ne $PID -and $_.ProcessId -ne $parentId -and $_.CommandLine -and ($_.CommandLine -match $robotFile)
  })
  if ($others.Count -gt 0) {
    Log ('another NOA robot is running pid ' + $others[0].ProcessId + ' - exit 10')
    try { $script:__bk_RobotMutex.ReleaseMutex() } catch {}
    return $false
  }
  return $true
}

function Exit-BakaiRobotLock {
  try { if ($script:__bk_RobotMutex) { $script:__bk_RobotMutex.ReleaseMutex() } } catch {}
  $script:__bk_RobotMutex = $null
}