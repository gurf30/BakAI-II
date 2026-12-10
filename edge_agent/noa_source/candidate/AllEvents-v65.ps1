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
# v60 (02/12/2026, owner requirement "single selector opening"): the Exits row count is per-farm DATA
# in the farm's own scoped config (BakaiFarm.json -> noa.exits_down), validated against the confirmed
# farm identity and fail-closed (exit 6 no/invalid calibration, exit 8 wrong farm). The event-list
# selector is opened exactly ONCE - the ESC-and-reopen retry loop is gone. Exits is exported only when
# the report window title is exactly the wanted report name (no substring, no fuzzy match). v59 is
# deliberately NOT the base: its re-open path violates the single-opening requirement.
# v64 (02/12/2026, task export_fix_avidan_1202): report SELECTION and report-TITLE VERIFICATION only.
# (a) the window-title read is process-wide (BkDump3) instead of depending on Process.MainWindowHandle,
#     which on 155100 resolved to a NOA top-level window with no titled children and made the
#     enumeration return nothing while the report was already on screen;
# (b) the title gate POLLS 12 x 3 s before it refuses, so a report that renders after the fixed 15 s
#     wait is accepted instead of refused (exit 48) - and a report that is absent or is not the
#     requested one still stops with exit 48, before any date key or export key;
# (c) the DOWN count of every event-list report may come from the farm's own scoped config
#     (BakaiFarm.json -> noa.report_down.<Report>), validated against the confirmed identity and
#     fail-closed; a farm without the key keeps the built-in calibrated default. No other flow changed.
# v65 (09/12/2026, herd-export-parity-1209): HerdData NAVIGATION and EXACT-TITLE gate only.
# The herd branch used to assume that after closing the inner windows the herd-data screen was on
# display; on 155100 (09/12 12:46) it was not, and a 4-row workbook of another screen was produced.
# Now stage 4 locates the herd screen or posts its menu command, and NOTHING is refreshed or
# exported until a NOA window whose title is exactly the herd title is verified, its grid is
# confirmed not to be smaller than the frame's biggest grid, and the shared grid-focus gate passes.
# A workbook whose A1 is not the herd title is refused before saving. No other report flow changed.
# v63 (02/12/2026, owner-authorised historical import): MilkDaily short-report verification.
# The 50-row floor stays for ReportsList/MilkMarketing. A MilkDaily export below the floor is no
# longer rejected on the count alone: the workbook must prove it is the requested report over the
# requested range (header signature, every date inside [from,to], a milk value per data row, and
# the series reaching the end of the window). Nothing else in the robot changed.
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
  [switch]$ProbeDates            # #909 diagnostic: dump the W257 dialog fields and stop BEFORE Show.
                                 # Read-only: nothing is shown, nothing is exported. Off by default.
)

# --- Bakai farm identity guard (added 17/11/2026, owner rule): a robot NEVER drives NOA on the wrong farm.
#     The queue already refuses foreign jobs; this is the local check that the machine is the farm asked for.
$__bakaiGuardCandidates = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1')
if($env:OneDrive){ $__bakaiGuardCandidates += (Join-Path (Join-Path $env:OneDrive 'AIShare\AutoCopy') 'Bakai_FarmGuard.ps1') }
if($env:USERPROFILE){ $__bakaiGuardCandidates += (Join-Path $env:USERPROFILE 'OneDrive\AIShare\AutoCopy\Bakai_FarmGuard.ps1') }
if($PSScriptRoot){ $__bakaiGuardCandidates += (Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1') }
$__bakaiGuardPath = $__bakaiGuardCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if(-not $__bakaiGuardPath){
  Write-Host 'BAKAI FARM GUARD: Bakai_FarmGuard.ps1 not found - refusing to touch NOA. exit 8' -ForegroundColor Red
  exit 8
}
. $__bakaiGuardPath
$script:BakaiIdentity = Assert-BakaiFarm -Quiet   # v60: the confirmed identity is kept for the scoped-calibration gate

Add-Type -AssemblyName System.Windows.Forms
. 'C:\AIShare\AutoCopy\NOA_RobotCore.ps1'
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

$SCRIPT_VERSION = "v65"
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

$SCRIPT_DATE = "2026-12-09"
$logFile = "C:\AIShare\NOAShare\noa_export_robot.log"
function Log($m){ "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m" | Add-Content $logFile -Encoding UTF8; Write-Host $m }
Log "=== NOA_Export $SCRIPT_VERSION ($SCRIPT_DATE) report=$Report started ==="

# ---------- v19: DOWN presses from TOP of event-lists selector (after UP x15 clamp). -1 = not calibrated yet ----------
$ReportDown = @{ 'AllEvents'=0; 'DiagTreat'=1; 'Insem'=6; 'Calvings'=7; 'Abortions'=8; 'DryOff'=13; 'Exits'=14 }
# v19.6 FINAL CALIBRATION (25/10/2026 20:40, from owner's full dropdown screenshot, cross-checked with probe_altdown OCR):
# 0=all events, 1=diagnoses and treatments, 2=parentage testing, 3=udder health, 4=weanings, 5=requirements, 6=inseminations, 7=calvings,
# 8=abortions, 9=insemination stop, 10=calves, 11=vaccinations, 12=non-medical treatments, 13=DryOffs, 14=Exits, 15=entries,
# 16=measurements, 17=group transition, 18=body condition, 19=identity change. Selection: 25x UP (clamp at item 0) then N x DOWN.
$ProbeFlag = 'C:\AIShare\NOAShare\_robot_test\listprobe_done.txt'
$MilkMarker = 'C:\AIShare\NOAShare\_robot_test\milkreview_list.sha'   # v21.0: sha256 of the last exported review list
$MilkListPrefix = ([char[]](0x05D1,0x05D9,0x05E7,0x05D5,0x05E8,0x05D5,0x05EA) -join '') + [char]0x0020 + ([char[]](0x05D7,0x05DC,0x05D1) -join '')  # ' '

# ---------- v19: Daily = orchestrator (child runs, one report at a time) ----------
# 24/11/2026 (owner 23:41): a single-report mode must carry its own report name. When the filter
# was typed empty the robot clicked row 1 of the FULL reports list and opened a different report.
$script:ReportNameMap = @{
  'MilkDaily'     = 'חלב יומי לפרה'   # W257 - proven 22/11/2026: the list name starts at the second word
  'MilkMarketing' = 'שיווק חלב ראשוני'   # W270 - name from the exported reports list (22/11/2026)
}

if($Report -eq 'Daily'){
  $seq = @('AllEvents','HerdData')
  foreach($r in @('DiagTreat','Insem','Calvings','Abortions','Exits','DryOff')){ if($ReportDown[$r] -ge 0){ $seq += $r } }
  $seq += 'MilkReviews'   # v21.0: milk-review list every run (cheap) - feeds the new-review detector below
  $seq += 'VetVisits'   # v20.8: planned doctor-visits list runs at the end of every events export
  if(-not (Test-Path -LiteralPath $ProbeFlag)){ $seq = @('ListProbe') + $seq }
  $fail = @()
  foreach($r in $seq){
    Log "DAILY: starting child report $r"
    try {
      $p = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"' + $PSCommandPath + '"'),'-Report',$r) -PassThru -WindowStyle Hidden
      [void][W]::AllowSetForegroundWindow($p.Id)   # v19.8: hidden children can be denied SetForegroundWindow -> child aborted with exit 9; parent (foreground) grants the right
      $p.WaitForExit()
      Log "DAILY: child $r exit code = $($p.ExitCode)"
      if($p.ExitCode -ne 0){ $fail += $r }
    } catch { Log "DAILY: child $r failed to start: $($_.Exception.Message)"; $fail += $r }
  }
  # v21.0: new-review detector - the review list changes only when NOA received another milk review.
  # Compare the sha256 of the fresh list with the stored marker; on change, fetch the newest review detail.
  if($fail -notcontains 'MilkReviews'){
    $lst = Get-ChildItem -Path 'C:\AIShare\NOAShare' -Filter ($MilkListPrefix + '*') -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if($lst){
      $sha = (Get-FileHash -LiteralPath $lst.FullName -Algorithm SHA256).Hash
      $prev = if(Test-Path -LiteralPath $MilkMarker){ (Get-Content -LiteralPath $MilkMarker -ErrorAction SilentlyContinue | Select-Object -First 1) } else { '' }
      if($sha -ne $prev){
        Log "DAILY: review list changed (sha $sha vs marker '$prev') - fetching the newest review detail"
        try {
          $pm = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"' + $PSCommandPath + '"'),'-Report','MilkReviewDetail') -PassThru -WindowStyle Hidden
          [void][W]::AllowSetForegroundWindow($pm.Id)
          $pm.WaitForExit()
          Log "DAILY: child MilkReviewDetail exit code = $($pm.ExitCode)"
          if($pm.ExitCode -eq 0){ New-Item -ItemType Directory -Force (Split-Path $MilkMarker) | Out-Null; Set-Content -LiteralPath $MilkMarker -Value $sha -Encoding ASCII }
          else { $fail += 'MilkReviewDetail' }
        } catch { Log "DAILY: MilkReviewDetail failed to start: $($_.Exception.Message)"; $fail += 'MilkReviewDetail' }
      } else { Log "DAILY: review list unchanged (sha $sha) - no review fetch needed" }
    } else { Log "DAILY: no exported review list found - skipping the new-review detector" }
  }
  if($fail.Count -gt 0){ Log "DAILY: FAILED reports: $($fail -join ',')"; exit 5 }
  Log "DAILY: all reports done OK"
  exit 0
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
    $dir = "C:\AIShare\NOAShare\_robot_test"; New-Item -ItemType Directory -Force $dir | Out-Null
    # v19.4: capture the FULL virtual screen (both monitors) - NOA runs on the 2nd monitor
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size)
    $f = Join-Path $dir ("diag_" + (Get-Date).ToString('HHmmss') + "_" + $tag + ".png")
    $bmp.Save($f,[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    Log "DIAG screenshot: $f"
  } catch { Log "DIAG screenshot failed: $($_.Exception.Message)" }
}

# ---------- human-input guard ----------
$MOUSE_THRESHOLD_PX = 250   # v54 (27/11/2026): aligned with the core __bk_MouseLimitPx=250 - a robot must never declare a lower guard limit than the shared core
$script:lastMouse = [System.Windows.Forms.Cursor]::Position
function Abort-Run($reason){
  Log "ABORTED: $reason - at step $($script:stepNo) ($($script:stepName))"
  $lbl1.Text=$tAbort; $lbl1.BackColor='Black'; $form.BackColor='Black'; [System.Windows.Forms.Application]::DoEvents()
  Start-Sleep 4; Close-Banner; Send-ExportLog; exit 9
}
# ---------- v19.8: upload log tail to the server for remote diagnosis (like the insem robot) ----------
$UploadEndpoint = 'https://superagent-10cb99b8.base44.app/functions/uploadFarmFile'
$script:FarmKey = ''
foreach($ak in @("$env:OneDrive\AIShare\AutoCopy",(Split-Path -Parent $PSCommandPath))){
  if(-not $script:FarmKey){
    foreach($f in @(Get-ChildItem $ak -Filter 'AutoCopy_AIShare*.ps1' -ErrorAction SilentlyContinue)){
      $m = Select-String -LiteralPath $f.FullName -Pattern '\$FarmKey\s*=\s*''([^'']+)'
      if($m){ $script:FarmKey = $m.Matches[0].Groups[1].Value; break }
    }
  }
}
function Send-ExportLog(){
  try {
    if(-not (Test-Path -LiteralPath $logFile)){ return }
    $tail = @(Get-Content -LiteralPath $logFile -Tail 300 -Encoding UTF8)
    $tmp = Join-Path $env:TEMP 'noa_export_robot_last.txt'
    Set-Content -LiteralPath $tmp -Value ($tail -join "`r`n") -Encoding UTF8
    if($script:FarmKey){
      $raw = [IO.File]::ReadAllBytes($tmp)
      $body = [ordered]@{ folder='NOAShare'; name='noa_export_robot_last.txt'; modified=(Get-Item -LiteralPath $tmp).LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ'); size=$raw.Length; content_base64=[Convert]::ToBase64String($raw); sha256=([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($raw)) -replace '-','').ToLower() }
      $json = $body | ConvertTo-Json -Depth 3
      $bytes = [Text.Encoding]::UTF8.GetBytes($json)
      Invoke-RestMethod -Uri $UploadEndpoint -Method Post -ContentType 'application/json; charset=utf-8' -Headers @{ 'x-farm-key' = $script:FarmKey } -Body $bytes -TimeoutSec 120 | Out-Null
      Log "UPLOAD: noa_export_robot_last.txt"
    } else { Log "WARN: farm key not found - log not uploaded" }
    Remove-Item $tmp -ErrorAction SilentlyContinue
  } catch { Log "WARN: log upload failed: $($_.Exception.Message)" }
}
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

# ---------- 5-second warning before any keystroke ----------
$tSoon = ([char[]](0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05D1,0x05E2,0x05D5,0x05D3) -join '')                       # robot starts in
$tStopWork = ([char[]](0x05D4,0x05E4,0x05E1,0x05D9,0x05E7,0x05D5,0x0020,0x05DC,0x05E2,0x05D1,0x05D5,0x05D3,0x0020,0x05E2,0x05DB,0x05E9,0x05D9,0x05D5) -join '')            # stop working now
$WARN_SECONDS = 5
$lbl1.Text = $tStopWork
$warnEnd = (Get-Date).AddSeconds($WARN_SECONDS)
while((Get-Date) -lt $warnEnd){
  $left = [math]::Ceiling(($warnEnd - (Get-Date)).TotalSeconds)
  $lbl2.Text = "$tSoon $left $tSec"
  [System.Windows.Forms.Application]::DoEvents()
  Start-Sleep -Milliseconds 200
}
$lbl1.Text = "$tTitle - $tWarn"
Log "pre-start warning of $WARN_SECONDS seconds done"
$script:lastMouse = [System.Windows.Forms.Cursor]::Position

try {
Set-Step 1 ((& $H @(0x05DE,0x05E2,0x05DC,0x05D4,0x0020,0x05D0,0x05EA,0x0020,0x004E,0x004F,0x0041))) 85
$NOA_EXE = "C:\Program Files\NOA\hlv\application\noa.exe"
# ---- stages 1-4: one shared procedure in the core (rule 7, owner 24/11/2026) ----
$__stages = @('זהות','באנר','אתחול נועה','ניקוי חלונות','ניווט','בחירת דוח','פרמטרים')
$rangeText = ($Report + '  ' + $FromDigits + '-' + $ToDigits)
$p = Start-NoaExport $tTitle $rangeText $__stages
$script:FocusHwnd = (Get-NoaMainHandle $p)
$script:NOAPID = [uint32]$p.Id
# v20.5: explicit lock-screen detection - a locked workstation blocks all focus/keys; report it clearly, not as a focus failure
$dt = [W]::OpenInputDesktop(0, $false, 0)
if($dt -eq [IntPtr]::Zero){ Log "ABORTED: workstation is LOCKED - unlock the PC (display can stay off); NOA export needs an interactive desktop"
  Set-Content -Path "C:\AIShare\NOAShare\_locked_flag.txt" -Value (Get-Date -Format yyyy-MM-dd) -Encoding ASCII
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
if(-not ('BkDump3' -as [type])){
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class BkDump3 {
  public delegate bool EP(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EP cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EP cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out R r);
  public struct R { public int L,T,Rr,B; }
  static string Line(IntPtr h){
    var c = new StringBuilder(64); GetClassName(h, c, 64);
    var t = new StringBuilder(400); GetWindowTextW(h, t, 400);
    R r; GetClientRect(h, out r);
    var s = t.ToString().Trim();
    if(s.Length == 0){ return null; }
    return c.ToString() + "|" + (r.Rr-r.L) + "x" + (r.B-r.T) + "|" + s;
  }
  public static List<string> AllOfProcess(uint want){
    var o = new List<string>(); var seen = new HashSet<IntPtr>();
    EnumWindows(delegate(IntPtr h, IntPtr l){
      uint p; GetWindowThreadProcessId(h, out p);
      if(p != want){ return true; }
      if(IsWindowVisible(h)){ var s = Line(h); if(s != null && seen.Add(h)){ o.Add(s); } }
      EnumChildWindows(h, delegate(IntPtr ch, IntPtr l2){
        if(!IsWindowVisible(ch)){ return true; }
        var s = Line(ch); if(s != null && seen.Add(ch)){ o.Add(s); }
        return true;
      }, IntPtr.Zero);
      return true;
    }, IntPtr.Zero);
    return o;
  }
}
"@
}
# v64: one reader for every NOA window title. It does NOT depend on Process.MainWindowHandle (which
# can resolve to another NOA top-level window): the whole NOA process is enumerated, every visible
# titled window of it is listed, and the main frame's children are merged in as before.
function Get-NoaTexts([IntPtr]$main){
  $o = New-Object System.Collections.Generic.List[string]
  try { foreach($s in [BkDump3]::AllOfProcess([uint32]$script:NOAPID)){ if(-not $o.Contains([string]$s)){ $o.Add([string]$s) } } } catch { }
  try { foreach($s in [BkDump2]::All($main)){ if(-not $o.Contains([string]$s)){ $o.Add([string]$s) } } } catch { }
  return $o.ToArray()
}
function Log-Focus($tag){
  try {
    $fg = [W]::GetForegroundWindow()
    $fgpid = [uint32]0
    [void][W]::GetWindowThreadProcessId($fg, [ref]$fgpid)
    Log ("focus@ " + $tag + ": fg pid=" + $fgpid + " title='" + [BkDump2]::TitleOf($fg) + "' noaPid=" + $script:NOAPID)
  } catch { Log ("focus@ " + $tag + ": unavailable") }
}

# ============================================================================================
# v60 (02/12/2026): the Exits row count is PER-FARM DATA, not a constant in the shared robot.
# Owner requirement: one robot, the same bytes on every farm, but the number of DOWN presses that
# reaches "Exits" is measured per farm and lives in that farm's own scoped configuration
# (C:\AIShare\BakaiFarm.json - the same file Bakai_FarmGuard.ps1 already reads for the identity).
# The robot reads it, validates it against the identity the guard just confirmed, and fails closed
# when anything is missing or inconsistent. No farm id, no index and no path is hardcoded here.
# The measured counts are DATA in each farm's BakaiFarm.json, never in this file: the shared robot
# carries no farm number, no alias and no index. The measurement receipts (both farms) are in
# exits_selector_fix/v60/EVIDENCE.md section 2.
# ============================================================================================
function Get-NoaExactReportTitle([string]$Entry){
  # BkDump2 returns 'CLASS|WxH|text'; the report title is the text after the last '|'.
  $t = [string]$Entry
  if($t -like '*|*'){ $t = $t.Substring($t.LastIndexOf('|')+1) }
  $t = $t.Trim()
  # measured: a report window may carry a trailing date or date range after the name
  $t = [regex]::Replace($t, '\s*-\s*\d{1,2}/\d{1,2}/\d{4}(\s+.{1,4}\s+\d{1,2}/\d{1,2}/\d{4})?\s*$', '')
  $t = [regex]::Replace($t, '\s+', ' ').Trim()
  return $t
}
function Test-NoaExitsTitleExact([string]$Entry,[string]$WantEvent){
  # v60: the ONLY condition under which the Exits report may be exported - the report window title
  # is exactly 'report-list-of "<event>"'. No substring, no fuzzy match: a look-alike report stops
  # the run with exit 48 before any date key or export key is pressed.
  if(-not $WantEvent){ return $false }
  $want = 'רשימת ארועי "' + [string]$WantEvent + '"'
  return ((Get-NoaExactReportTitle $Entry) -eq $want)
}
function Read-NoaExitsCalibration {
  # Pure reader/validator: returns a result object. It never touches NOA, never types, never exits -
  # the caller decides. ok=$false carries the exit code the caller must use:
  #   6 = the farm's scoped config has no usable noa.exits_down
  #   8 = the config is not this machine's farm (identity not confirmed / farm_id mismatch)
  param([string]$ConfigPath,[string]$ExpectedFarm)
  $r = [pscustomobject]@{ ok=$false; down=-1; code=6; reason=''; farm_id=''; path=[string]$ConfigPath }
  if(-not $ExpectedFarm){
    $r.code = 8; $r.reason = 'no farm identity was confirmed by the guard'
    return $r
  }
  if(-not $ConfigPath -or -not (Test-Path -LiteralPath $ConfigPath)){
    $r.reason = 'the scoped farm config was not found (' + [string]$ConfigPath + ')'
    return $r
  }
  $cfg = $null
  try { $cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json }
  catch { $r.reason = 'the scoped farm config is not readable JSON (' + $_.Exception.Message + ')'; return $r }
  if($null -eq $cfg){ $r.reason = 'the scoped farm config is empty'; return $r }
  $farm = [string]$cfg.farm_id
  $r.farm_id = $farm
  if($farm -notmatch '^\d{6}$'){
    $r.code = 8; $r.reason = 'the scoped farm config carries no 6-digit farm_id (' + $farm + ')'
    return $r
  }
  if($farm -ne [string]$ExpectedFarm){
    $r.code = 8; $r.reason = 'the scoped farm config is for farm ' + $farm + ' but this machine was confirmed as farm ' + [string]$ExpectedFarm
    return $r
  }
  $node = $cfg.noa
  if($null -eq $node){ $r.reason = 'the scoped farm config has no "noa" section'; return $r }
  $raw = $node.exits_down
  if($null -eq $raw -or ([string]$raw).Trim() -eq ''){ $r.reason = 'the scoped farm config has no noa.exits_down'; return $r }
  $n = 0
  if(-not [int]::TryParse(([string]$raw).Trim(), [ref]$n)){
    $r.reason = 'noa.exits_down is not a whole number (' + [string]$raw + ')'
    return $r
  }
  if($n -lt 0 -or $n -gt 40){ $r.reason = 'noa.exits_down is outside 0..40 (' + $n + ')'; return $r }
  $r.ok = $true; $r.down = $n; $r.code = 0; $r.reason = 'calibrated'
  return $r
}

function Read-NoaReportDown {
  # v64: pure reader/validator for the per-report DOWN count. Never touches NOA, never types, never
  # exits - the caller decides. present=$false means "this farm has no override for this report" and
  # the built-in calibrated default is used unchanged. present=$true and ok=$false carries the exit
  # code the caller must use: 6 = unusable value, 8 = the config is not this machine's farm.
  param([string]$ConfigPath,[string]$ExpectedFarm,[string]$Report)
  $r = [pscustomobject]@{ present=$false; ok=$false; down=-1; code=6; reason=''; farm_id=''; path=[string]$ConfigPath }
  if(-not $ConfigPath -or -not (Test-Path -LiteralPath $ConfigPath)){ return $r }
  $cfg = $null
  try { $cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $r }
  if($null -eq $cfg -or $null -eq $cfg.noa){ return $r }
  $map = $cfg.noa.report_down
  if($null -eq $map){ return $r }
  $prop = $map.PSObject.Properties | Where-Object { $_.Name -eq $Report } | Select-Object -First 1
  if($null -eq $prop){ return $r }
  $r.present = $true
  $farm = [string]$cfg.farm_id
  $r.farm_id = $farm
  if(-not $ExpectedFarm){ $r.code = 8; $r.reason = 'no farm identity was confirmed by the guard'; return $r }
  if($farm -notmatch '^\d{6}$'){ $r.code = 8; $r.reason = 'the scoped farm config carries no 6-digit farm_id (' + $farm + ')'; return $r }
  if($farm -ne [string]$ExpectedFarm){ $r.code = 8; $r.reason = 'the scoped farm config is for farm ' + $farm + ' but this machine was confirmed as farm ' + [string]$ExpectedFarm; return $r }
  $n = 0
  if(-not [int]::TryParse(([string]$prop.Value).Trim(), [ref]$n)){
    $r.reason = 'noa.report_down.' + $Report + ' is not a whole number (' + [string]$prop.Value + ')'
    return $r
  }
  if($n -lt 0 -or $n -gt 40){ $r.reason = 'noa.report_down.' + $Report + ' is outside 0..40 (' + $n + ')'; return $r }
  $r.ok = $true; $r.down = $n; $r.code = 0; $r.reason = 'calibrated'
  return $r
}

if(@('AllEvents','DiagTreat','Exits','DryOff','Insem','Calvings','Abortions') -contains $Report){
$down = $ReportDown[$Report]
# v60: Exits is the one report whose row count differs per farm. The count is DATA in this farm's
# own scoped config; a missing/invalid count (exit 6) or a config that is not this machine's farm
# (exit 8) stops the run BEFORE the selector is opened and before any key is pressed.
if($Report -eq 'Exits'){
  $__cal = Read-NoaExitsCalibration -ConfigPath ([string]$script:BakaiFarmFile) -ExpectedFarm ([string]$script:BakaiIdentity.farm_id)
  if(-not $__cal.ok){
    Log ('GATE: Exits calibration refused - ' + $__cal.reason + ' (exit ' + [int]$__cal.code + ')')
    Close-Banner; Send-ExportLog; exit ([int]$__cal.code)
  }
  $down = [int]$__cal.down
  Log ('CALIBRATION: Exits DOWN ' + $down + ' from the scoped farm config ' + $__cal.path + ' (farm ' + $__cal.farm_id + ')')
} else {
  # v64: every other event-list report may carry its own measured row count in the same scoped
  # farm config. No key = the built-in default above (unchanged for farms that never measured it).
  $__rd = Read-NoaReportDown -ConfigPath ([string]$script:BakaiFarmFile) -ExpectedFarm ([string]$script:BakaiIdentity.farm_id) -Report $Report
  if($__rd.present){
    if(-not $__rd.ok){
      Log ('GATE: report-down calibration refused - ' + $__rd.reason + ' (exit ' + [int]$__rd.code + ')')
      Close-Banner; Send-ExportLog; exit ([int]$__rd.code)
    }
    $down = [int]$__rd.down
    Log ('CALIBRATION: ' + $Report + ' DOWN ' + $down + ' from the scoped farm config ' + $__rd.path + ' (farm ' + $__rd.farm_id + ')')
  }
}
if($down -lt 0){ Log "ERROR: report $Report has no calibrated DOWN count yet"; Close-Banner; exit 6 }
$from = if($FromDigits -match '^\d{6}$'){ $FromDigits } else { (Get-Date).AddDays(-30).ToString('ddMMyy') }   # v42 (24/11/2026): backfill passes the real range; default stays the rolling 30-day window
$to   = if($ToDigits -match '^\d{6}$'){ $ToDigits } else { (Get-Date).ToString('ddMMyy') }   # v42: end of the requested range

Set-Step 3 ((& $H @(0x05E4,0x05D5,0x05EA,0x05D7,0x0020,0x05D3,0x05D5,0x05D7,0x0020,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD))) 80
# v60 (owner requirement 02/12/2026: "single selector opening"): the event-list selector is opened
# EXACTLY ONCE per run. The v50 3-try loop pressed ESC and re-opened the menu when the window was not
# visible to the enumeration - and that enumeration is known to be unreliable (0 windows were reported
# on runs that exported correctly), so the "retry" could close a selector that was already open and
# open a second one. Now: NOA must own the focus (up to 3 tries, and no key at all is pressed while it
# does not), then ALT+pe-ayin-shin is sent once. No ESC, no re-open, no second attempt. If NOA never
# takes the foreground nothing is typed and the run exits 49; if the selector is open but invisible to
# the enumeration we log it and let the report title gate after ENTER decide - that gate is what
# authorises (or refuses) the export, never the enumeration.
# >>> EXITS-SELECTOR-OPEN
$selFound = $false
$selOpened = $false
foreach($navTry in 1..3){
  Front-Win $p.MainWindowHandle
  Start-Sleep -Milliseconds 500
  if(-not (Test-NoaFocus)){ Log ('stage3: NOA is not the foreground window (try ' + $navTry + ') - no key sent'); Start-Sleep -Milliseconds 700; continue }
  Send '%' 300; Send ([string][char]0x05E2) 300; Send ([string][char]0x05E9) 700
  $selOpened = $true
  break
}
if(-not $selOpened){ Log 'GATE: NOA never took the foreground in 3 tries - the selector was not opened and nothing was typed (exit 49)'; Save-Diag 'no_focus'; Close-Banner; Send-ExportLog; exit 49 }
1..3 | % { Send '{TAB}' 120 }
$texts = @(Get-NoaTexts $p.MainWindowHandle)
$sel = @($texts | Where-Object { $_ -like '*רשימות ארועים*' })
$selFound = ($sel.Count -gt 0)
Log ('selector opened once: ' + $sel.Count + ' -> ' + ($sel -join ' | '))
if(-not $selFound){ Log 'WARN: the selector was not visible to the enumeration - continuing on the calibrated index, the report title check after ENTER decides (this enumeration is unreliable: 0 windows were reported on runs that exported correctly)'; Save-Diag 'no_selector' }
Log-Focus 'selector-open'
1..20 | % { Send '{UP}' 60 }   # clamp at list top (item 0 = all events); 20 covers the 20-item list
if($down -gt 0){ 1..$down | % { Send '{DOWN}' 60 } }
Log-Focus ('after-down-' + $down)
Wait-Smart 1
Save-Diag ("sel_" + $Report)
# <<< EXITS-SELECTOR-OPEN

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
$rep = @(); $statusLine = @(); $texts2 = @()
# v64: the report window is allowed to render after the fixed 15 s wait. Poll the title (12 x 3 s)
# before refusing: a correct report that appears late is accepted, a wrong/absent one still stops
# the run at the gate below (exit 48) with nothing typed and nothing exported.
foreach($tpoll in 1..12){
  $texts2 = @(Get-NoaTexts $p.MainWindowHandle)
  $rep = @($texts2 | Where-Object { $_ -like '*רשימת ארועי*' })
  $statusLine = @($texts2 | Where-Object { $_ -like '*FNHELP*' })
  if($rep.Count -gt 0){ break }
  if($tpoll -lt 12){ Log ('title poll ' + $tpoll + '/12: no report window yet - waiting 3s (the report may still be rendering)'); Wait-Smart 3 }
}
Log ('report window: ' + ($rep -join ' | '))
Log ('status bar: ' + ($statusLine -join ' | '))
if($rep.Count -eq 0){ Log 'WARN: no report window title found after ENTER - the selection could not be verified (continuing)'; Save-Diag 'no_report' }
# >>> EXITS-TITLE-GATE
# v53 (owner 25/11/2026 "תקן"): NOA spells the all-events report 'כל הארועים' with one yod,
# while the map and the file name carry 'כל האירועים'. Accept both spellings so a correct
# report is never rejected by the selection gate.
if($Report -eq 'Exits'){
  # v60: the Exits report is exported only when its window title is EXACTLY the wanted report name.
  # No substring and no fuzzy match on this path: a look-alike report leaves $hitName empty and the
  # shared gate below stops the run with exit 48 - nothing is typed, nothing is exported.
  $hitName = @($rep | Where-Object { Test-NoaExitsTitleExact $_ $wantEvent })
} else {
$acceptedNames = switch($Report){ 'AllEvents' { @('כל האירועים','כל הארועים') } default { @($wantEvent) } }
$hitName = @($rep | Where-Object { $t = $_; @($acceptedNames | Where-Object { $t -like ('*' + $_ + '*') }).Count -gt 0 })
if($hitName.Count -eq 0 -and $wantEvent){ $hitName = @($rep | Where-Object { Test-TitleClose $_ $wantEvent }) }
}
if($hitName.Count -eq 0){ Log ("GATE: wrong report on screen - wanted '" + $wantEvent + "', got: " + ($rep -join ' | ') + ' (exit 48)'); Save-Diag 'wrong_report'; Close-Banner; Send-ExportLog; exit 48 }
# <<< EXITS-TITLE-GATE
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
New-Item -ItemType Directory -Force 'C:\AIShare\NOAShare\_robot_test' | Out-Null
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
# ---------------------------------------------------------------------------------------------
# v65 (09/12/2026, herd-export-parity-1209): STAGE 4 - real navigation to the herd-data screen and an
# EXACT-TITLE gate, before any refresh key or export key.
# Measured: on 155100 (09/12/2026 12:46) this branch exported a 4-row workbook because it assumed the
# herd-data screen was already on display. The herd-data screen is a NOA MDI child whose title is
# exactly the herd title (measured 320013 02/12/2026: inner=1 carrying that title), and the same string
# is row 1 of every genuine export. The herd screen is NOT one of the NOA reports: the 135-report index
# of 22/11/2026 contains no such report, so the reports-list route cannot reach it. The menu command is
# the route; the calibration probe confirms that command before this stage is trusted.
$herdTitle = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8) -join '')
# >>> herdnav-pure
function Get-NoaHerdScreenEntries($procObj, [string]$Want){
  # v65: every visible titled window of the NOA process (the v64 reader), reduced to its exact title
  # and compared for EXACT equality with the herd title. No substring and no fuzzy match: a look-alike
  # screen must never satisfy this gate.
  $hits = @()
  if(-not $Want){ return $hits }
  foreach($e in @(Get-NoaTexts ([IntPtr]$procObj.MainWindowHandle))){
    if((Get-NoaExactReportTitle $e) -eq $Want){ $hits += $e }
  }
  return $hits
}
function Select-NoaHerdMenuId($Items, [string]$Want){
  # v65: PURE decision - 'id|label|path' entries in, one command id out (0 = nothing may be posted).
  # An exact label match wins; with no exact match only a SINGLE label starting with the first two
  # words of the herd title is accepted. Anything ambiguous returns 0 and is only logged, so the
  # calibration run reveals the real path and no wrong command is ever posted.
  if(-not $Want){ return 0 }
  $words = @($Want -split ' ')
  $two = if($words.Count -ge 2){ ($words[0..1] -join ' ') } else { $Want }
  $exact = @(); $prefix = @()
  foreach($it in @($Items)){
    $parts = [string]$it -split '\|', 3
    if($parts.Count -lt 2){ continue }
    $id = 0
    if(-not [int]::TryParse($parts[0], [ref]$id)){ continue }
    if($id -le 0){ continue }
    $lb = ($parts[1] -replace '&', '').Trim()
    if($lb -eq $Want){ $exact += $id }
    elseif($lb.StartsWith($two)){ $prefix += $id }
  }
  if($exact.Count -eq 1){ Log 'herdnav: menu label matched the herd title exactly'; return $exact[0] }
  if($exact.Count -eq 0 -and $prefix.Count -eq 1){ Log 'herdnav: menu label matched the first two words of the herd title (unique)'; return $prefix[0] }
  Log ('herdnav: no unique menu command for the herd screen (exact=' + $exact.Count + ' prefix=' + $prefix.Count + ')')
  return 0
}
# <<< herdnav-pure
function Get-NoaHerdGridAreas($procObj, [string]$Want){
  # v65, read-only. The herd child's biggest report grid and the biggest grid of the whole frame. The
  # shared grid gate focuses the biggest pbdw of the frame, so if another child owns a bigger grid the
  # export would be taken from the wrong window - that case is refused instead of exported.
  $r = [pscustomobject]@{ Herd = [long]0; Global = [long]0; HerdHwnd = [IntPtr]::Zero }
  $main = [IntPtr]$procObj.MainWindowHandle
  foreach($h in @([BkNoaWin]::Children($main))){
    $cls = ''
    try { $cls = [BkNoaWin]::Cls($h) } catch {}
    if(-not $cls.StartsWith('FNWND')){ continue }
    $tx = ''
    try { $tx = [NOACore]::Text($h) } catch {}
    $isHerd = ((Get-NoaExactReportTitle ('x|' + $tx)) -eq $Want)
    foreach($g in @([BkNoaWin]::Children($h))){
      $gc = ''
      try { $gc = [BkNoaWin]::Cls($g) } catch {}
      if(-not $gc.StartsWith('pbdw')){ continue }
      $gr = ''
      try { $gr = [BkNoaWin]::Rect($g) } catch {}
      $w = 0; $hh = 0
      if($gr -match '^\-?\d+,\-?\d+ (\d+)x(\d+)$'){ $w = [int]$Matches[1]; $hh = [int]$Matches[2] }
      $area = [long]$w * [long]$hh
      if($area -gt $r.Global){ $r.Global = $area }
      if($isHerd -and $area -gt $r.Herd){ $r.Herd = $area; $r.HerdHwnd = $g }
    }
  }
  return $r
}
function Invoke-NoaHerdMenu($procObj, [string]$Want){
  # v65: reads the frame's own menu bar (label + command id, exactly as the NOA menu probe does) and
  # POSTS the WM_COMMAND of the herd item. Posting a command message types nothing, moves no cursor and
  # cannot reach another application. Which id may be posted is decided by the pure function above.
  if(-not ('HerdMenu' -as [type])){
    Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class HerdMenu {
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct MENUITEMINFO {
    public uint cbSize; public uint fMask; public uint fType; public uint fState; public uint wID;
    public IntPtr hSubMenu; public IntPtr hbmpChecked; public IntPtr hbmpUnchecked; public IntPtr dwItemData;
    public IntPtr dwTypeData; public uint cch; public IntPtr hbmpItem;
  }
  [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetSubMenu(IntPtr m, int pos);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr m);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuStringW(IntPtr m, uint item, StringBuilder s, int n, uint flag);
  [DllImport("user32.dll")] public static extern bool GetMenuItemInfoW(IntPtr m, uint item, bool byPos, ref MENUITEMINFO info);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  public static uint IdOf(IntPtr m, int pos){
    MENUITEMINFO mii = new MENUITEMINFO();
    mii.cbSize = (uint)Marshal.SizeOf(typeof(MENUITEMINFO));
    mii.fMask = 0x2;
    if(GetMenuItemInfoW(m, (uint)pos, true, ref mii)) return mii.wID;
    return 0;
  }
  public static string Label(IntPtr m, int pos){
    StringBuilder sb = new StringBuilder(512);
    GetMenuStringW(m, (uint)pos, sb, 512, 0x400);
    return sb.ToString();
  }
  public static List<string> Items(IntPtr frame){
    List<string> o = new List<string>();
    IntPtr bar = GetMenu(frame);
    if(bar == IntPtr.Zero){ o.Add('0|NO-WIN32-MENU|bar'); return o; }
    int n = GetMenuItemCount(bar);
    for(int i = 0; i < n; i++){
      IntPtr sub = GetSubMenu(bar, i);
      if(sub == IntPtr.Zero){ o.Add('0|' + Label(bar, i) + '|bar' + i); continue; }
      int m = GetMenuItemCount(sub);
      for(int j = 0; j < m; j++){
        o.Add(IdOf(sub, j).ToString() + '|' + Label(sub, j) + '|bar' + i + '/item' + j);
      }
    }
    return o;
  }
}
'@
  }
  $items = @([HerdMenu]::Items([IntPtr]$procObj.MainWindowHandle))
  foreach($it in $items){ Log ('herdnav: menu item ' + $it) }
  $id = Select-NoaHerdMenuId $items $Want
  if($id -le 0){ return 0 }
  Log ('herdnav: posting WM_COMMAND id=' + $id)
  if([HerdMenu]::PostMessage([IntPtr]$procObj.MainWindowHandle, 0x0111, [IntPtr][int]$id, [IntPtr]::Zero)){ return 1 }
  return 0
}
Set-Step 4 ((& $H @(0x05E0,0x05D9,0x05D5,0x05D5,0x05D8,0x0020,0x05DC,0x05D3,0x05D5,0x05D7,0x0020,0x05D4,0x05E2,0x05D3,0x05E8))) 40
Check-Human
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 400
Mark-Self
$herdHits = @(Get-NoaHerdScreenEntries $p $herdTitle)
if($herdHits.Count -gt 0){
  Log ('herdnav: the herd screen is already on display - no navigation needed (' + $herdHits[0] + ')')
} else {
  for($hn=1; $hn -le 3 -and $herdHits.Count -eq 0; $hn++){
    Check-Human
    Log ('herdnav: attempt ' + $hn + ' - the herd screen is not on display; posting its menu command')
    $posted = Invoke-NoaHerdMenu $p $herdTitle
    Log ('herdnav: attempt ' + $hn + ' - commands posted=' + $posted)
    if($posted -gt 0){ Wait-Smart 4 } else { Wait-Smart 2 }
    $herdHits = @(Get-NoaHerdScreenEntries $p $herdTitle)
    Log ('herdnav: attempt ' + $hn + ' - herd screen on display=' + ($herdHits.Count -gt 0))
  }
}
if($herdHits.Count -eq 0){
  Log ('herdnav: windows on screen were: ' + ((Get-NoaTexts ([IntPtr]$p.MainWindowHandle)) -join ' | '))
  Log 'herdnav: the expected herd screen is not on display - refusing to refresh or export (exit 44)'
  Save-Diag 'herd_no_screen'
  Close-Banner; Send-ExportLog; exit 44
}
Log ('herdnav: title gate passed - exact title [' + $herdTitle + ']')
Save-Diag 'herd_screen'
$areas = Get-NoaHerdGridAreas $p $herdTitle
Log ('herdnav: grid areas herd=' + $areas.Herd + ' frame=' + $areas.Global)
if($areas.Global -le 0){
  Log 'herdnav: no report grid is visible in the whole NOA frame - refusing to export (exit 43)'
  Save-Diag 'herd_no_grid'
  Close-Banner; Send-ExportLog; exit 43
}
if($areas.Herd -le 0){
  # IsWindowVisible on a pbdw is documented as unreliable, so a zero here is a warning, not a verdict:
  # the shared grid-focus gate below is the authority and it uses the same visibility test.
  Log 'herdnav: WARN the herd screen reported no visible grid of its own - the shared grid gate decides'
}
elseif($areas.Global -gt ($areas.Herd * 1.05)){
  Log 'herdnav: another window owns a bigger grid - the shared grid gate would focus it (exit 43)'
  Save-Diag 'herd_other_grid'
  Close-Banner; Send-ExportLog; exit 43
}
if(-not (Assert-NoaGridFocus $p 15)){
  Log 'herdnav: herd grid focus not confirmed - refusing to refresh or export (exit 43)'
  Save-Diag 'herd_no_grid_focus'
  Close-Banner; Send-ExportLog; exit 43
}
# ---------------------------------------------------------------------------------------------
# the refresh is part of stage 4 (open the report): the banner therefore counts 4,4,5,6,7 - the
# stage 4 that the herd branch never used is now the navigation stage the standard asks for.
Set-Step 4 ((& $H @(0x05DE,0x05E8,0x05E2,0x05E0,0x05DF,0x0020,0x05D3,0x05D5,0x05D7))) 40
Check-Human
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 400
Mark-Self
[W]::CtrlKey(0x52)          # Ctrl + physical R (VK_R), not keystrokes
Mark-Self
Start-Sleep -Milliseconds 300
Mark-Self
Log "HerdData: Ctrl+R sent as physical key (VK 0x52) - waiting 5s for refresh (v20 owner values)"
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

# cleanup: close leftover unsaved blank workbooks from previous runs
$wbWord = ([char[]](0x05D7,0x05D5,0x05D1,0x05E8,0x05EA) -join '')
Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $_.MainWindowTitle -match ("^(" + $wbWord + "|Book)\d+ - Excel") } | % { try { Stop-Process -Id $_.Id -Force } catch {} }
Wait-Smart 2
Mark-Self
Log "cleanup of old blank Excel workbooks done"

# v24 (22/11/2026): a leftover workbook from an earlier export was being taken as "the new export" -
# that is how this robot once saved a milk-review list under the all-events file name and reported success.
# Close leftover export workbooks first, and remember which workbooks already exist, so only a genuinely
# new one can ever be accepted below.
$hovName = ([char[]](0x05D7,0x05D5,0x05D1,0x05E8,0x05EA) -join '')
$wbsBefore = New-Object System.Collections.ArrayList
foreach($pr in @(Get-Process EXCEL -ErrorAction SilentlyContinue)){
  $a = Get-XlAppByPid $pr.Id
  if(-not $a){ continue }
  foreach($wb in @($a.Workbooks)){
    if($wb.Name -like ($hovName + '*') -or $wb.Name -like 'Book*'){
      try { $wb.Close($false); Log ("closed leftover workbook: " + $wb.Name) } catch {}
    } else {
      [void]$wbsBefore.Add($wb.Name)
    }
  }
  try { if($a.Workbooks.Count -eq 0){ $a.Quit() } } catch {}
}
Wait-Smart 2
$pidsBefore=@(Get-Process EXCEL -ErrorAction SilentlyContinue | % Id)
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
Log "export: Ctrl+E sent - waiting 4s for the dialog"
Wait-Smart 4
Check-Focus
Send ([string][char]0x05D0) 500      # '' = , the same confirm key the menu path uses
$ceOk = $false
for($k=1; $k -le 4 -and -not $ceOk; $k++){
  Wait-Smart 3
  if(@(Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $pidsPre -notcontains $_.Id }).Count -gt 0){ $ceOk = $true }
}
if($ceOk){ Log "export: Ctrl+E path opened Excel - skipping the Alt menu sequence"; $expOk = $true }
else { Log "export: Ctrl+E produced no Excel - falling back to the Alt,, sequence" }
for($try=1; $try -le 3 -and -not $expOk; $try++){
  if($try -gt 1){ Log "export keys: retry attempt $try"; Send '{ESC}' 300; Check-Focus }
  Send '%'; Start-Sleep -Milliseconds 300
  if(-not (Test-NoaFocus)){ Log "export keys: focus lost after Alt (attempt $try)"; continue }
  Send ([string][char]0x05E7); Start-Sleep -Milliseconds 300
  if(-not (Test-NoaFocus)){ Log "export keys: focus lost after key1 (attempt $try)"; continue }
  Send ([string][char]0x05E6); Start-Sleep -Milliseconds 300
  if(-not (Test-NoaFocus)){ Log "export keys: focus lost after key2 - dialog expected here (attempt $try)"; continue }
  Send ([string][char]0x05D0) 500
  Log "export keys: full sequence sent OK (attempt $try)"
  $expOk = $true
}
if(-not $expOk){ Abort-Run ("export keys failed: NOA focus could not be held for the menu sequence") }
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
# ---- v63: the MilkDaily short-report check (data-driven, not a lowered threshold) ----------------
# Reading is done cell by cell with Value2 on purpose: Value2 returns dates as Excel serials, so the
# result never depends on the farm's locale, on a display format, or on how the report was formatted.
function ConvertFrom-MilkDate($v){
  if($null -eq $v){ return $null }
  if($v -is [datetime]){ return ([datetime]$v).Date }
  if($v -is [double] -or $v -is [int] -or $v -is [long] -or $v -is [decimal]){
    $d = [double]$v
    if($d -ge 20000 -and $d -le 80000){ return [datetime]::FromOADate($d).Date }
    return $null
  }
  $s = ([string]$v).Trim()
  if(-not $s){ return $null }
  foreach($f in @('dd/MM/yyyy','dd/MM/yy','d/M/yyyy','d/M/yy','yyyy-MM-dd','dd-MM-yyyy')){
    $dd = [datetime]::MinValue
    if([datetime]::TryParseExact($s, $f, [Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$dd)){ return $dd.Date }
  }
  return $null
}

function Get-MilkWorkbookFacts($wb, $from, $to){
  $f = @{ HeaderOk = $false; HeaderRow = 0; DataRows = 0; MilkRows = 0; CowRows = 0;
          OutOfRange = 0; MinDate = $null; MaxDate = $null; Rows = 0; Cols = 0; Err = '' }
  $ws = $wb.Worksheets.Item(1)
  $used = $ws.UsedRange
  $f.Rows = [int]$used.Rows.Count
  $f.Cols = [int]$used.Columns.Count
  if($f.Rows -lt 2 -or $f.Cols -lt 3){ $f.Err = 'sheet_too_small'; return $f }
  $hdr = 0; $cDate = 0; $cCow = 0; $cMilk = 0; $cLact = 0; $cDim = 0
  $scan = [Math]::Min(6, $f.Rows)
  for($r=1; $r -le $scan; $r++){
    $cDate = 0; $cCow = 0; $cMilk = 0; $cLact = 0; $cDim = 0
    for($c=1; $c -le $f.Cols; $c++){
      $t = ([string]$used.Cells.Item($r,$c).Value2).Trim()
      if(-not $t){ continue }
      if($t -match 'זיהוי'){ $cCow = $c }
      elseif($t -match 'תאריך'){ $cDate = $c }
      elseif($t -match 'חלב'){ $cMilk = $c }
      elseif($t -match 'תחלובה'){ $cLact = $c }
      elseif($t -match 'ימים מהמלטה'){ $cDim = $c }
    }
    # the importer needs exactly these columns: cow, date, milk, plus lactation/DIM
    if($cCow -gt 0 -and $cDate -gt 0 -and $cMilk -gt 0 -and ($cLact -gt 0 -or $cDim -gt 0)){ $hdr = $r; break }
  }
  if($hdr -eq 0){ $f.Err = 'header_signature_not_found'; return $f }
  $f.HeaderRow = $hdr
  $f.HeaderOk = $true
  for($r=$hdr+1; $r -le $f.Rows; $r++){
    $d = ConvertFrom-MilkDate ($used.Cells.Item($r,$cDate).Value2)
    if($null -eq $d){ continue }
    $f.DataRows++
    if($null -eq $f.MinDate -or $d -lt $f.MinDate){ $f.MinDate = $d }
    if($null -eq $f.MaxDate -or $d -gt $f.MaxDate){ $f.MaxDate = $d }
    $cv = $used.Cells.Item($r,$cCow).Value2
    if($null -ne $cv -and ([string]$cv).Trim() -match '^\d+$'){ $f.CowRows++ }
    $mv = $used.Cells.Item($r,$cMilk).Value2
    if($null -ne $mv -and ([string]$mv).Trim() -ne '' -and ([string]$mv).Trim() -match '^-?[\d\.,]+$'){ $f.MilkRows++ }
    if($d -lt $from -or $d -gt $to){ $f.OutOfRange++ }
  }
  return $f
}

function Get-MilkShortReportVerdict($f, $from, $to){
  # '' = verified; anything else is the reason to keep the exit-4 rejection
  if(-not $f.HeaderOk){ return 'header_signature_not_found' }
  if($f.DataRows -le 0){ return 'no_data' }
  if($f.OutOfRange -gt 0){ return 'dates_outside_range' }
  if($f.MinDate -lt $from -or $f.MaxDate -gt $to){ return 'dates_outside_range' }
  if($f.MilkRows -lt [int][Math]::Ceiling($f.DataRows * 0.9)){ return 'milk_values_missing' }
  if($f.CowRows -lt $f.DataRows){ return 'cow_number_missing' }
  if($f.MaxDate -lt $to.AddDays(-7)){ return 'report_ends_early' }
  return ''
}

$minRows = if($Report -eq 'HerdData'){ 100 } elseif($Report -eq 'AllEvents'){ 2 } elseif($Report -eq 'ExportOnly'){
  # the report is already open on screen: skip navigation and go straight to the one export routine
  Set-Step 4 ((& $H @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D4))) 60
  Log 'ExportOnly: the report is already displayed - running the standard export stage'
}
elseif($Report -eq 'ReportsList' -or $Report -eq 'MilkDaily'){ 50 } elseif($Report -eq 'MilkMarketing'){ 5 } else { 1 }
$milkShortOk = $false
if($Report -eq 'MilkDaily' -and $rows -lt $minRows){
  $fromD = [datetime]::MinValue; $toD = [datetime]::MinValue
  $fromOk = [datetime]::TryParseExact($FromDigits, 'ddMMyy', [Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$fromD)
  $toOk = [datetime]::TryParseExact($ToDigits, 'ddMMyy', [Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$toD)
  if(-not ($fromOk -and $toOk)){
    Log "ERROR: MilkDaily short report without a usable -FromDigits/-ToDigits - cannot verify it, not saving"; Close-Banner; Send-ExportLog; exit 4
  }
  $facts = Get-MilkWorkbookFacts $xl $fromD $toD
  $verdict = Get-MilkShortReportVerdict $facts $fromD $toD
  $minTxt = '-'; $maxTxt = '-'
  if($facts.MinDate){ $minTxt = $facts.MinDate.ToString('yyyy-MM-dd') }
  if($facts.MaxDate){ $maxTxt = $facts.MaxDate.ToString('yyyy-MM-dd') }
  Log ("MilkDaily short report: rows=$rows header=$($facts.HeaderOk)@$($facts.HeaderRow) data=$($facts.DataRows) milk=$($facts.MilkRows) cows=$($facts.CowRows) dates=$minTxt..$maxTxt requested=" + $fromD.ToString('yyyy-MM-dd') + '..' + $toD.ToString('yyyy-MM-dd') + " verdict='$verdict'")
  if($verdict -eq ''){
    $milkShortOk = $true
    Log "MILK_SHORT_VERIFIED rows=$rows data=$($facts.DataRows) dates=$minTxt..$maxTxt - the workbook is the requested report over the requested range"
  } elseif($verdict -eq 'no_data'){
    # a correct report, correct range, zero milk rows: the range really holds no data. Nothing is saved.
    Log "MILK_EMPTY_VERIFIED rows=$rows header=$($facts.HeaderRow) dates=$minTxt..$maxTxt - correct report and range with zero milk rows; no file saved"
    $xl.Close($false)
    if(-not $shared){ try { $app.Quit() } catch {} }
    Send '{ESC}' 400
    Close-NoaWindows $p | Out-Null
    Close-Banner; Send-ExportLog; exit 0
  } else {
    Log "ERROR: MilkDaily short report rejected ($verdict) - not saving"
    $xl.Close($false)
    if(-not $shared){ try { $app.Quit() } catch {} }
    Close-Banner; Send-ExportLog; exit 4
  }
}
if($xl.Worksheets.Count -gt 3 -or ($rows -lt $minRows -and -not $milkShortOk)){ Log "ERROR: wrong workbook ($Report expected >= $minRows rows, got $rows), not saving"; Close-Banner; exit 4 }

if($Report -eq 'HerdData'){
  # v65 (09/12/2026): the workbook itself must prove it is the herd-data screen before anything is
  # saved. Measured shape of a genuine herd export (17/10 file, 22/11 base, 09/12 320013): A1 is the
  # herd title followed by ' - DD/MM/YYYY' and the sheet carries 22 columns. A workbook that is not
  # the herd screen stops here with the same exit code as the row gate (4) and is not saved.
  $a1 = ''
  try { $a1 = [string]$xl.Worksheets.Item(1).Range('A1').Value2 } catch { $a1 = '' }
  $a1n = ($a1 -replace '\s+', ' ').Trim()
  $cols = 0
  try { $cols = [int]$xl.Worksheets.Item(1).UsedRange.Columns.Count } catch { $cols = 0 }
  $found = ($a1n -like ($herdTitle + '*'))
  if(-not $found){
    # A1 can be unreadable when the title sits in a merged banner: scan the first six rows of the
    # first three columns before refusing, so a correct export is never rejected on A1 alone.
    for($r=1; $r -le 6 -and -not $found; $r++){
      for($c=1; $c -le 3 -and -not $found; $c++){
        $v = ''
        try { $v = [string]$xl.Worksheets.Item(1).Cells.Item($r, $c).Value2 } catch { $v = '' }
        $vn = ($v -replace '\s+', ' ').Trim()
        if($vn -like ($herdTitle + '*')){ $found = $true; Log ('HerdData content gate: title found at R' + $r + 'C' + $c) }
      }
    }
  }
  Log ("HerdData content gate: A1='" + $a1n + "' cols=" + $cols + ' titleFound=' + $found)
  if(-not $found){
    Log ("ERROR: wrong workbook (the herd-data title '" + $herdTitle + "' is not in the top rows) - not saving")
    Close-Banner; Send-ExportLog; exit 4
  }
  if($cols -lt 20){
    Log ("ERROR: wrong workbook (HerdData expected at least 20 columns, got " + $cols + ") - not saving")
    Close-Banner; Send-ExportLog; exit 4
  }
}

Mark-Self
Set-Step 7 ((& $H @(0x05E9,0x05D5,0x05DE,0x05E8,0x0020,0x05E7,0x05D5,0x05D1,0x05E5))) 5
$outDir = "C:\AIShare\NOAShare"
New-Item -ItemType Directory -Force $outDir | Out-Null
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
$full = Join-Path $outDir $name
$app.DisplayAlerts = $false
$xl.SaveAs($full, 51)      # 51 = xlsx
$xl.Close($false)
$app.DisplayAlerts = $true
if(-not $shared){ try { $app.Quit() } catch {} }   # v17: never close an Excel instance the owner had open
if(Test-Path $full){ Log "SAVED: $full ($((Get-Item $full).Length) bytes)" } else { Log "ERROR: file not saved"; Close-Banner; exit 3 }
if(@('VetVisits','VetVisitDetail','MilkReviews','MilkReviewDetail') -contains $Report){ Send '{ESC}' 300; Close-NoaWindows $p | Out-Null }   # leave NOA clean for the next stage
}
finally { Close-Banner }
Send-ExportLog   # v20.3: log tail also uploads after a SUCCESSFUL run (was abort-only)
