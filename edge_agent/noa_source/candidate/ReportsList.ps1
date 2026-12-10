# NOA_Export_AllEvents_TEST.ps1 - v21.0 (2026-10-31): NEW milk-review flow per owner 31/10/2026 - Report MilkReviews exports the milk-review LIST (ALT -> chet -> bet -> nun, then the standard export keys); Report MilkReviewDetail opens ALT -> chet -> bet -> dalet, picks report 9 in the summary-reports dialog, 2 TABs to the review-number box, types the review number and presses Show, then the standard export keys. Daily now exports the review list every run and, when the list content changed vs the stored sha256 marker, automatically fetches the newest review detail - no agent/AutoCopy coordination needed. Report MilkReviewProbe = one-time calibration screenshots. # NOA_Export_AllEvents_TEST.ps1 - v20.9 (2026-10-29): NEW report VetVisitDetail - exports the cow list of ONE planned doctor visit: reopen the planned-visits list (ALT,,,), select the row with arrows, then ALT,, to open the visit's cow list, then the standard export keys. Parameters -VisitRow (1-based row in the planned list, clamped from the top) and -VisitDate DDMMYYYY (goes into the file name so the auto-import guard can read it). Saves '  DDMMYYYY HHmm.xlsx' into NOAShare, which is exactly what Vet Visit Auto Import looks for. v20.8 (2026-10-29): NEW report VetVisits - the planned doctor visits list ('  ') exported at the END of the Daily sequence so the agent can detect a ready visit in NOA and ask for the visit detail export. Navigation per owner 29/10: ALT ->  ->  -> , then the standard export keys (Alt,,,). Empty list = soft exit 0 (no Excel appears, not an error), and the new file name deliberately does NOT contain ' ' so the vet-visit auto-import detector ignores it. v20.4 (2026-10-25): rolling 30-day export window replaces 1st-of-month (owner decision - self-healing across month rollovers). v20.2: process-aware focus - NOA export dialog is a separate window; focus valid on any NOA-process window, so the final  () reaches the dialog instead of aborting. v20.0: owner wait profile - close 3.2->2s, nav 6->4s, fill 60->15s, excel-open 15->5s, HerdData refresh 15->5s, export keys 2.2->1.7s (per-report total ~90s -> ~40s). v19.9: focus resilience - strong Restore-Focus (minimize+restore) everywhere; export menu sequence retried up to 3x with ESC cleanup (DiagTreat 20:53 aborted mid-export-keys when Excel stole focus). v19.8: Daily children got focus-aborts (exit 9) - parent now grants AllowSetForegroundWindow to each child; log tail auto-uploads for remote diagnosis. v19.7: adds Insem/Calvings/Abortions reports (DOWN 6/7/8) per owner request for full per-event details. v19.6: final calibration. v19.3 (2026-10-25): guard rework - keyboard tripwire removed (false aborts: browser/HID keystrokes elsewhere counted as human input); protection is now focus-based (Check-Focus before every Send, one re-focus attempt). v19 (2026-10-25): multi-report! new -Report types DiagTreat/Exits/DryOff (per-type event lists, DOWN-count config), ListProbe (one-time screenshots of the event-list selector for remote calibration), Daily (orchestrator: ListProbe once + AllEvents + HerdData + calibrated new reports, each as a child run). v18 (2026-10-20): longer patience - fill wait 30s->60s; unified 150s detection loop (new pid OR fresh 'hovrah' workbook in any Excel), instead of ~45s + one fallback pass. Night runs 19-20/10 failed 2x then succeeded warm.
# Keyboard-only export of the NOA 'All events' report to Excel (production folder NOAShare).
# v10: warning banner + steps + countdown + abort on human mouse/keyboard input.
param([ValidateSet('AllEvents','HerdData','DiagTreat','Exits','DryOff','Insem','Calvings','Abortions','VetVisits','VetVisitDetail','MilkReviews','MilkReviewDetail','MilkReviewProbe','ListProbe','ReportsList','Daily')][string]$Report='ReportsList',
  [string]$VisitRow = '',     # VetVisitDetail: 1-based row in the planned doctor-visits list
  [string]$VisitDate = '',    # VetVisitDetail: DDMMYYYY of the visit (file name for the auto-import guard)
  [string]$ReviewNo = '',     # MilkReviewDetail: review number to fetch; empty = top of the review-number list (newest)
  [string]$ShowKey = '{ENTER}'  # MilkReviewDetail: key that presses the Show button (calibrate with MilkReviewProbe)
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
Assert-BakaiFarm -Quiet

Add-Type -AssemblyName System.Windows.Forms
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
 [DllImport("user32.dll")] public static extern bool GetLastInputInfo(ref LII p);
 public static uint LastInput(){ LII l=new LII(); l.cbSize=(uint)Marshal.SizeOf(l); GetLastInputInfo(ref l); return l.dwTime; }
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

$SCRIPT_VERSION = "v21.0"
$SCRIPT_DATE = "2026-10-29"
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
$form = New-Object System.Windows.Forms.Form
$form.FormBorderStyle='None'; $form.StartPosition='Manual'; $form.TopMost=$true; $form.ShowInTaskbar=$false
$form.BackColor=[System.Drawing.Color]::FromArgb(200,0,0); $form.Width=$scr.Width; $form.Height=150
$form.Location=New-Object System.Drawing.Point(0,[int](($scr.Height-$form.Height)/2)); $form.RightToLeft='Yes'
$lbl1 = New-Object System.Windows.Forms.Label; $lbl1.ForeColor='White'; $lbl1.BackColor='Transparent'
$lbl1.Font=New-Object System.Drawing.Font('Segoe UI',26,[System.Drawing.FontStyle]::Bold)
$lbl1.AutoSize=$false; $lbl1.Width=$scr.Width; $lbl1.Height=60; $lbl1.Top=8; $lbl1.TextAlign='MiddleCenter'; $lbl1.Text="$tTitle - $tWarn"
$lbl2 = New-Object System.Windows.Forms.Label; $lbl2.ForeColor='White'; $lbl2.BackColor='Transparent'
$lbl2.Font=New-Object System.Drawing.Font('Segoe UI',20)
$lbl2.AutoSize=$false; $lbl2.Width=$scr.Width; $lbl2.Height=50; $lbl2.Top=75; $lbl2.TextAlign='MiddleCenter'
$form.Controls.Add($lbl1); $form.Controls.Add($lbl2)
$form.Show()
# make the banner click-through and non-activating (does not steal focus from NOA)
$ex = [W]::GetWindowLong($form.Handle,-20); [void][W]::SetWindowLong($form.Handle,-20,($ex -bor 0x08000000 -bor 0x80 -bor 0x20))
[System.Windows.Forms.Application]::DoEvents()

$TOTAL_STEPS = 7
$script:stepNo = 0; $script:stepName=''; $script:remainTotal = 90
function Set-Step($n,$name,$remain){ $script:stepNo=$n; $script:stepName=$name; $script:remainTotal=$remain; Show-Banner 0 }
function Show-Banner($stepLeft){
  $rem = [math]::Max(0,[int]($script:remainTotal - $stepLeft))
  $lbl2.Text = "$tStep $($script:stepNo)/$TOTAL_STEPS : $($script:stepName)     |     $tLeft $rem $tSec"
  [System.Windows.Forms.Application]::DoEvents()
}
function Close-Banner(){ try { $form.Close(); $form.Dispose() } catch {} }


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
$MOUSE_THRESHOLD_PX = 200   # v19.1 (owner 25/10 20:22): was 40 (v11: was 6); significantly less sensitive - only a real grab/move aborts the robot
$script:lastMouse = [System.Windows.Forms.Cursor]::Position
$script:lastInput = [W]::LastInput()
function Mark-Self(){ $script:lastMouse=[System.Windows.Forms.Cursor]::Position; $script:lastInput=[W]::LastInput() }
function Check-Human(){
  # v19.3: mouse only. The global keyboard tripwire was removed: GetLastInputInfo sees keystrokes in EVERY window
  # (owner messaging from a browser, phantom HID) and caused false aborts. Keyboard protection is now focus-based (Check-Focus).
  $m=[System.Windows.Forms.Cursor]::Position
  $moved = ([math]::Abs($m.X-$script:lastMouse.X) + [math]::Abs($m.Y-$script:lastMouse.Y)) -gt $MOUSE_THRESHOLD_PX
  if($moved){
    $dx = [math]::Abs($m.X-$script:lastMouse.X); $dy = [math]::Abs($m.Y-$script:lastMouse.Y)
    Abort-Run ("mouse moved dx=$dx dy=$dy px (threshold=$MOUSE_THRESHOLD_PX)")
  }
}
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
# v19.3: the real danger of typing elsewhere is that our SendKeys land in the wrong window. So before EVERY Send,
# verify the foreground window is still NOA; if not, re-focus once and only then abort if focus was really lost.
$script:FocusHwnd = [IntPtr]::Zero
function Test-NoaFocus(){
  # v20.2: focus is fine if the foreground window belongs to the NOA PROCESS - the export dialog
  # ("  ") is a SEPARATE window from the main one; comparing to the main hwnd alone
  # made the robot abort/ESC the dialog before the final  () key.
  if($script:FocusHwnd -eq [IntPtr]::Zero){ return $true }
  $fg = [W]::GetForegroundWindow()
  if($fg -eq $script:FocusHwnd){ return $true }
  $fgpid = [uint32]0
  [void][W]::GetWindowThreadProcessId($fg, [ref]$fgpid)
  return ($fgpid -eq $script:NOAPID -and $fgpid -ne 0)
}
function Restore-Focus(){
  # v19.9: strong re-activation - SetForegroundWindow alone is denied once another process took foreground;
  # minimize+restore the window re-establishes it reliably.
  $h = $script:FocusHwnd
  # v20.7: synthetic ALT keystroke - the standard bypass of the Windows foreground lock. The process that sent
  # the last input event gains SetForegroundWindow rights (night run 26/10 00:30 failed 16x without it:
  # a foreign window held the foreground and the hidden AutoCopy child was denied).
  [W]::keybd_event(0x12, 0x38, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60
  [W]::keybd_event(0x12, 0x38, 2, [UIntPtr]::Zero); Start-Sleep -Milliseconds 100
  [void][W]::ShowWindow($h, 6); Start-Sleep -Milliseconds 200
  [void][W]::ShowWindow($h, 9); Start-Sleep -Milliseconds 200
  [void][W]::SetForegroundWindow($h); Start-Sleep -Milliseconds 250
  return (Test-NoaFocus)
}
function Check-Focus(){
  if(Test-NoaFocus){ return }
  $fg = [W]::GetForegroundWindow()
  Log "focus left NOA (fg=$fg) - strong re-focus (v19.9)"
  Mark-Self
  if(Restore-Focus){ return }
  Start-Sleep -Milliseconds 400
  if(Restore-Focus){ Log "re-focus OK on 2nd attempt"; return }
  Abort-Run ("NOA lost keyboard focus (expected $($script:FocusHwnd), foreground $fg) - re-focus failed twice")
}
# Send keys, then re-baseline (our own keystrokes must not count as human input)
function Send($keys,$ms=400){
  Check-Human
  Check-Focus
  [System.Windows.Forms.SendKeys]::SendWait($keys)
  Mark-Self
  Wait-Smart ($ms/1000.0)
}
# Wait with banner countdown and human-input check every 200ms
function Wait-Smart($sec){
  $end=(Get-Date).AddSeconds($sec); $start=Get-Date
  while((Get-Date) -lt $end){
    Start-Sleep -Milliseconds 200
    Show-Banner ((Get-Date)-$start).TotalSeconds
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
$script:lastInput = [W]::LastInput()

try {
Set-Step 1 ((& $H @(0x05DE,0x05E2,0x05DC,0x05D4,0x0020,0x05D0,0x05EA,0x0020,0x004E,0x004F,0x0041))) 85
$NOA_EXE = "C:\Program Files\NOA\hlv\application\noa.exe"
$p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
if(-not $p){
  Log "noa.exe not running - launching NOA with parameter HLV"
  try { Start-Process -FilePath $NOA_EXE -ArgumentList 'HLV' -WorkingDirectory (Split-Path $NOA_EXE) } catch { Log "ERROR: cannot start noa.exe: $($_.Exception.Message)"; Close-Banner; exit 1 }
  Wait-Smart 3
  Send '{TAB}' 400
  Send ([string][char]0x05D0) 400
  Log "launch dialog: Tab + aleph sent - waiting 10s for NOA to open"
  Wait-Smart 10
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
  if(-not $p){
    Log "noa.exe still not visible - trying Enter as fallback"
    Send '{ENTER}' 400
    Wait-Smart 8
    $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
  }
  if(-not $p){ Log "ERROR: noa.exe failed to launch"; Close-Banner; exit 1 }
  Log "NOA launched successfully (PID $($p.Id))"
}
[W]::ShowWindow($p.MainWindowHandle,9) | Out-Null
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 800
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Mark-Self
$script:FocusHwnd = $p.MainWindowHandle
$script:NOAPID = [uint32]$p.Id
# v20.5: explicit lock-screen detection - a locked workstation blocks all focus/keys; report it clearly, not as a focus failure
$dt = [W]::OpenInputDesktop(0, $false, 0)
if($dt -eq [IntPtr]::Zero){ Log "ABORTED: workstation is LOCKED - unlock the PC (display can stay off); NOA export needs an interactive desktop"
  Set-Content -Path "C:\AIShare\NOAShare\_locked_flag.txt" -Value (Get-Date -Format yyyy-MM-dd) -Encoding ASCII   # v20.6: OnUnlock wrapper offers a rerun when the user unlocks
  Close-Banner; Send-ExportLog; exit 10 }
[void][W]::CloseDesktop($dt)   # v20.2: NOA windows = main window + its dialogs (export dialog is a separate window of the same process)
Wait-Smart 1
Log "NOA in foreground (PID $($p.Id))"

Set-Step 2 ((& $H @(0x05E1,0x05D5,0x05D2,0x05E8,0x0020,0x05D7,0x05DC,0x05D5,0x05E0,0x05D5,0x05EA))) 83
1..8 | % { Send '^{F4}' 250 }
Log "closed inner windows (8 x Ctrl+F4)"

if(@('AllEvents','DiagTreat','Exits','DryOff','Insem','Calvings','Abortions') -contains $Report){
$down = $ReportDown[$Report]
if($down -lt 0){ Log "ERROR: report $Report has no calibrated DOWN count yet"; Close-Banner; exit 6 }
$from = (Get-Date).AddDays(-30).ToString('ddMMyy')   # v20.4: rolling 30-day window (was 1st of month - self-healing across month rollovers)
$to   = (Get-Date).ToString('ddMMyy')

Set-Step 3 ((& $H @(0x05E4,0x05D5,0x05EA,0x05D7,0x0020,0x05D3,0x05D5,0x05D7,0x0020,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD))) 80
Send '%' 300; Send ([string][char]0x05E2) 300; Send ([string][char]0x05E9) 700
1..3 | % { Send '{TAB}' 120 }
1..20 | % { Send '{UP}' 60 }   # clamp at list top (item 0 = all events); 20 covers the 20-item list
if($down -gt 0){ 1..$down | % { Send '{DOWN}' 60 } }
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
1..3 | % { Send '^{F4}' 300 }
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
# v21.0 (owner 31/10/2026): ALT -> chet -> bet -> dalet opens '  '; report 9 =
# '    '. Clamp to the top of the report list, DOWN x8 to item 9,
# 2 TABs reach the review-number box (owner), type the number, then the Show button.
Set-Step 3 ((& $H @(0x05D1,0x05E7,0x05D5,0x05E8,0x05EA,0x0020,0x05D7,0x05DC,0x05D1,0x0020,0x05DE,0x05E1,0x05D5,0x05DE,0x05DB,0x05EA))) 80
Send '%' 350
if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviewDetail: focus lost after Alt' }
Send ([string][char]0x05D7) 350
if(-not (Test-NoaFocus)){ Abort-Run 'MilkReviewDetail: focus lost after chet' }
Send ([string][char]0x05D1) 300
Send ([string][char]0x05D3) 900
Wait-Smart 2
Mark-Self
Save-Diag 'milkdetail_dialog'
1..25 | % { Send '{UP}' 60 }                 # clamp at the top of the report list (13 known reports)
1..8  | % { Send '{DOWN}' 80 }               # item 9 = previous milk-review data
Wait-Smart 1
Mark-Self
Save-Diag 'milkdetail_item9'
Send '{TAB}' 300
Send '{TAB}' 300
if($ReviewNo -ne ''){ Send $ReviewNo 400 }
Wait-Smart 1
Mark-Self
Save-Diag 'milkdetail_reviewno'
Send $ShowKey 600
Log "MilkReviewDetail: Show sent ($ShowKey) - waiting 8s for the report"
Set-Step 4 ((& $H @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05D9,0x05E6,0x05D9,0x05E8,0x05EA,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 60
Wait-Smart 8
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
1..3 | % { Send '^{F4}' 300 }
Close-Banner
exit 0
}
elseif($Report -eq 'ReportsList'){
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
  Send '%' 350
  if(-not (Test-NoaFocus)){ Log "reportslist: focus lost after Alt (attempt $t)"; continue }
  Send ([string][char]0x05D6) 450
  Send ([string][char]0x05E8) 1200
  Wait-Smart 4
  if([RW]::CountBig($p.MainWindowHandle,800,500) -gt 0){ $opened = $true }
  Log "reportslist: navigation attempt $t - list window open = $opened"
}
if(-not $opened){ Log "ERROR: reports list window did not open (ALT zayin resh)"; Close-Banner; Send-ExportLog; exit 8 }
Mark-Self
Save-Diag 'reportslist_open'
Wait-Smart 2
}
else {
# HerdData: after closing all inner windows the herd-data report is the base screen; Ctrl+R refreshes it (owner 17/10/2026)
Set-Step 3 ((& $H @(0x05DE,0x05E8,0x05E2,0x05E0,0x05DF,0x0020,0x05D3,0x05D5,0x05D7))) 40
Check-Human
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 400
Mark-Self
[W]::CtrlKey(0x52)          # Ctrl + physical R (VK_R), not SendKeys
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

$pidsBefore=@(Get-Process EXCEL -ErrorAction SilentlyContinue | % Id)
Log "EXCEL processes before export: $($pidsBefore.Count)"
Set-Step 6 ((& $H @(0x05D9,0x05D5,0x05E6,0x05D0,0x0020,0x05DC,0x05D0,0x05E7,0x05E1,0x05DC))) 160
# v19.9: focus can be stolen silently during the 60s fill wait (not monitored there) - re-check + strong restore now,
# then send the export menu sequence with retry: if focus leaves mid-menu, ESC closes any half-open NOA menu, re-focus, restart the sequence.
Check-Focus
$expOk = $false
# v22 (owner 15/11/2026): try Ctrl+E first - a single chord instead of Alt,,. The dialog is then
# confirmed with '' exactly as before. If no new Excel appears the proven menu path below still runs.
$pidsPre = @(Get-Process EXCEL -ErrorAction SilentlyContinue | % Id)
[W]::keybd_event(0x11,0x1D,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 90
[W]::keybd_event(0x45,0,0,[UIntPtr]::Zero);     Start-Sleep -Milliseconds 90
[W]::keybd_event(0x45,0,2,[UIntPtr]::Zero);     Start-Sleep -Milliseconds 90
[W]::keybd_event(0x11,0x1D,2,[UIntPtr]::Zero)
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
        if($wb.Name -like ($hov + '*') -and -not $wb.ReadOnly){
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
  Log "$Report : no Excel workbook appeared - the list is empty (soft OK)"
  Send '{ESC}' 400
  1..2 | % { Send '^{F4}' 300 }
  Close-Banner; Send-ExportLog; exit 0
}
if(-not $xl){ Log "ERROR: exported Excel did not open"; Close-Banner; exit 2 }
$rows = $xl.Worksheets.Item(1).UsedRange.Rows.Count
Log "Excel opened: $($xl.Name) sheets=$($xl.Worksheets.Count) rows=$rows"
$minRows = if($Report -eq 'HerdData'){ 100 } elseif($Report -eq 'AllEvents'){ 2 } elseif($Report -eq 'ReportsList'){ 50 } else { 1 }
if($xl.Worksheets.Count -gt 3 -or $rows -lt $minRows){ Log "ERROR: wrong workbook ($Report expected >= $minRows rows, got $rows), not saving"; Close-Banner; exit 4 }

Mark-Self
Set-Step 7 ((& $H @(0x05E9,0x05D5,0x05DE,0x05E8,0x0020,0x05E7,0x05D5,0x05D1,0x05E5))) 5
$outDir = "C:\AIShare\NOAShare"
New-Item -ItemType Directory -Force $outDir | Out-Null
$kol=([char[]](0x05DB,0x05DC) -join ''); $ev=([char[]](0x05D4,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD) -join ''); $ad=([char[]](0x05E2,0x05D3) -join '')
if($Report -eq 'HerdData'){
  # "<show data and treatment of cattle> YYYYMMDD.xlsx"  (herd_sync.py reads names starting with this prefix)
  $hd = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8) -join '')
  $name = "$hd $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'AllEvents') {
  $name = "$kol $ev $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'DiagTreat') {
  $abch = & $H @(0x05D0,0x05D1,0x05D7,0x05E0,0x05D5,0x05EA,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x05D9,0x05DD)
  $name = "$abch $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'Exits') {
  $yetz = & $H @(0x05D9,0x05E6,0x05D9,0x05D0,0x05D5,0x05EA)
  $name = "$yetz $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'Insem') {
  $hz = & $H @(0x05D4,0x05D6,0x05E8,0x05E2,0x05D5,0x05EA)
  $name = "$hz $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'Calvings') {
  $mlt = & $H @(0x05D4,0x05DE,0x05DC,0x05D8,0x05D5,0x05EA)
  $name = "$mlt $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
} elseif($Report -eq 'Abortions') {
  $apl = & $H @(0x05D4,0x05E4,0x05DC,0x05D5,0x05EA)
  $name = "$apl $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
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
  $name = "$yvus $((Get-Date).AddDays(-30).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
}
$full = Join-Path $outDir $name
$app.DisplayAlerts = $false
$xl.SaveAs($full, 51)      # 51 = xlsx
$xl.Close($false)
$app.DisplayAlerts = $true
if(-not $shared){ try { $app.Quit() } catch {} }   # v17: never close an Excel instance the owner had open
if(Test-Path $full){ Log "SAVED: $full ($((Get-Item $full).Length) bytes)" } else { Log "ERROR: file not saved"; Close-Banner; exit 3 }
if(@('VetVisits','VetVisitDetail','MilkReviews','MilkReviewDetail') -contains $Report){ Send '{ESC}' 300; 1..3 | % { Send '^{F4}' 300 } }   # leave NOA clean for the next stage
}
finally { Close-Banner }
Send-ExportLog   # v20.3: log tail also uploads after a SUCCESSFUL run (was abort-only)
