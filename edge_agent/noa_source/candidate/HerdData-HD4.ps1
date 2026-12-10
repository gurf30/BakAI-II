# NOA_Export_HerdData_TEST_HD4.ps1 - HD-v4 (29/11/2026, HerdData automatic startup, STAGED ONLY - not deployed,
# never run on a farm PC by this task). HD-v4 is HD-v3 with ONE change: the startup mode. Stages 1-4 now run
# through the shared core 1.21.4 -AutoStartup (Enter-NoaReadyAuto) instead of -StrictStartup, because the owner
# ruled that the single HerdData run must not depend on a hand-prepared NOA state (NOA closed, or left on a
# report window, is now recovered within fixed bounds). Everything else - the single-report gate, the isolated
# folder gate, the screen gate before Ctrl+R, the single export attempt, the workbook gate and the no-overwrite
# save - is byte-for-byte the HD-v3 code. HD-v3 header follows.
# NOA_Export_HerdData_TEST_HD3.ps1 - HD-v3 (29/11/2026, HerdData repair, STAGED ONLY - not deployed, never run
# on a farm PC by this task). Derived byte-for-byte from the proven v23 robot (sha256 a7d563c6..., 41/41
# Test-NoaRobot, deployed on both farms) so the shared startup, guard and single-report code are the proven ones.
# This staged copy runs -Report HerdData and nothing else: every other report value stops at the entry gate with
# exit 46 before any import, file write, window call or key. What the repair changes (HerdData path only):
#   1. stages 1-4 come from the shared core (1.21.4 -AutoStartup in HD-v4): exactly one NOA process at the end
#      of the recovery, the real frame in the foreground, ZERO stale dialogs and ZERO inner windows, NO Enter
#      anywhere for recovery; NOA is started once if it is closed; the only key allowed is one guarded Esc to
#      the recognised export selector. Any state the recovery cannot resolve = exit 14 with no key sent.
#   2. the robot's own detached-label 5 s countdown is REMOVED (the predecessor measured that it drew on
#      labels that are not part of the banner). The visible 5 s countdown + continuous input check now come
#      from the core's Show-NoaExportWarning, which runs inside Start-NoaExport before any key.
#   3. HerdData screen gate BEFORE Ctrl+R: the bare base screen (0 inner windows, 0 dialogs) AND the report
#      title 'הצגת נתונים וטיפול בבני בקר' must be visible, and at least one report grid must exist. Anything
#      else stops with exit 45 and a full screen-text inventory in the log - the 22/11 root cause was
#      "the base screen is assumed open", then Ctrl+E exported nothing (exit 2, no grid).
#   4. Ctrl+R is the core's Ctrl-Phys-Key 0x52 (declared robot input). The private [W]::CtrlKey made the
#      keyboard hook stop the run at vk=0x52 (measured 25/11 00:10).
#   5. exactly ONE export attempt: Assert-NoaGridFocus, one Ctrl+E, then the export selector must be verified
#      as the exact visible foreground NOA-owned FNWNS3 dialog titled 'יצוא נתונים מהמערכת' before the
#      confirm key is sent (the core re-verifies immediately before the key). No Alt menu fallback, no retry:
#      an unverified selector = exit 14 with no key.
#   6. the workbook must BE the HerdData report before anything is saved: A1 = the report title + today's
#      date, exactly the 22 known headers in row 3, >= 100 rows, <= 3 sheets. A mismatch = exit 48, and the
#      workbook is closed WITHOUT saving.
#   7. output: -IsolatedOutDir is REQUIRED and validated by the core's Get-IsolatedPath (no production or sync
#      ancestor, no reparse point, no network path, no fallback default). The file name is the production name
#      but the file is created with -New, so an existing file is never overwritten (exit 49). The run ends with
#      a FILE <name> | <bytes> | SHA256 <hash> line. No upload, no farm key, no HTTP call, no production write.
# NOA_Export_AllEvents_TEST.ps1 - v21.0 (2026-10-31): NEW milk-review flow per owner 31/10/2026 - Report MilkReviews exports the milk-review LIST (ALT -> chet -> bet -> nun, then the standard export keys); Report MilkReviewDetail opens ALT -> chet -> bet -> dalet, picks report 9 in the summary-reports dialog, 2 TABs to the review-number box, types the review number and presses Show, then the standard export keys. Daily now exports the review list every run and, when the list content changed vs the stored sha256 marker, automatically fetches the newest review detail - no agent/AutoCopy coordination needed. Report MilkReviewProbe = one-time calibration screenshots. # NOA_Export_AllEvents_TEST.ps1 - v20.9 (2026-10-29): NEW report VetVisitDetail - exports the cow list of ONE planned doctor visit: reopen the planned-visits list (ALT,,,), select the row with arrows, then ALT,, to open the visit's cow list, then the standard export keys. Parameters -VisitRow (1-based row in the planned list, clamped from the top) and -VisitDate DDMMYYYY (goes into the file name so the auto-import guard can read it). Saves '  DDMMYYYY HHmm.xlsx' into NOAShare, which is exactly what Vet Visit Auto Import looks for. v20.8 (2026-10-29): NEW report VetVisits - the planned doctor visits list ('  ') exported at the END of the Daily sequence so the agent can detect a ready visit in NOA and ask for the visit detail export. Navigation per owner 29/10: ALT ->  ->  -> , then the standard export keys (Alt,,,). Empty list = soft exit 0 (no Excel appears, not an error), and the new file name deliberately does NOT contain ' ' so the vet-visit auto-import detector ignores it. v20.4 (2026-10-25): rolling 30-day export window replaces 1st-of-month (owner decision - self-healing across month rollovers). v20.2: process-aware focus - NOA export dialog is a separate window; focus valid on any NOA-process window, so the final  () reaches the dialog instead of aborting. v20.0: owner wait profile - close 3.2->2s, nav 6->4s, fill 60->15s, excel-open 15->5s, HerdData refresh 15->5s, export keys 2.2->1.7s (per-report total ~90s -> ~40s). v19.9: focus resilience - strong Restore-Focus (minimize+restore) everywhere; export menu sequence retried up to 3x with ESC cleanup (DiagTreat 20:53 aborted mid-export-keys when Excel stole focus). v19.8: Daily children got focus-aborts (exit 9) - parent now grants AllowSetForegroundWindow to each child; log tail auto-uploads for remote diagnosis. v19.7: adds Insem/Calvings/Abortions reports (DOWN 6/7/8) per owner request for full per-event details. v19.6: final calibration. v19.3 (2026-10-25): guard rework - keyboard tripwire removed (false aborts: browser/HID keystrokes elsewhere counted as human input); protection is now focus-based (Check-Focus before every Send, one re-focus attempt). v19 (2026-10-25): multi-report! new -Report types DiagTreat/Exits/DryOff (per-type event lists, DOWN-count config), ListProbe (one-time screenshots of the event-list selector for remote calibration), Daily (orchestrator: ListProbe once + AllEvents + HerdData + calibrated new reports, each as a child run). v18 (2026-10-20): longer patience - fill wait 30s->60s; unified 150s detection loop (new pid OR fresh 'hovrah' workbook in any Excel), instead of ~45s + one fallback pass. Night runs 19-20/10 failed 2x then succeeded warm.
# v55 (29/11/2026, #908 owner-approved): MilkDaily/W257 hardening - Start-NoaExport (not the bare session),
# strict date readback, expected report title + report-grid focus before Ctrl+E, and no private copy of
# the core focus guard (the core 1.14.0+ Test-NoaFocus/Restore-Focus now run). No other flow changed.
# v56 (#909, 29/11/2026): the W257 date readback is now the shared core gate Assert-NoaDateRange.
# v56 (#909): the gate reads every date field with WM_GETTEXT - the only honest cross-process read.
# v56 (#909): v55 read the field with GetWindowText, which returns '' for another process's control,
# v56 (#909): so a CORRECT screen stopped at exit 41 (measured 320013 08:49, both boxes correct).
# v57 (#909): the range is typed in two groups so each date is read from its own box.
# v56 (#909): -ProbeDates is a read-only diagnostic: it stops before Show and exports nothing.
# Keyboard-only export of the NOA 'All events' report to Excel (production folder NOAShare).
# v10: warning banner + steps + countdown + abort on human mouse/keyboard input.
param([ValidateSet('AllEvents','HerdData','DiagTreat','Exits','DryOff','Insem','Calvings','Abortions','VetVisits','VetVisitDetail','MilkReviews','MilkReviewDetail','MilkReviewProbe','ListProbe','ReportsList','Daily','MilkDaily','MilkMarketing','ExportOnly')][string]$Report='AllEvents',
  [string]$Name='',
  [string]$FromDigits='',
  [string]$ToDigits='',
  [string]$VisitRow = '',     # VetVisitDetail: 1-based row in the planned doctor-visits list
  [string]$VisitDate = '',    # VetVisitDetail: DDMMYYYY of the visit (file name for the auto-import guard)
  [string]$ReviewNo = '',     # MilkReviewDetail: review number to fetch; empty = top of the review-number list (newest)
  [int]$SettleSeconds = 0,   # 23/11/2026 (owner A/B test): extra wait after the list is open and before the export keys.
                             # 0 = the proven default timing; 20 = the long-settle scenario, so 4s vs 20s can be compared on one range.
  [string]$ShowKey = '{ENTER}',  # MilkReviewDetail: key that presses the Show button (calibrate with MilkReviewProbe)
  [switch]$ProbeDates,           # #909 diagnostic: dump the W257 dialog fields and stop BEFORE Show.
                                 # Read-only: nothing is shown, nothing is exported. Off by default.
  [string]$IsolatedOutDir = ''   # HD-v3: REQUIRED. The only folder this staged copy may write to. There is no
                                 # default and no fallback: empty, relative, missing, production/sync, redirected
                                 # or network paths stop the run before any import (exit 46).
)

# --- staged single-report gate (HD-v3). This copy is a HerdData test artefact: it refuses every other report
#     BEFORE the guard import, the core import, any file write, any window call and any key.
if($Report -ne 'HerdData'){
  Write-Host ('STAGED COPY: -Report ' + $Report + ' is refused; only HerdData is allowed (exit 46)')
  exit 46
}
# --- isolated output gate (HD-v3). No default, no fallback: the folder must be named explicitly and must
#     already exist; Get-IsolatedPath (core) then rejects production/sync ancestors, reparse points and UNC.
if([string]::IsNullOrWhiteSpace($IsolatedOutDir)){
  Write-Host 'STAGED COPY: -IsolatedOutDir is required (exit 46)'
  exit 46
}
if(-not [IO.Path]::IsPathRooted($IsolatedOutDir)){
  Write-Host 'STAGED COPY: -IsolatedOutDir must be an absolute path (exit 46)'
  exit 46
}
if(-not (Test-Path -LiteralPath $IsolatedOutDir -PathType Container)){
  Write-Host 'STAGED COPY: -IsolatedOutDir must be an existing folder (exit 46)'
  exit 46
}

# --- Bakai farm identity guard (17/11/2026 owner rule). This staged copy loads the guard that sits next to it
#     and pins its bytes: a different guard must not silently change the identity decision. No search path.
$__bakaiGuardPath = Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1'
if(-not (Test-Path -LiteralPath $__bakaiGuardPath)){
  Write-Host 'BAKAI FARM GUARD: Bakai_FarmGuard.ps1 not found next to this robot - refusing to touch NOA. exit 8' -ForegroundColor Red
  exit 8
}
if((Get-FileHash -LiteralPath $__bakaiGuardPath -Algorithm SHA256).Hash -ne '5199dff396ec996e06ecd8b5fd89e3b6147e0ebd90081d6399415d2153922369'){
  Write-Host 'BAKAI FARM GUARD: the staged guard does not match the pinned bytes - refusing to touch NOA. exit 8' -ForegroundColor Red
  exit 8
}
. $__bakaiGuardPath
Assert-BakaiFarm -Quiet

Add-Type -AssemblyName System.Windows.Forms
# --- shared core (rule 7): the only startup implementation. Pinned bytes, no search path, no private copy.
$__corePath = Join-Path $PSScriptRoot 'NOA_RobotCore.ps1'
if(-not (Test-Path -LiteralPath $__corePath)){ Write-Host 'STAGED COPY: NOA_RobotCore.ps1 not found next to this robot (exit 46)'; exit 46 }
if((Get-FileHash -LiteralPath $__corePath -Algorithm SHA256).Hash -ne '81069e94d9876d57ed168bd9b9a55d7b5cc298e87ae662fb9ccaaaa004c1f598'){
  Write-Host 'STAGED COPY: the staged core does not match the pinned bytes (exit 46)'
  exit 46
}
# the core writes its own log lines and diag screenshots into the isolated folder, never into production
$__noaCoreLogDir = $IsolatedOutDir
. $__corePath
try { $null = Get-IsolatedPath $IsolatedOutDir 'probe.tmp' -New }
catch { Write-Host ('STAGED COPY: the isolated folder is refused: ' + $_.Exception.Message + ' (exit 46)'); exit 46 }
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
public class W {
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int pid);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
 [DllImport("user32.dll")] public static extern IntPtr OpenInputDesktop(int flags, bool inherit, int access);
 [DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int c);
 [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h,int i);
 [DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h,int i,int v);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [StructLayout(LayoutKind.Sequential)] public struct LII { public uint cbSize; public uint dwTime; }
 [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
 [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint code, uint type);
 // Ctrl + physical key (virtual-key code), independent of keyboard language
 public static void CtrlKey(byte vk){
   byte ctrl=0x11; uint sc=MapVirtualKey(vk,0); uint scc=MapVirtualKey(ctrl,0);
   keybd_event(ctrl,(byte)scc,0,UIntPtr.Zero);
   System.Threading.Thread.Sleep(80);
   keybd_event(vk,(byte)sc,0,UIntPtr.Zero);
   System.Threading.Thread.Sleep(80);
   keybd_event(vk,(byte)sc,2,UIntPtr.Zero);
   System.Threading.Thread.Sleep(80);
   keybd_event(ctrl,(byte)scc,2,UIntPtr.Zero);
 }
}
"@

$SCRIPT_VERSION = "v57"
function Test-TitleClose([string]$got,[string]$want){
  if($got -like '*|*'){ $got = $got.Substring($got.LastIndexOf('|')+1) }
  $a = ($got -replace '[\s\[\]\"\.]',''); $b = ($want -replace '[\s\[\]\"\.]','')
  if(-not $a -or -not $b){ return $false }
  if($a -eq $b -or $a -like ('*'+$b+'*')){ return $true }
  if($a.Length -lt 3 -or $b.Length -lt 3){ return $false }
  $ga=@(); for($i=0;$i -lt $a.Length-1;$i++){ $ga+=,$a.Substring($i,2) }
  $gb=@(); for($i=0;$i -lt $b.Length-1;$i++){ $gb+=,$b.Substring($i,2) }
  $hit=0; foreach($g in $ga){ if($gb -contains $g){ $hit++ } }
  $den=[Math]::Min($ga.Count,$gb.Count)
  return (([double]$hit/[double]$den) -ge 0.7)
}

$SCRIPT_DATE = "2026-11-29"
# HD-v3: the run log lives in the isolated folder (validated on every write); production is never written.
$logFile = 'herddata_export.log'
function Log($m){ "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m" | Add-Content -LiteralPath (Get-IsolatedPath $IsolatedOutDir $logFile) -Encoding UTF8; Write-Host $m }
Log "=== NOA_Export $SCRIPT_VERSION ($SCRIPT_DATE) report=$Report started ==="

# ---------- v19: DOWN presses from TOP of event-lists selector (after UP x15 clamp). -1 = not calibrated yet ----------
$ReportDown = @{ 'AllEvents'=0; 'DiagTreat'=1; 'Insem'=6; 'Calvings'=7; 'Abortions'=8; 'DryOff'=13; 'Exits'=14 }
# v19.6 FINAL CALIBRATION (25/10/2026 20:40, from owner's full dropdown screenshot, cross-checked with probe_altdown OCR):
# 0=all events, 1=diagnoses and treatments, 2=parentage testing, 3=udder health, 4=weanings, 5=requirements, 6=inseminations, 7=calvings,
# 8=abortions, 9=insemination stop, 10=calves, 11=vaccinations, 12=non-medical treatments, 13=DryOffs, 14=Exits, 15=entries,
# 16=measurements, 17=group transition, 18=body condition, 19=identity change. Selection: 25x UP (clamp at item 0) then N x DOWN.
$ProbeFlag = (Join-Path $IsolatedOutDir 'listprobe_done.txt')
$MilkMarker = (Join-Path $IsolatedOutDir 'milkreview_list.sha')   # v21.0: sha256 of the last exported review list
$MilkListPrefix = ([char[]](0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D5,0x05EA) -join '') + [char]0x0020 + ([char[]](0x05D7,0x05DC,0x05D1) -join '')  # ' '

# ---------- v19: Daily = orchestrator (child runs, one report at a time) ----------
# 24/11/2026 (owner 23:41): a single-report mode must carry its own report name. When the filter
# was typed empty the robot clicked row 1 of the FULL reports list and opened a different report.
$script:ReportNameMap = @{
  'MilkDaily'     = 'חלב יומי לפרה'   # W257 - proven 22/11/2026: the list name starts at the second word
  'MilkMarketing' = 'שיווק חלב ראשוני'   # W270 - name from the exported reports list (22/11/2026)
}

if($Report -eq 'Daily'){
  # HD-v3: the Daily orchestrator started child PowerShell processes and read the production share. It is not
  # part of a HerdData repair and is unreachable behind the entry gate; it is refused explicitly.
  Write-Host 'STAGED COPY: Daily is not available in this copy (exit 46)'
  exit 46
}


# ---------- banner ----------
$H = { param($codes) ([char[]]$codes -join '') }
$tTitle = & $H @(0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x004E,0x004F,0x0041,0x0020,0x05E4,0x05D5,0x05E2,0x05DC)                 # robot NOA operating
$tWarn  = & $H @(0x05D0,0x05DC,0x0020,0x05D2,0x05D5,0x05D2,0x05E2,0x05D5,0x0020,0x05D1,0x05E2,0x05DB,0x05D1,0x05E8,0x0020,0x05D5,0x05D1,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA)   # do not touch mouse & keyboard
$tStep  = & $H @(0x05E9,0x05DC,0x05D1)                                                                                              # step
$tLeft  = & $H @(0x05E0,0x05D5,0x05EA,0x05E8,0x05D5,0x0020,0x05DB)                                                                  # remaining ~
$tSec   = & $H @(0x05E9,0x05E0,0x05D9,0x05D5,0x05EA)                                                                                # seconds
$tAbort = & $H @(0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05E0,0x05E2,0x05E6,0x05E8,0x0020,0x05D1,0x05D2,0x05DC,0x05DC,0x0020,0x05E0,0x05D2,0x05D9,0x05E2,0x05D4)   # robot stopped: touch detected

$scr = [System.Windows.Forms.SystemInformation]::VirtualScreen   # v19.4: banner spans both monitors (NOA is on the 2nd)
# v44 (rule 7, owner 24/11/2026): the banner implementation lives in the shared core only.
# Two detached labels stay so the older status lines have somewhere to write; no banner window here.
$form = $null
$lbl1 = New-Object System.Windows.Forms.Label
$lbl2 = New-Object System.Windows.Forms.Label

$TOTAL_STEPS = 7
$script:stepNo = 0; $script:stepName=''; $script:remainTotal = 90
function Set-Step($n,$name,$remain){ $script:stepNo=$n; $script:stepName=$name; $script:remainTotal=$remain; Set-Stage $n $TOTAL_STEPS $name }
function Close-Banner(){ Hide-Banner }


function Save-Diag($tag){
  try {
    Add-Type -AssemblyName System.Drawing
    # v19.4: capture the FULL virtual screen (both monitors) - NOA runs on the 2nd monitor
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size)
    # HD-v3: diagnostics land in the isolated folder only (validated, never overwritten)
    $f = Get-IsolatedPath $IsolatedOutDir ('diag_' + (Get-Date).ToString('HHmmss') + '_' + $tag + '.png') -New
    $bmp.Save($f,[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    Log "DIAG screenshot: $f"
  } catch { Log "DIAG screenshot failed: $($_.Exception.Message)" }
}

# ---------- human-input guard ----------
$MOUSE_THRESHOLD_PX = 250   # v54 (27/11/2026): aligned with the core __bk_MouseLimitPx=250 - a robot must never declare a lower guard limit than the shared core
$script:lastMouse = [System.Windows.Forms.Cursor]::Position
function Abort-Run($reason){
  Log "ABORTED: $reason - at step $($script:stepNo) ($($script:stepName))"
  # HD-v3: this robot owns no banner form any more ($form is $null); the core's Stop-Human draws the stop notice.
  try { $lbl1.Text = $tAbort } catch {}
  Start-Sleep 4; Close-Banner; Send-ExportLog; exit 9
}
# ---------- HD-v3: no upload, no farm key, no HTTP call. The staged run keeps every byte on this machine.
function Send-ExportLog(){ return }
# v19.3: the real danger of typing elsewhere is that our keystrokes land in the wrong window. So before EVERY Send,
# verify the foreground window is still NOA; if not, re-focus once and only then abort if focus was really lost.
$script:FocusHwnd = [IntPtr]::Zero
# v55 (#908): the private Test-NoaFocus / Restore-Focus copies were REMOVED. They shadowed the core
# guard through the core's own compatibility rule, and the private version accepted any foreground
# window of the NOA pid - including the 694x15 status strip that swallows keystrokes (measured at
# AVIDAN-AFI, 26/11/2026). The core (1.14.0+) owns this guard; Check-Focus stays as the robot's
# abort adapter so every existing call site keeps its behaviour.
function Check-Focus(){
  if(Assert-NoaForeground 'check-focus'){ return }
  $fg = [W]::GetForegroundWindow()
  Abort-Run ("NOA lost keyboard focus (expected $($script:FocusHwnd), foreground $fg) - re-focus failed twice")
}
# Send keys, then re-baseline (our own keystrokes must not count as human input)
# Wait with banner countdown and human-input check every 200ms
function Wait-Smart($sec){
  $end=(Get-Date).AddSeconds($sec); $start=Get-Date
  while((Get-Date) -lt $end){
    Start-Sleep -Milliseconds 200
    Check-Human
  }
  $script:remainTotal = [math]::Max(0,$script:remainTotal-$sec)
}

# ---------- HD-v3: the 5 s countdown moved into the core (Show-NoaExportWarning, called by Start-NoaExport).
# The predecessor measured that this robot drew the countdown on two labels that are not part of the banner,
# so the owner saw no countdown. The core draws it on the visible banner and checks the input guard every
# 200 ms; a key press or mouse move during it stops the run through the core's own guard.

try {
Set-Step 1 ((& $H @(0x05DE,0x05E2,0x05DC,0x05D4,0x0020,0x05D0,0x05EA,0x0020,0x004E,0x004F,0x0041))) 85
$NOA_EXE = "C:\Program Files\NOA\hlv\application\noa.exe"
# ---- stages 1-4: one shared procedure in the core (rule 7, owner 24/11/2026) ----
$__stages = @('זהות','באנר','אתחול נועה','ניקוי חלונות','ניווט','בחירת דוח','פרמטרים')
$rangeText = ($Report + '  ' + $FromDigits + '-' + $ToDigits)
# HD-v4: -AutoStartup = the core's bounded startup recovery (start a closed NOA once, activate the verified frame,
# one guarded Esc for the recognised export selector, one shared cleanup round for leftover inner windows).
# No Enter, no typing, no other dialog answered, no other application touched; anything unresolved = exit 14.
$p = Start-NoaExport $tTitle $rangeText $__stages -AutoStartup
$script:FocusHwnd = (Get-NoaMainHandle $p)
$script:NOAPID = [uint32]$p.Id
# v20.5: explicit lock-screen detection - a locked workstation blocks all focus/keys; report it clearly, not as a focus failure
$dt = [W]::OpenInputDesktop(0, $false, 0)
if($dt -eq [IntPtr]::Zero){ Log "ABORTED: workstation is LOCKED - unlock the PC (display can stay off); NOA export needs an interactive desktop"
  Set-Content -LiteralPath (Get-IsolatedPath $IsolatedOutDir '_locked_flag.txt') -Value (Get-Date -Format yyyy-MM-dd) -Encoding ASCII
  Close-Banner; Send-ExportLog; exit 10 }
[void][W]::CloseDesktop($dt)
Log ("NOA ready for the export (PID " + $p.Id + ")")
Set-Step 2 ((& $H @(0x05E1,0x05D5,0x05D2,0x05E8,0x0020,0x05D7,0x05DC,0x05D5,0x05E0,0x05D5,0x05EA))) 83

# ---- v47 (owner 25/11/2026): never trust that the report on screen is the report we asked for ----
# Three checks on the event-list path: the event-type selector really opened, the keys went to NOA,
# and after ENTER the report window carries the requested event type. A mismatch stops the run
# instead of typing dates into an unknown screen and exporting whatever is displayed.
$script:EventTypeName = @{
  'AllEvents'='כל האירועים'; 'DiagTreat'='אבחנות וטיפולים'; 'Insem'='הזרעות'
  'Calvings'='המלטות'; 'Abortions'='הפלות'; 'DryOff'='יבושים'; 'Exits'='יציאות'
}
if(-not ('BkDump2' -as [type])){
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkDump2 {
  public delegate bool EP(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EP cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out R r);
  public struct R { public int L,T,Rr,B; }
  public static string TitleOf(IntPtr h){ var sb = new StringBuilder(300); GetWindowTextW(h, sb, 300); return sb.ToString(); }
  public static List<string> All(IntPtr root){
    var o = new List<string>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(!IsWindowVisible(h)){ return true; }
      var c = new StringBuilder(64); GetClassName(h, c, 64);
      var t = new StringBuilder(300); GetWindowTextW(h, t, 300);
      R r; GetClientRect(h, out r);
      var s = t.ToString().Trim();
      if(s.Length > 0){ o.Add(c.ToString() + "|" + (r.Rr-r.L) + "x" + (r.B-r.T) + "|" + s); }
      return true;
    }, IntPtr.Zero);
    return o;
  }
}
"@
}
function Log-Focus($tag){
  try {
    $fg = [W]::GetForegroundWindow()
    $fgpid = [uint32]0
    [void][W]::GetWindowThreadProcessId($fg, [ref]$fgpid)
    Log ("focus@ " + $tag + ": fg pid=" + $fgpid + " title='" + [BkDump2]::TitleOf($fg) + "' noaPid=" + $script:NOAPID)
  } catch { Log ("focus@ " + $tag + ": unavailable") }
}

if(@('AllEvents','DiagTreat','Exits','DryOff','Insem','Calvings','Abortions') -contains $Report){
$down = $ReportDown[$Report]
if($down -lt 0){ Log "ERROR: report $Report has no calibrated DOWN count yet"; Close-Banner; exit 6 }
$from = if($FromDigits -match '^\d{6}$'){ $FromDigits } else { (Get-Date).AddDays(-30).ToString('ddMMyy') }   # v42 (24/11/2026): backfill passes the real range; default stays the rolling 30-day window
$to   = if($ToDigits -match '^\d{6}$'){ $ToDigits } else { (Get-Date).ToString('ddMMyy') }   # v42: end of the requested range

Set-Step 3 ((& $H @(0x05E4,0x05D5,0x05EA,0x05D7,0x0020,0x05D3,0x05D5,0x05D7,0x0020,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD))) 80
# v50 (owner 25/11/2026, "בשלב 3 לא היה חלון נבחר"): the report menu opens only when NOA's own
# frame owns the focus. Another window in front - the Excel of the previous export, the chat
# browser - swallowed ALT+pe-ayin-shin, nothing was selected, and the run then typed into a
# foreign window. Now: force NOA to the front, verify it, and retry the whole navigation until
# the selector window is really on screen. No selector after 3 tries = exit 49, no typing at all.
$selFound = $false
foreach($navTry in 1..3){
  Front-Win $p.MainWindowHandle
  Start-Sleep -Milliseconds 500
  if(-not (Test-NoaFocus)){ Log ('stage3: NOA is not the foreground window (try ' + $navTry + ')'); Start-Sleep -Milliseconds 700; continue }
  Send '%' 300; Send ([string][char]0x05E2) 300; Send ([string][char]0x05E9) 700
  1..3 | % { Send '{TAB}' 120 }
  $texts = @([BkDump2]::All($p.MainWindowHandle))
  $sel = @($texts | Where-Object { $_ -like '*רשימות ארועים*' })
  Log ('selector try ' + $navTry + ': ' + $sel.Count + ' -> ' + ($sel -join ' | '))
  if($sel.Count -gt 0){ $selFound = $true; break }
  Log ('selector did not open (try ' + $navTry + ') - closing the menu and retrying')
  Send '{ESC}' 300
}
if(-not $selFound){ Log 'WARN: the selector window was not visible to the enumeration in 3 tries - continuing, the report title check after ENTER decides (this enumeration is unreliable: 0 windows were reported on runs that exported correctly)'; Save-Diag 'no_selector' }
Log-Focus 'selector-open'
1..20 | % { Send '{UP}' 60 }   # clamp at list top (item 0 = all events); 20 covers the 20-item list
if($down -gt 0){ 1..$down | % { Send '{DOWN}' 60 } }
Log-Focus ('after-down-' + $down)
Wait-Smart 1
Save-Diag ("sel_" + $Report)

Set-Step 4 ((& $H @(0x05DE,0x05D6,0x05D9,0x05DF,0x0020,0x05EA,0x05D0,0x05E8,0x05D9,0x05DB,0x05D9,0x05DD))) 70
Send '{TAB}' 200; Send $from 150
Send '{TAB}' 200; Send $to 150

Send '{TAB}' 200
Send '{ENTER}' 500
Log "report started: $from to $to - waiting 15s (v20 owner values)"

Set-Step 5 ((& $H @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05DE,0x05D9,0x05DC,0x05D5,0x05D9,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 25
Wait-Smart 15
Log-Focus 'after-enter'
$wantEvent = $script:EventTypeName[$Report]
$texts2 = @([BkDump2]::All($p.MainWindowHandle))
$rep = @($texts2 | Where-Object { $_ -like '*רשימת ארועי*' })
$statusLine = @($texts2 | Where-Object { $_ -like '*FNHELP*' })
Log ('report window: ' + ($rep -join ' | '))
Log ('status bar: ' + ($statusLine -join ' | '))
if($rep.Count -eq 0){ Log 'WARN: no report window title found after ENTER - the selection could not be verified (continuing)'; Save-Diag 'no_report' }
# v53 (owner 25/11/2026 "תקן"): NOA spells the all-events report 'כל הארועים' with one yod,
# while the map and the file name carry 'כל האירועים'. Accept both spellings so a correct
# report is never rejected by the selection gate.
$acceptedNames = switch($Report){ 'AllEvents' { @('כל האירועים','כל הארועים') } default { @($wantEvent) } }
$hitName = @($rep | Where-Object { $t = $_; @($acceptedNames | Where-Object { $t -like ('*' + $_ + '*') }).Count -gt 0 })
if($hitName.Count -eq 0 -and $wantEvent){ $hitName = @($rep | Where-Object { Test-TitleClose $_ $wantEvent }) }
if($hitName.Count -eq 0){ Log ("GATE: wrong report on screen - wanted '" + $wantEvent + "', got: " + ($rep -join ' | ') + ' (exit 48)'); Save-Diag 'wrong_report'; Close-Banner; Send-ExportLog; exit 48 }
$statusText = ($statusLine -join ' ')
if($statusText -match 'נשלפו'){ Log ('typing verified: ' + $statusText) } else { Log ('WARN: status bar does not confirm fetched rows: ' + $statusText) }
Log ('selection verified: ' + $hitName[0])
}
elseif($Report -eq 'ListProbe'){
Send '%'; Send ([string][char]0x05E2); Send ([string][char]0x05E9) 1500
1..3 | % { Send '{TAB}' 200 }
1..15 | % { Send '{UP}' 100 }
Wait-Smart 1
Mark-Self
Save-Diag 'probe_list'
Send '%{DOWN}' 800
Mark-Self
Save-Diag 'probe_altdown'
Send '{END}' 600
Mark-Self
Save-Diag 'probe_end'
Send '{PGUP}' 500
Mark-Self
Save-Diag 'probe_pgup'
Send '{PGUP}' 500
Mark-Self
Save-Diag 'probe_pgup2'
  # HD-v3: the LISTPROBE branch used to create the production NOAShare _robot_test folder here (a write
  # outside the isolated folder). That line is removed: every write of this staged copy is isolated.
Set-Content -LiteralPath $ProbeFlag -Value ((Get-Date).ToString('s') + ' listprobe done')
Log "LISTPROBE: done - 5 screenshots saved for remote calibration"
Send '{ESC}' 500
Close-NoaWindows $p | Out-Null
Close-Banner
exit 0
}
elseif($Report -eq 'VetVisitDetail'){
# v20.9 (owner 29/10/2026): planned-visits list -> arrow-select the visit -> ALT,, opens that visit's cow list,
# then the standard export dialog. -VisitRow is 1-based and clamped from the list top.
$row = 0
[void][int]::TryParse(([string]$VisitRow -replace '[^0-9]',''), [ref]$row)
if($row -lt 1){ Log "ERROR: VetVisitDetail needs -VisitRow >= 1 (row in the planned visits list)"; Close-Banner; exit 7 }
Set-Step 3 ((& $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D9,0x0020,0x05E8,0x05D5,0x05E4,0x05D0,0x0020,0x05DE,0x05EA,0x05D5,0x05DB,0x05E0,0x05E0,0x05D9,0x05DD))) 80
Send '%' 350
if(-not (Test-NoaFocus)){ Abort-Run 'VetVisitDetail: focus lost after Alt' }
Send ([string][char]0x05E2) 350
Send ([string][char]0x05D1) 300
Send ([string][char]0x05E0) 900
Wait-Smart 4
1..40 | % { Send '{UP}' 60 }                       # clamp at the first row
if($row -gt 1){ 1..($row-1) | % { Send '{DOWN}' 80 } }
Wait-Smart 1
Mark-Self
Save-Diag 'vetdetail_selected'
Log "VetVisitDetail: selected row $row - opening the visit list (ALT,,)"
Send '%' 350
if(-not (Test-NoaFocus)){ Abort-Run 'VetVisitDetail: focus lost after Alt (visit menu)' }
Send ([string][char]0x05E4) 350
Send ([string][char]0x05E2) 700
Wait-Smart 3
Mark-Self
Save-Diag 'vetdetail_list'
}
elseif($Report -eq 'VetVisits'){
# v20.8 (owner 29/10/2026): ALT ->  ->  ->  opens the planned doctor-visits list; the
# standard export dialog (Alt,,,) follows below like every other report.
Set-Step 3 ((& $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D9,0x0020,0x05E8,0x05D5,0x05E4,0x05D0,0x0020,0x05DE,0x05EA,0x05D5,0x05DB,0x05E0,0x05E0,0x05D9,0x05DD))) 80
Send '%' 350
if(-not (Test-NoaFocus)){ Abort-Run 'VetVisits: focus lost after Alt' }
Send ([string][char]0x05E2) 350
if(-not (Test-NoaFocus)){ Abort-Run 'VetVisits: focus lost after ayin' }
Send ([string][char]0x05D1) 300
Send ([string][char]0x05E0) 900
Wait-Smart 4
Mark-Self
Save-Diag 'vetvisits_list'
}
elseif($Report -eq 'MilkReviews'){
# v21.0 (owner 31/10/2026): milk-review list - ALT -> chet -> bet -> nun, then the standard export keys below.
Set-Step 3 ((& $H @(0x05E8,0x05E9,0x05D9,0x05DE,0x05EA,0x0020,0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D5,0x05EA,0x0020,0x05D7,0x05DC,0x05D1))) 80
Send '%' 350
if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviews: focus lost after Alt' }
Send ([string][char]0x05D7) 350
if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviews: focus lost after chet' }
Send ([string][char]0x05D1) 300
Send ([string][char]0x05E0) 900
Wait-Smart 4
Mark-Self
Save-Diag 'milkreviews_list'
}
elseif($Report -eq 'MilkReviewDetail'){
# v41 (owner 24/11/2026): the summary-reports window and the parameters dialog are MDI CHILD
# windows of the NOA frame, so a top-level scan found nothing and the run stopped before any
# click on report 9. The search now walks the child tree first, then the top level.
# v40 (owner 23/11/2026): report 9 was never selected. The old body clamped the list with UP x25 /
# DOWN x8 keyboard presses; measured at Avidan the parameters dialog never opened, so Ctrl+E hit the
# frame and no Excel appeared - it looked like an export failure (exit 2) but it was a selection
# failure. The selection is mouse driven: bring the NOA frame and the summary-reports window onto the
# screen, then a REAL double click on the row of the previous milk-review report (row 9, about 166 px
# from the window top) and confirm the parameters dialog title before typing anything.
Set-Step 3 ((& $H @(0x05D1,0x05E7,0x05D5,0x05E8,0x05EA,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05DE,0x05E1,0x05D5,0x05DE,0x05DB,0x05EA))) 80
if(-not ('NOAUI' -as [type])) {
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class NOAUI {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr root, EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, IntPtr e);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  public static IntPtr FindTop(uint pid, string part){
    IntPtr found = IntPtr.Zero;
    EnumWindows(delegate(IntPtr h, IntPtr p){
      uint wp; GetWindowThreadProcessId(h, out wp);
      if(wp != pid || !IsWindowVisible(h)) return true;
      StringBuilder t = new StringBuilder(256); GetWindowText(h, t, 256);
      if(t.ToString().IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static IntPtr FindChild(IntPtr root, string part){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr p){
      if(!IsWindowVisible(h)) return true;
      StringBuilder t = new StringBuilder(300); GetWindowText(h, t, 300);
      if(t.ToString().IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static IntPtr FindAny(IntPtr root, uint pid, string part){
    IntPtr h = FindChild(root, part);
    if(h != IntPtr.Zero) return h;
    return FindTop(pid, part);
  }
  public static string TitleOf(IntPtr h){
    if(h == IntPtr.Zero) return "";
    StringBuilder t = new StringBuilder(256); GetWindowText(h, t, 256);
    return t.ToString();
  }
  public static void DblClick(int x, int y){
    POINT save; GetCursorPos(out save);
    SetCursorPos(x, y); System.Threading.Thread.Sleep(120);
    mouse_event(0x0002, 0, 0, 0, IntPtr.Zero); mouse_event(0x0004, 0, 0, 0, IntPtr.Zero);
    System.Threading.Thread.Sleep(80);
    mouse_event(0x0002, 0, 0, 0, IntPtr.Zero); mouse_event(0x0004, 0, 0, 0, IntPtr.Zero);
    System.Threading.Thread.Sleep(150);
    SetCursorPos(save.X, save.Y);
  }
}
"@
}
$listWord   = ([char[]](0x05E1,0x05D9,0x05DB,0x05D5,0x05DD,0x0020,0x05DC,0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05EA) -join '')
$paramsWord = ([char[]](0x05E4,0x05E8,0x05DE,0x05D8,0x05E8,0x05D9,0x05DD) -join '')
$namePart   = ([char[]](0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05EA,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05E7,0x05D5,0x05D3,0x05DE,0x05D5,0x05EA) -join '')
$noaPid = [uint32]$p.Id
$navOk = $false
for($try = 1; $try -le 3 -and -not $navOk; $try++){
  Send '%' 350
  if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviewDetail: focus lost after Alt' }
  Send ([string][char]0x05D7) 350
  if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviewDetail: focus lost after chet' }
  Send ([string][char]0x05D1) 300
  Send ([string][char]0x05D3) 1200
  Wait-Smart 4
  if([NOAUI]::FindAny($p.MainWindowHandle, $noaPid, $listWord) -ne [IntPtr]::Zero){ $navOk = $true }
  Log "MilkReviewDetail: nav attempt $try ok=$navOk"
}
Mark-Self
Save-Diag 'milkdetail_dialog'
if(-not $navOk){ Log 'MilkReviewDetail: the summary-reports list did not open'; Close-Banner; Send-ExportLog; exit 31 }
$listWin = [NOAUI]::FindAny($p.MainWindowHandle, $noaPid, $listWord)
[void][NOAUI]::SetWindowPos($p.MainWindowHandle, [IntPtr]::Zero, 0, 0, 1900, 1030, 0x0004)
Start-Sleep -Milliseconds 600
[void][NOAUI]::SetWindowPos($listWin, [IntPtr]::Zero, 40, 40, 0, 0, 0x0001 -bor 0x0004)
Start-Sleep -Milliseconds 500
[void][NOAUI]::SetForegroundWindow($p.MainWindowHandle)
Start-Sleep -Milliseconds 400
$lr = New-Object NOAUI+RECT
[void][NOAUI]::GetWindowRect($listWin, [ref]$lr)
$clickX = [int](($lr.L + $lr.R) / 2)
Log "MilkReviewDetail: list window $($lr.L),$($lr.T) $($lr.R-$lr.L)x$($lr.B-$lr.T) clickX=$clickX"
$hit = $false
$usedOff = 0
foreach($off in @(166,164,168,162,170)){
  $clickY = $lr.T + $off
  if($clickY -gt ($lr.B - 4)){ continue }
  if($clickX -gt 1900 -or $clickY -gt 1030){ Log "MilkReviewDetail: click point $clickX,$clickY is outside the screen"; break }
  [NOAUI]::DblClick($clickX, $clickY)
  Mark-Self
  Wait-Smart 4
  $dlg = [NOAUI]::FindAny($p.MainWindowHandle, $noaPid, $paramsWord)
  if($dlg -ne [IntPtr]::Zero){
    $title = [NOAUI]::TitleOf($dlg)
    Log "MilkReviewDetail: offset $off -> dialog params=$($title.Contains($paramsWord)) history=$($title.Contains($namePart))"
    if($title.Contains($paramsWord) -and $title.Contains($namePart)){ $hit = $true; $usedOff = $off; break }
    Send '{ESC}' 400
    Wait-Smart 2
  } else {
    Log "MilkReviewDetail: offset $off -> no parameters dialog"
  }
}
Mark-Self
Save-Diag 'milkdetail_item9'
if(-not $hit){
  Log 'MilkReviewDetail: report 9 parameters dialog was not reached'
  Save-Diag 'milkdetail_row9_fail'
  Close-Banner
  Send-ExportLog
  exit 12
}
Log "MilkReviewDetail: report 9 parameters dialog confirmed at offset $usedOff"
Send '{TAB}' 300
Send '{TAB}' 300
if($ReviewNo -ne ''){ Send $ReviewNo 400 }
Wait-Smart 1
Mark-Self
Save-Diag 'milkdetail_reviewno'
Send $ShowKey 600
Log "MilkReviewDetail: Show sent ($ShowKey) - waiting 200s for the report (owner report 23/11/2026: the detail report needs ~3 minutes)"
Set-Step 4 ((& $H @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05D9,0x05E6,0x05D9,0x05E8,0x05EA,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 60
Wait-Smart 200
Mark-Self
Save-Diag 'milkdetail_report'
}
elseif($Report -eq 'MilkReviewProbe'){
# v21.0: one-time calibration - screenshots of every step so the numbers can be verified remotely.
Send '%' 350; Send ([string][char]0x05D7) 350; Send ([string][char]0x05D1) 300; Send ([string][char]0x05D3) 900
Wait-Smart 2
Mark-Self
Save-Diag 'probe_milk_dialog'
1..25 | % { Send '{UP}' 60 }
1..8  | % { Send '{DOWN}' 80 }
Wait-Smart 1
Mark-Self
Save-Diag 'probe_milk_item9'
Send '{TAB}' 300
Mark-Self
Save-Diag 'probe_milk_tab1'
Send '{TAB}' 300
Mark-Self
Save-Diag 'probe_milk_tab2'
Send '1' 400
Mark-Self
Save-Diag 'probe_milk_typed'
Log "MILKPROBE: done - 5 screenshots saved for remote calibration"
Send '{ESC}' 500
Close-NoaWindows $p | Out-Null
Close-Banner
exit 0
}
elseif($Report -eq 'ExportOnly'){
  # the report is already open on screen: skip navigation and go straight to the one export routine
  Set-Step 4 ((& $H @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D4))) 60
  Log 'ExportOnly: the report is already displayed - running the standard export stage'
}
elseif($Report -eq 'ReportsList' -or $Report -eq 'MilkDaily' -or $Report -eq 'MilkMarketing'){
# v23 (owner 21/11/2026): generic reports list. ALT + zayin + resh opens the NOA reports list window;
# the standard export stage below then exports it with Ctrl+E like every other list robot.
Set-Step 3 ((& $H @(0x05E8,0x05E9,0x05D9,0x05DE,0x05EA,0x0020,0x05D3,0x05D5,0x05D7,0x05D5,0x05EA))) 80
Add-Type @"
using System; using System.Text; using System.Runtime.InteropServices;
public class RW {
 [DllImport("user32.dll", CharSet=CharSet.Auto)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
 [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr p);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
 public delegate bool EnumProc(IntPtr h, IntPtr p);
 public struct RECT { public int L,T,R,B; }
 public static int CountBig(IntPtr root, int minW, int minH){
   int n = 0;
   EnumChildWindows(root, delegate(IntPtr h, IntPtr p){
     StringBuilder c = new StringBuilder(128); GetClassName(h, c, 128);
     if(c.ToString().Equals("FNWND3", StringComparison.OrdinalIgnoreCase) && IsWindowVisible(h)){
       RECT r; GetWindowRect(h, out r);
       if((r.R-r.L) >= minW && (r.B-r.T) >= minH) n++;
     }
     return true;
   }, IntPtr.Zero);
   return n;
 }
}
"@
$opened = $false
for($t=1; $t -le 5 -and -not $opened; $t++){
  Check-Human
  Send '{ESC}' 300
  Send '%' 350
  if(-not (Test-NoaFocus)){ Log "reportslist: focus lost after Alt (attempt $t)"; continue }
  Send ([string][char]0x05D6) 450
  Send ([string][char]0x05E8) 1200
  Wait-Smart 4
  # v1.15.0 (26/11/2026): the absolute 800x500 test failed on AVIDAN-AFI while the list was open
  # (1053x414 with a 1023x330 grid) - the list is now recognised by its title, in the shared core.
  if(Test-NoaReportsListOpen $p){ $opened = $true }
  Log "reportslist: navigation attempt $t - list window open = $opened"
}
if(-not $opened){ Log "ERROR: reports list window did not open (ALT zayin resh)"; Close-Banner; Send-ExportLog; exit 8 }
Mark-Self
Save-Diag 'reportslist_open'
Wait-Smart 2
if($Report -ne 'ReportsList'){
  # 24/11/2026: never filter with an empty name. An empty box leaves the full list on screen, and the
  # first row is not the requested report - that is how the wrong report got exported today.
  $singleName = if($script:ReportNameMap.ContainsKey($Report)){ $script:ReportNameMap[$Report] } else { $Name }
  $singleName = ($singleName -replace '^\s*(דו"ח|דוח)\s*','').Trim()
  if([string]::IsNullOrWhiteSpace($singleName)){ Log ('ERROR: report name is empty for ' + $Report + ' - refusing to select a report (exit 47)'); Close-Banner; Send-ExportLog; exit 47 }
  Log ("report name for " + $Report + ": '" + $singleName + "'")
  Set-Step 4 ((& $H @(0x05D1,0x05D7,0x05D9,0x05E8,0x05EA,0x0020,0x05D3,0x05D5,0x05D7))) 70
  Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class SG {
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr h, int m, IntPtr w, string l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetFocus();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
  public struct RECT { public int L,T,R,B; }
  public static List<IntPtr> All(IntPtr root, string cls, int minW, int minH){
    var o = new List<IntPtr>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var sb = new StringBuilder(64); GetClassName(h, sb, 64);
      if(sb.ToString().Equals(cls, StringComparison.OrdinalIgnoreCase) && IsWindowVisible(h)){
        RECT r; GetClientRect(h, out r);
        if((r.R-r.L) >= minW && (r.B-r.T) >= minH){ o.Add(h); }
      }
      return true;
    }, IntPtr.Zero);
    return o;
  }
  public static string Text(IntPtr h){ var sb=new StringBuilder(256); GetWindowTextW(h,sb,256); return sb.ToString(); }
  public static void Put(IntPtr h, string t){ SendMessageW(h, 0x000C, IntPtr.Zero, t); }
  public static void Click(IntPtr h){ SendMessage(h, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
  public static void FocusIt(IntPtr h){
    uint tid = GetWindowThreadProcessId(h, IntPtr.Zero);
    IntPtr fg = GetFocus();
    uint mine = fg == IntPtr.Zero ? tid : GetWindowThreadProcessId(fg, IntPtr.Zero);
    AttachThreadInput(mine, tid, true); SetFocus(h); AttachThreadInput(mine, tid, false);
  }
  public static void RealDoubleClick(int x, int y){
    SetCursorPos(x, y); System.Threading.Thread.Sleep(120);
    mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero); mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    System.Threading.Thread.Sleep(80);
    mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero); mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
  }
}
"@
  Add-Type @"
using System; using System.Runtime.InteropServices;
public class GR {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L; public int T; public int R; public int B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, ref RECT r);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  public static void Click(IntPtr h){ SendMessage(h,0x00F5,IntPtr.Zero,IntPtr.Zero); }
}
"@
  $main = $p.MainWindowHandle
  $listWin = [IntPtr]::Zero
  # v1.17.0 (28/11/2026, AVIDAN-AFI): the list is found by its title, never by size. The old
  # 800x500 test missed the real 1053x414 list and killed the run with exit 9.
  if(Get-Command Get-NoaReportsListHandle -ErrorAction SilentlyContinue){
    $listWin = Get-NoaReportsListHandle $p
  }
  if($listWin -eq [IntPtr]::Zero){
    foreach($hwL in @([SG]::All($main,'FNWND3',800,500))){ $listWin = $hwL }
  }
  if($listWin -eq [IntPtr]::Zero){ Log "single: list window not found"; Close-Banner; exit 9 }
  $filt = [IntPtr]::Zero
  foreach($e in @([SG]::All($listWin,'Edit',60,15))){ $filt = $e }
  if($filt -eq [IntPtr]::Zero){ Log "single: filter box not found"; Close-Banner; exit 9 }
  $wantName = $singleName
  Check-Human
  [SG]::Put($filt,'')
  Start-Sleep -Milliseconds 300
  [SG]::FocusIt($filt)
  Start-Sleep -Milliseconds 300
  Mark-Self
  Send $wantName 1500
  Mark-Self
  Wait-Smart 3
  Log ("single: filter typed as '" + $wantName + "' - field holds '" + [SG]::Text($filt) + "'")
  $grid = [IntPtr]::Zero
  foreach($g in @([SG]::All($listWin,'pbdw',200,80))){ $grid = $g }
  if($grid -eq [IntPtr]::Zero){ Log "single: list grid not found"; Close-Banner; exit 9 }
  $cr = New-Object SG+RECT
  [void][SG]::GetClientRect($grid,[ref]$cr)
  $gw = [int]($cr.R - $cr.L); $gh = [int]($cr.B - $cr.T)
  $org = New-Object SG+RECT
  # 23/11/2026 (owner report): the list grid is a native PowerBuilder child, so the
  # WinForms PointToScreen wrapper threw and the robot killed itself with "could not
  # locate the grid" before it ever double-clicked. Use GetWindowRect on the handle.
  $gr = New-Object GR+RECT
  [void][GR]::GetWindowRect($grid,[ref]$gr)
  $gw = [int]($gr.R - $gr.L); $gh = [int]($gr.B - $gr.T)
  if($gw -le 0 -or $gh -le 0){ Log ("single: grid has no size " + $gw + "x" + $gh + " - exit 9"); Save-Diag "single_grid_nosize"; Close-Banner; exit 9 }
  $cx = [int]($gr.L + ($gw/2)); $cy = [int]($gr.T + 30)
  Log ("single: grid ${gw}x${gh} at " + $gr.L + "," + $gr.T + " - double clicking row 1 at " + $cx + "," + $cy)
  Mark-Self
  [SG]::RealDoubleClick($cx,$cy)
  Mark-Self
  Wait-Smart 5
  $dlg = [IntPtr]::Zero
  foreach($hwD in @([SG]::All($main,'FNWND3',150,80))){ if($hwD -ne $listWin){ $dlg = $hwD } }
  if($dlg -eq [IntPtr]::Zero){ Log "single: the parameter dialog did not open - exit 12"; Save-Diag 'single_no_dialog'; Close-Banner; exit 12 }
  Log ("single: dialog opened - " + [SG]::Text($dlg))
  Set-Step 5 ((& $H @(0x05EA,0x05D0,0x05E8,0x05D9,0x05DB,0x05D9,0x05DD))) 60
  Check-Human
  if($ProbeDates){ Log 'single: PROBE MODE - field inventory BEFORE typing (read-only)'; Show-NoaFieldInventory $dlg 'W257' }
  # 23/11/2026: the W257 date box is a PowerBuilder PBEDIT (control id 17), not a Win32 Edit.
  $cands = @([SG]::All($dlg,'PBEDIT',1,1))
  if($cands.Count -lt 1){ $cands = @([SG]::All($dlg,'Edit',1,1)) }
  foreach($cw in $cands){ $cwr = New-Object GR+RECT; [void][GR]::GetWindowRect($cw,[ref]$cwr); Log ('single: edit id=' + [GR]::GetDlgCtrlID($cw) + ' at ' + $cwr.L + ',' + $cwr.T + ' ' + ($cwr.R-$cwr.L) + 'x' + ($cwr.B-$cwr.T)) }
  foreach($bw2 in @([SG]::All($dlg,'Button',1,1))){ Log ('single: button id=' + [GR]::GetDlgCtrlID($bw2)) }
  $edits = @($cands | Where-Object { [GR]::GetDlgCtrlID($_) -eq 17 })
  if($edits.Count -lt 1){ $edits = @($cands) }
  if($edits.Count -lt 1){ Log "single: no date field in the dialog - exit 40"; Save-Diag 'single_no_dates'; Close-Banner; exit 40 }
  [SG]::FocusIt($edits[0])
  Start-Sleep -Milliseconds 500
  Mark-Self
  # Owner 23/11/2026: W270 takes the start date, TAB, the end date; W257 takes 12 digits.
  $observed = @()
  if($Report -eq 'MilkMarketing'){ Send $FromDigits 1200; Send '{TAB}' 800; Send $ToDigits 1500 }
  else {
    # v58 (#909, measured 320013 29/11/2026 09:07, job 6b0beb5c7041797995338193): PowerBuilder
    # AUTO-ADVANCES the caret from the start box to the end box the moment the start date is complete.
    # v57 read "the focused box" after typing the start date, so it read the END box and got its old
    # value 291126 - a correct screen then stopped at exit 41. Each date is now read from the handle of
    # the box it was typed into, and the shared role gate refuses a value that came from the wrong box.
    $startBox = $edits[0]
    Send $FromDigits 1200
    $capStart = Read-NoaDateBox $dlg $startBox 'start'
    Log ('single: typed start ' + $FromDigits + ' into box id=' + $capStart.Id + ' - that box now holds ''' + $capStart.Digits + '''')
    $adv = Read-NoaFocusedDigits $dlg
    $endBox = [IntPtr]::Zero
    if($adv.IsEdit -and $adv.Handle -ne $startBox){
      $endBox = $adv.Handle
      Log ('single: caret auto-advanced to box id=' + $adv.Id + ' (it holds ''' + $adv.Digits + ''' - that is NOT the start date)')
    } else {
      Send '{TAB}' 700
      $adv2 = Read-NoaFocusedDigits $dlg
      if($adv2.IsEdit -and $adv2.Handle -ne $startBox){
        $endBox = $adv2.Handle
        Log ('single: no auto-advance - TAB reached box id=' + $adv2.Id)
      } else {
        Log ('single: no second date box was reached by the caret (class ' + $adv2.Class + ') - the role gate decides')
      }
    }
    Send $ToDigits 1200
    if($endBox -eq [IntPtr]::Zero){ $endBox = Get-NoaOtherDateBox $dlg $startBox }
    $rolePair = Capture-NoaDatePair $dlg $startBox $endBox $capStart.Digits
    if(-not (Assert-NoaDateRoles $rolePair $FromDigits $ToDigits 'W257')){
      Save-Diag 'single_date_roles'
      Close-Banner; Send-ExportLog; exit 41
    }
    if($rolePair.Start.Length -eq 12){ $observed = @($rolePair.Start) }
    else { foreach($x in @($rolePair.Start, $rolePair.End)){ if($x){ $observed += $x } } }
    Log ("single: dates typed " + $FromDigits + $ToDigits + " - role reads [" + ($observed -join '|') + "]")
  }
  Mark-Self
  Start-Sleep -Milliseconds 500
  # v56 (#909, owner-approved 29/11/2026): the date range is verified by the SHARED core gate. It reads
  # every date field of the dialog with WM_GETTEXT and requires the real pair - one field holding the
  # whole 12 digits, or two fields holding exactly {from,to}. Empty, half-read or a different range
  # stops the run here: no Show is sent, nothing is exported, exit 41 as before, and the log carries
  # the full field inventory so the failure explains itself.
  if($Report -ne 'MilkMarketing'){
    $dateOk = Assert-NoaDateRange $dlg $FromDigits $ToDigits 'W257' -Observed $observed
    if($ProbeDates){
      Log ('single: PROBE MODE - date gate result = ' + $dateOk + ' - stopping BEFORE Show, nothing is exported')
      Save-Diag 'single_date_probe'
      Close-Banner; Send-ExportLog
      if($dateOk){ exit 0 } else { exit 41 }
    }
    if(-not $dateOk){
      Save-Diag 'single_date_readback'
      Close-Banner; Send-ExportLog; exit 41
    }
  }
  Set-Step 6 ((& $H @(0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 55
  Mark-Self
  # Owner 23/11/2026: type 12 digits (ddmmyy start + ddmmyy end), then TAB and ENTER.
  Mark-Self
  if($Report -eq 'MilkMarketing'){
    Send '{TAB}' 800
    Send '{TAB}' 800
    Send '{ENTER}' 1500
    Log 'single: W270 TAB, TAB, ENTER to open the report (owner 23/11/2026)'
  } else {
    Send '{TAB}' 900
    Send '{ENTER}' 1200
    Log 'single: TAB + ENTER sent to show the report (owner recipe 23/11/2026)'
  }
  Mark-Self
  Wait-Smart 8
  # v55 (#908, owner-approved 29/11/2026): before anything is exported, the window on screen must be
  # the report that was asked for, and its grid must really hold the keyboard focus.
  # Title: the proven Test-TitleClose matcher used by the event path, against the report name.
  # Grid : the core's Assert-NoaGridFocus (waits for pbdw, then Focus-NoaGrid verifies GetGUIThreadInfo).
  if($Report -ne 'MilkMarketing'){
    $wantTitle = $singleName
    $repWin = [IntPtr]::Zero; $repTitle = ''
    $seenTitles = @()
    $titleEnd = (Get-Date).AddSeconds(15)
    while($repWin -eq [IntPtr]::Zero -and (Get-Date) -lt $titleEnd){
      $seenTitles = @()
      foreach($hwR in @([SG]::All($main,'FNWND3',150,80))){
        # the title decides, not the handle: if NOA reuses the list window for the report,
        # skipping that handle would reject a correct report.
        $tt = [SG]::Text($hwR)
        $seenTitles += $tt
        if(Test-TitleClose $tt $wantTitle){ $repWin = $hwR; $repTitle = $tt; break }
      }
      if($repWin -eq [IntPtr]::Zero){ Wait-Smart 1 }
    }
    if($repWin -eq [IntPtr]::Zero){
      Log ("single: windows on screen were: " + (($seenTitles | Where-Object { $_ }) -join ' | '))
      Log ("single: expected report window '" + $wantTitle + "' is not on screen - refusing Ctrl+E (exit 44)")
      Save-Diag 'single_wrong_report'
      Close-Banner; Send-ExportLog; exit 44
    }
    Log ("single: report title gate passed - '" + $repTitle + "'")
    if(-not (Assert-NoaGridFocus $p 15)){
      Log 'single: report grid focus not confirmed - refusing Ctrl+E (exit 43)'
      Save-Diag 'single_no_grid_focus'
      Close-Banner; Send-ExportLog; exit 43
    }
    $script:SingleGridGate = $true
  }
}
}
else {
# HerdData (HD-v3). The herd-data report IS NOA's base screen, and the measured 22/11 failure was exporting from a
# screen that was not it: no grid, Ctrl+E did nothing, "exported Excel did not open" (exit 2). The screen is
# therefore identified BEFORE the refresh, and a screen that is not the bare herd report stops the run with no key.
Set-Step 3 ((& $H @(0x05DE,0x05E8,0x05E2,0x05DF,0x0020,0x05D3,0x05D5,0x05D7))) 40
Check-Human
$herdTitle = & $H @(0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8)
$herdInner = Count-NoaInner $p
$herdTops = @(Get-NoaTopWindows $p)
if($herdInner -ne 0 -or $herdTops.Count -ne 0){
  Log ('HerdData GATE: NOA is not on its bare base screen (inner=' + $herdInner + ' dialogs=' + $herdTops.Count + ') - no Ctrl+R, no export (exit 45)')
  Show-NoaScreenInventory $p 'herd'
  Save-Diag 'herd_screen_busy'
  Close-Banner; exit 45
}
if(-not (Test-NoaScreenTitle $p $herdTitle)){
  Log ('HerdData GATE: the report title "' + $herdTitle + '" is not on screen - no Ctrl+R, no export (exit 45)')
  Show-NoaScreenInventory $p 'herd'
  Save-Diag 'herd_title_missing'
  Close-Banner; exit 45
}
$herdGrids = @(Get-NoaGrids (Get-NoaMainHandle $p))
if($herdGrids.Count -lt 1){
  Log ('HerdData GATE: the verified screen shows no report grid (' + $herdGrids.Count + ') - no Ctrl+R, no export (exit 45)')
  Save-Diag 'herd_no_grid'
  Close-Banner; exit 45
}
Log ('HerdData GATE: screen verified - "' + $herdTitle + '" | grids=' + $herdGrids.Count + ' | inner=0 dialogs=0')
$script:SingleGridGate = $true
[void][W]::SetForegroundWindow((Get-NoaMainHandle $p))
Start-Sleep -Milliseconds 400
Mark-Self
Ctrl-Phys-Key 0x52          # Ctrl + physical R through the CORE (it declares the chord as robot input)
Mark-Self
Start-Sleep -Milliseconds 300
Mark-Self
Log "HerdData: Ctrl+R sent as a physical key through the core (VK 0x52) - waiting 5s for the refresh"
Set-Step 5 ((& $H @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05DE,0x05D9,0x05DC,0x05D5,0x05D9,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 38
Mark-Self
Wait-Smart 5
Mark-Self
}

# Excel opens each NOA export as a NEW PROCESS. Detect it by PID, then attach to that process's window.
Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text; using System.Collections.Generic;
public class XL {
 [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h,int id,byte[] riid,[MarshalAs(UnmanagedType.IUnknown)] out object o);
 public delegate bool EnumProc(IntPtr h,IntPtr l);
 [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p,EnumProc cb,IntPtr l);
 [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h,StringBuilder s,int n);
 public static IntPtr FindExcel7(IntPtr main){ IntPtr r=IntPtr.Zero;
   EnumChildWindows(main,(h,l)=>{ var sb=new StringBuilder(64); GetClassName(h,sb,64); if(sb.ToString()=="EXCEL7"){r=h;return false;} return true;},IntPtr.Zero); return r; } }
"@
function Get-XlAppByPid($procId){
  $pr=Get-Process -Id $procId -ErrorAction SilentlyContinue
  if(-not $pr -or $pr.MainWindowHandle -eq 0){ return $null }
  $c=[XL]::FindExcel7($pr.MainWindowHandle); if($c -eq [IntPtr]::Zero){ return $null }
  $o=$null; $guid=[Guid]'{00020400-0000-0000-C000-000000000046}'
  if([XL]::AccessibleObjectFromWindow($c,-16,$guid.ToByteArray(),[ref]$o) -ge 0 -and $o){ try { return $o.Application } catch { return $null } }
  return $null
}

# HD-v3: an isolated run closes nothing that existed before it. Any Excel at this point is the owner's or a
# previous run's, so the run stops instead of killing or closing it (the v23 cleanup used Stop-Process).
if(@(Get-Process EXCEL -ErrorAction SilentlyContinue).Count -gt 0){
  Log 'ERROR: an Excel session is already open - this staged run closes nothing (exit 14)'
  Save-Diag 'excel_present'
  Close-Banner
  exit 14
}
$wbsBefore = @()
$pidsBefore = @()
Log ("EXCEL processes before export: " + $pidsBefore.Count + " | workbooks kept: " + $wbsBefore.Count)
Set-Step 6 ((& $H @(0x05D9,0x05D5,0x05E6,0x05D0,0x0020,0x05DC,0x05D0,0x05E7,0x05E1,0x05DC))) 160
# v19.9: focus can be stolen silently during the 60s fill wait (not monitored there) - re-check + strong restore now,
# then send the export menu sequence with retry: if focus leaves mid-menu, ESC closes any half-open NOA menu, re-focus, restart the sequence.
Check-Focus
# 23/11/2026: the export keys produced no workbook while the on-screen list looked full, so the state
# that decides this case is not 'is the list empty' but 'who owns the foreground when the keys are sent'.
$fgH=[W]::GetForegroundWindow(); [uint32]$fgPid=0
try { [void][W]::GetWindowThreadProcessId($fgH,[ref]$fgPid) } catch { $fgPid=0 }
$fgPr=Get-Process -Id $fgPid -ErrorAction SilentlyContinue
Log ("export: foreground pid=" + $fgPid + " name=" + $(if($fgPr){$fgPr.ProcessName}else{'?'}) + " title='" + $(if($fgPr){$fgPr.MainWindowTitle}else{''}) + "' noaFocus=" + (Test-NoaFocus))
if($SettleSeconds -gt 0){
  Log ("export: settle wait " + $SettleSeconds + "s before the export keys (A/B test)")
  Set-Step 6 ((& $H @(0x05D9,0x05D5,0x05E6,0x05D0,0x0020,0x05DC,0x05D0,0x05E7,0x05E1,0x05DC))) 60
  $settleEnd=(Get-Date).AddSeconds($SettleSeconds)
  while((Get-Date) -lt $settleEnd){ Start-Sleep -Milliseconds 500; Mark-Self }
  Check-Focus
  $fgH=[W]::GetForegroundWindow(); [uint32]$fgPid=0
  try { [void][W]::GetWindowThreadProcessId($fgH,[ref]$fgPid) } catch { $fgPid=0 }
  $fgPr=Get-Process -Id $fgPid -ErrorAction SilentlyContinue
  Log ("export: after settle foreground pid=" + $fgPid + " name=" + $(if($fgPr){$fgPr.ProcessName}else{'?'}) + " noaFocus=" + (Test-NoaFocus))
}
$expOk = $false
# v22 (owner 15/11/2026): try Ctrl+E first - a single chord instead of Alt,,. The dialog is then
# confirmed with '' exactly as before. If no new Excel appears the proven menu path below still runs.
# v55 (#908): for the single-report path the grid focus is verified AGAIN immediately before the
# chord - the long fill/settle wait in between can lose it. Ctrl+E is read by the grid, so sending it
# to the frame would silently export nothing.
if($script:SingleGridGate){
  if(-not (Assert-NoaGridFocus $p 5)){
    Log 'export: report grid focus not confirmed immediately before Ctrl+E - exit 43'
    Save-Diag 'export_no_grid_focus'
    Close-Banner; Send-ExportLog; exit 43
  }
  Log 'export: report grid focus confirmed immediately before Ctrl+E'
}
$pidsPre = @(Get-Process EXCEL -ErrorAction SilentlyContinue | % Id)
# v43 (24/11/2026): Ctrl+E goes through the core's Ctrl-Phys-Key, which declares the chord as the
# robot's own input first. The raw keybd_event calls let the keyboard hook stop the run with vk=0x45.
Ctrl-Phys-Key 0x45
Mark-Self
# HD-v3: exactly ONE export attempt. There is no Alt menu fallback and no retry: when the export selector cannot
# be verified as the exact visible foreground NOA dialog, no key is sent at all and the run stops at exit 14.
Log "export: Ctrl+E sent - waiting 4s for the export selector"
Wait-Smart 4
$selector = [NOACore]::GetForegroundWindow()
if(-not (Test-NoaExportCancelWindow $selector $p -RequireForeground)){
  Log 'ERROR: the export selector was not verified as the exact visible foreground NOA dialog - no confirm key, no retry (exit 14)'
  Show-NoaScreenInventory $p 'export'
  Save-Diag 'export_selector_unverified'
  Close-Banner; exit 14
}
Log ('export: selector verified hwnd=' + $selector + ' cls=FNWNS3 title="' + (Get-NoaTitle $selector) + '"')
# the core's Send re-verifies the same dialog immediately before the key and refuses (exit 13) otherwise
Send ([string][char]0x05D0) 500 $selector $p
Wait-Smart 5
$xl=$null; $app=$null; $shared=$false
$hov = & $H @(0x05D7,0x05D5,0x05D1,0x05E8,0x05EA)
# v18: unified detection for up to 150s - cold Excel/busy shared instance can take well over 60s to show the
# workbook (night runs 19-20/10 failed twice at ~45s and succeeded on the 3rd warm attempt)
$detEnd = (Get-Date).AddSeconds(150)
while((Get-Date) -lt $detEnd -and -not $xl){
  $new=@(Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $pidsBefore -notcontains $_.Id })
  foreach($pr in $new){
    $a=Get-XlAppByPid $pr.Id
    if($a -and $a.Workbooks.Count -ge 1){ $app=$a; $xl=$a.Workbooks.Item(1); Log "new EXCEL pid=$($pr.Id) title='$($pr.MainWindowTitle)'"; break }
  }
  if(-not $xl){
    foreach($pr in @(Get-Process EXCEL -ErrorAction SilentlyContinue)){
      $a=Get-XlAppByPid $pr.Id
      if(-not $a){ continue }
      foreach($wb in @($a.Workbooks)){
        if($wb.Name -like ($hov + '*') -and -not $wb.ReadOnly -and -not ($wbsBefore -contains $wb.Name)){
          $app=$a; $xl=$wb; $shared=$true
          Log "fallback: fresh workbook in existing EXCEL pid=$($pr.Id)"
          break
        }
      }
      if($xl){ break }
    }
  }
  if(-not $xl){ Wait-Smart 3 }
}
if(-not $xl){ Log ("EXCEL processes now: " + ((Get-Process EXCEL -ErrorAction SilentlyContinue | % { "$($_.Id):'$($_.MainWindowTitle)'" }) -join ' | ')) }
if(-not $xl -and @('VetVisits','MilkReviews') -contains $Report){
  # an empty planned-visits / milk-reviews list produces no workbook - a normal result, not a failure
  Log ("$Report : no Excel workbook appeared after the export keys - this does NOT prove the list is empty; 
the grid content was not read. soft OK, exit 0")
  Send '{ESC}' 400
  Close-NoaWindows $p | Out-Null
  Close-Banner; Send-ExportLog; exit 0
}
if(-not $xl){ Log "ERROR: exported Excel did not open"; Close-Banner; exit 2 }
$rows = $xl.Worksheets.Item(1).UsedRange.Rows.Count
Log "Excel opened: $($xl.Name) sheets=$($xl.Worksheets.Count) rows=$rows"
$minRows = if($Report -eq 'HerdData'){ 100 } elseif($Report -eq 'AllEvents'){ 2 } elseif($Report -eq 'ExportOnly'){
  # the report is already open on screen: skip navigation and go straight to the one export routine
  Set-Step 4 ((& $H @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D4))) 60
  Log 'ExportOnly: the report is already displayed - running the standard export stage'
}
elseif($Report -eq 'ReportsList' -or $Report -eq 'MilkDaily'){ 50 } elseif($Report -eq 'MilkMarketing'){ 5 } else { 1 }
if($xl.Worksheets.Count -gt 3 -or $rows -lt $minRows){ Log "ERROR: wrong workbook ($Report expected >= $minRows rows, got $rows), not saving"; Close-Banner; exit 4 }

# ---- HD-v3: the workbook must BE the herd report before a single byte is written ------------------------
# Verified against three genuine exports (04/11 35,317 B 230 rows; 12/11 35,273 B 229 rows; 19/10 34,888 B
# 228 rows): one sheet, A1 = the report title + DD/MM/YYYY, row 3 = these 22 headers, data from row 4.
$herdHeaders = @(
  (& $H @(0x0023)),
  (& $H @(0x05DE,0x05E1,0x05E4,0x05E8,0x0020,0x05E7,0x05D1,0x05D5,0x05E6,0x05D4)),
  (& $H @(0x05D6,0x05D9,0x05D4,0x05D5,0x05D9,0x0020,0x05D1,0x05DF,0x002D,0x05D1,0x05E7,0x05E8)),
  (& $H @(0x05DE,0x05DE,0x05E9,0x05DC,0x05EA,0x05D9)),
  (& $H @(0x05DE,0x05D9,0x05DF)),
  (& $H @(0x05EA,0x05D7,0x05DC,0x05D5,0x05D1,0x05D4)),
  (& $H @(0x05E9,0x05DD,0x0020,0x05E7,0x05D1,0x05D5,0x05E6,0x05D4)),
  (& $H @(0x05DE,0x05E1,0x05E4,0x05E8,0x0020,0x05EA,0x05D2)),
  (& $H @(0x05D9,0x05DE,0x05D9,0x0020,0x05D7,0x05DC,0x05D9,0x05D1,0x05D4)),
  (& $H @(0x05D4,0x05E4,0x05E1,0x05E7,0x05EA,0x0020,0x05D4,0x05D6,0x05E8,0x05E2,0x05D4)),
  (& $H @(0x05DE,0x05E1,0x05D5,0x05DE,0x05E0,0x05EA,0x0020,0x05DC,0x05D9,0x05E6,0x05D9,0x05D0,0x05D4)),
  (& $H @(0x05DE,0x05E1,0x0020,0x05D4,0x05D6,0x05E8,0x0020,0x05D0,0x05D7,0x05E8,0x05D5,0x05E0,0x05D4)),
  (& $H @(0x05D9,0x05DE,0x05D9,0x05DD,0x0020,0x05DE,0x05D4,0x05D6,0x05E8,0x05E2,0x05D4)),
  (& $H @(0x05D9,0x05DE,0x05D9,0x05DD,0x0020,0x05D1,0x05D4,0x05E8,0x05D9,0x05D5,0x05DF)),
  (& $H @(0x05D9,0x05DE,0x05D9,0x05DD,0x0020,0x05DE,0x05D3,0x05E8,0x05D9,0x05E9,0x05D4)),
  (& $H @(0x05E8,0x05EA,0x0022,0x05E1,0x0020,0x05D0,0x05D7,0x05E8,0x05D5,0x05DF)),
  (& $H @(0x05DE,0x05DE,0x05D5,0x05E6,0x05E2,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05D9,0x05D5,0x05DE,0x05D9)),
  (& $H @(0x05D7,0x05DC,0x05D1,0x0020,0x05D9,0x05D5,0x05DE,0x05D9,0x0020,0x05D0,0x05D7,0x05E8,0x05D5,0x05DF)),
  (& $H @(0x05D7,0x05DE,0x0022,0x05DE,0x0020,0x05E9,0x05D1,0x05D5,0x05E2,0x05D9)),
  (& $H @(0x05D7,0x05DE,0x0022,0x05DE,0x0020,0x05DE,0x05D5,0x05D0,0x05E8,0x05DA)),
  (& $H @(0x05D2,0x05D9,0x05DC,0x0020,0x05D1,0x05D7,0x05D5,0x05D3,0x05E9)),
  (& $H @(0x05DE,0x05D7,0x05DC,0x05D5,0x05EA,0x0020,0x05DE,0x05D3,0x05D1,0x05E7,0x05D5,0x05EA))
)
$sheet1 = $xl.Worksheets.Item(1)
$a1 = (([string]$sheet1.Range('A1').Text) -replace '\s+',' ').Trim()
$gotHeaders = @()
for($hc = 1; $hc -le 22; $hc++){
  $gotHeaders += ((([string]$sheet1.Cells.Item(3,$hc).Text) -replace '\s+',' ').Trim())
}
$wantHeaders = @($herdHeaders | ForEach-Object { (($_ -replace '\s+',' ').Trim()) })
$hdrOk = (($gotHeaders -join '|') -ceq ($wantHeaders -join '|'))
$dateOk = ($a1.Contains($herdTitle) -and $a1.Contains((Get-Date).ToString('dd/MM/yyyy')))
if(-not $hdrOk -or -not $dateOk){
  Log ('ERROR: the workbook is not the HerdData report - A1="' + $a1 + '" headerMatch=' + $hdrOk + ' - nothing is saved (exit 48)')
  Log ('workbook row 3: ' + ($gotHeaders -join ' | '))
  Save-Diag 'wrong_workbook'
  try { $xl.Close($false) } catch {}
  try { $app.Quit() } catch {}
  Close-Banner; exit 48
}
Log ('workbook verified: A1="' + $a1 + '" | 22/22 headers match | rows=' + $rows + ' sheets=' + $xl.Worksheets.Count)

Mark-Self
Set-Step 7 ((& $H @(0x05E9,0x05D5,0x05DE,0x05E8,0x0020,0x05E7,0x05D5,0x05D1,0x05E5))) 5
# HD-v3: no production folder, no default and no fallback - the validated isolated folder from the command line.
$outDir = $IsolatedOutDir
$kol=([char[]](0x05DB,0x05DC) -join ''); $ev=([char[]](0x05D4,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD) -join ''); $ad=([char[]](0x05E2,0x05D3) -join '')
# 23/11/2026: historical backfill passes -FromDigits/-ToDigits; the file name must carry that range,
# otherwise every quarter overwrites the same daily file and the data looks unchanged.
$nameFrom = if($FromDigits -match '^\d{6}$'){ '20' + $FromDigits.Substring(4,2) + $FromDigits.Substring(2,2) + $FromDigits.Substring(0,2) } else { (Get-Date).AddDays(-30).ToString('yyyyMMdd') }
$nameTo = if($ToDigits -match '^\d{6}$'){ '20' + $ToDigits.Substring(4,2) + $ToDigits.Substring(2,2) + $ToDigits.Substring(0,2) } else { (Get-Date).ToString('yyyyMMdd') }
if($Report -eq 'HerdData'){
  # "<show data and treatment of cattle> YYYYMMDD.xlsx"  (herd_sync.py reads names starting with this prefix)
  $hd = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8) -join '')
  $name = "$hd $nameTo.xlsx"
} elseif($Report -eq 'AllEvents') {
  $name = "$kol $ev $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'DiagTreat') {
  $abch = & $H @(0x05D0,0x05D1,0x05D7,0x05E0,0x05D5,0x05EA,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x05D9,0x05DD)
  $name = "$abch $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'Exits') {
  $yetz = & $H @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D5,0x05EA)
  $name = "$yetz $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'Insem') {
  $hz = & $H @(0x05D4,0x05D6,0x05E8,0x05E2,0x05D5,0x05EA)
  $name = "$hz $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'Calvings') {
  $mlt = & $H @(0x05D4,0x05DE,0x05DC,0x05D8,0x05D5,0x05EA)
  $name = "$mlt $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'Abortions') {
  $apl = & $H @(0x05D4,0x05E4,0x05DC,0x05D5,0x05EA)
  $name = "$apl $nameFrom $ad $nameTo.xlsx"
} elseif($Report -eq 'VetVisitDetail') {
  # '  DDMMYYYY' - the auto-import detector matches this name and the guard reads the date
  $vr = & $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x0020,0x05E8,0x05D5,0x05E4,0x05D0)
  $d = if([string]$VisitDate -match '^\d{8}$'){ $VisitDate } else { (Get-Date).ToString('ddMMyyyy') }
  $name = "$vr $d $((Get-Date).ToString('HHmm')).xlsx"
} elseif($Report -eq 'MilkReviews') {
  $bch = & $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D5,0x05EA,0x0020,0x05D7,0x05DC,0x05D1)
  $name = "$bch $((Get-Date).ToString('yyyyMMdd HHmm')).xlsx"
} elseif($Report -eq 'MilkReviewDetail') {
  # '  <number> DDMMYYYY HHmm' - the single review, ready for the importer
  $bch1 = & $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05EA,0x0020,0x05D7,0x05DC,0x05D1)
  $rn = if($ReviewNo -ne ''){ ($ReviewNo -replace '[^0-9]','') } else { '' }
  $name = "$bch1 $rn $((Get-Date).ToString('ddMMyyyy HHmm')).xlsx"
} elseif($Report -eq 'VetVisits') {
  # '  ' - deliberately NOT containing the string ' '
  # (checkVetVisitFile would otherwise treat it as a visit file and import a bogus visit)
  $bv = & $H @(0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D9,0x0020,0x05E8,0x05D5,0x05E4,0x05D0,0x0020,0x05DE,0x05EA,0x05D5,0x05DB,0x05E0,0x05E0,0x05D9,0x05DD)
  $name = "$bv $((Get-Date).ToString('yyyyMMdd HHmm')).xlsx"
} elseif($Report -eq 'ReportsList') {
  # '  YYYYMMDD HHmm.xlsx'
  $rl = & $H @(0x05E8,0x05E9,0x05D9,0x05DE,0x05EA,0x0020,0x05D3,0x05D5,0x05D7,0x05D5,0x05EA)
  $name = "$rl $((Get-Date).ToString('yyyyMMdd HHmm')).xlsx"
} else {
  $yvus = & $H @(0x05D9,0x05D1,0x05D5,0x05E9,0x05D9,0x05DD)
  $name = "$yvus $nameFrom $ad $nameTo.xlsx"
  # 23/11/2026: MilkDaily/MilkMarketing used to be saved under the dry-off name.
  if($Report -eq 'MilkDaily'){
    $mdy = & $H @(0x05D7,0x05DC,0x05D1,0x0020,0x05D9,0x05D5,0x05DE,0x05D9,0x0020,0x05DC,0x05E4,0x05E8,0x05D4)
    $name = "$mdy $nameFrom $ad $nameTo.xlsx"
  } elseif($Report -eq 'MilkMarketing'){
    $mkt = & $H @(0x05E9,0x05D9,0x05D5,0x05D5,0x05E7,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05E8,0x05D0,0x05E9,0x05D5,0x05E0,0x05D9)
    $name = "$mkt $nameFrom $ad $nameTo.xlsx"
  }
}
# HD-v3: -New refuses an existing file (no overwrite and no " (1)" fallback name).
# 29/11/2026 (HD3 fix): Get-IsolatedPath -New THROWS on an existing or redirected leaf, so the call is
# caught here - otherwise the run died with an unhandled exception (rc 1) instead of the intended exit 49,
# and the exported workbook was left open. Nothing is saved in either branch.
try { $full = Get-IsolatedPath $outDir $name -New }
catch {
  Log ('ERROR: the isolated output path was refused (' + $_.Exception.Message + ') - nothing is saved (exit 49)')
  try { $xl.Close($false) } catch {}
  try { $app.Quit() } catch {}
  Close-Banner; exit 49
}
if(Test-Path -LiteralPath $full){
  Log ('ERROR: the target file already exists - refusing to overwrite: ' + $full + ' (exit 49)')
  try { $xl.Close($false) } catch {}
  try { $app.Quit() } catch {}
  Close-Banner; exit 49
}
$app.DisplayAlerts = $false
$xl.SaveAs($full, 51)      # 51 = xlsx
$xl.Close($false)
$app.DisplayAlerts = $true
if(-not $shared){ try { $app.Quit() } catch {} }   # v17: never close an Excel instance the owner had open
if(-not (Test-Path -LiteralPath $full)){ Log "ERROR: the file was not created after SaveAs (exit 42)"; Close-Banner; exit 42 }
$savedFile = Get-Item -LiteralPath $full
if($savedFile.Length -le 0){ Log 'ERROR: the saved file is empty (exit 42)'; Close-Banner; exit 42 }
$savedSha = (Get-FileHash -LiteralPath $savedFile.FullName -Algorithm SHA256).Hash
Log ('SAVED: ' + $savedFile.FullName + ' | ' + $savedFile.Length + ' bytes')
Log ('FILE ' + $savedFile.Name + ' | ' + $savedFile.Length + ' bytes | SHA256 ' + $savedSha)
if(@('VetVisits','VetVisitDetail','MilkReviews','MilkReviewDetail') -contains $Report){ Send '{ESC}' 300; Close-NoaWindows $p | Out-Null }   # leave NOA clean for the next stage
}
finally { Close-Banner }
Send-ExportLog   # v20.3: log tail also uploads after a SUCCESSFUL run (was abort-only)
