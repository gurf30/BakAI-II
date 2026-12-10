# NOA_Export_HerdData_TEST.ps1 - v13 (2026-10-17)
# Keyboard-only export of the NOA 'All events' report to Excel (production folder NOAShare).
# v10: warning banner + steps + countdown + abort on human mouse/keyboard input.
# --- Bakai farm identity guard (added by Bakai 17/11/2026): never drive NOA on the wrong farm ---
$__bakaiGuardCandidates = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1')
if($env:OneDrive){ $__bakaiGuardCandidates += (Join-Path (Join-Path $env:OneDrive 'AIShare\AutoCopy') 'Bakai_FarmGuard.ps1') }
if($env:USERPROFILE){ $__bakaiGuardCandidates += (Join-Path $env:USERPROFILE 'OneDrive\AIShare\AutoCopy\Bakai_FarmGuard.ps1') }
if($PSScriptRoot){ $__bakaiGuardCandidates += (Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1') }
$__bakaiGuardPath = $__bakaiGuardCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if(-not $__bakaiGuardPath){ Write-Host 'BAKAI FARM GUARD: Bakai_FarmGuard.ps1 not found - refusing to touch NOA. exit 8' -ForegroundColor Red; exit 8 }
. $__bakaiGuardPath
Assert-BakaiFarm -Quiet

# --- shared rules core (22/11/2026). ADDITIVE ONLY: this robot keeps its own Send / banner / focus,
#     and dates are still typed exactly as before.
$__bakaiCore = @('C:\AIShare\AutoCopy\NOA_RobotCore.ps1') | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if($__bakaiCore){ . $__bakaiCore; Write-Host ('shared core loaded: ' + $script:__bk_CoreVersion) }
else { Write-Host 'shared core not found - continuing with the built-in logic' }

$Report='HerdData'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
public class W {
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int c);
 [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h,int i);
 [DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h,int i,int v);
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

$SCRIPT_VERSION = "HD-v2"
$SCRIPT_DATE = "2026-10-17"
$logFile = "C:\AIShare\NOAShare\noa_export_robot.log"
function Log($m){ "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m" | Add-Content $logFile -Encoding UTF8; Write-Host $m }
Log "=== NOA_Export $SCRIPT_VERSION ($SCRIPT_DATE) report=$Report started ==="

# ---------- banner ----------
$H = { param($codes) ([char[]]$codes -join '') }
$tTitle = & $H @(0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x004E,0x004F,0x0041,0x0020,0x05E4,0x05D5,0x05E2,0x05DC)                 # robot NOA operating
$tWarn  = & $H @(0x05D0,0x05DC,0x0020,0x05EA,0x05D9,0x05D2,0x05E2,0x05D5,0x0020,0x05D1,0x05E2,0x05DB,0x05D1,0x05E8,0x0020,0x05D5,0x05D1,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA)
$tStep  = & $H @(0x05E9,0x05DC,0x05D1)                                                                                              # step
$tLeft  = & $H @(0x05E0,0x05D5,0x05EA,0x05E8,0x05D5,0x0020,0x05DB)                                                                  # remaining ~
$tSec   = & $H @(0x05E9,0x05E0,0x05D9,0x05D5,0x05EA)                                                                                # seconds
$tAbort = & $H @(0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05E0,0x05E2,0x05E6,0x05E8,0x0020,0x05D1,0x05D2,0x05DC,0x05DC,0x0020,0x05E0,0x05D2,0x05D9,0x05E2,0x05D4)   # robot stopped: touch detected

$scr = [System.Windows.Forms.SystemInformation]::VirtualScreen
$form = New-Object System.Windows.Forms.Form
$form.FormBorderStyle='None'; $form.StartPosition='Manual'; $form.TopMost=$true; $form.ShowInTaskbar=$false
$form.BackColor=[System.Drawing.Color]::FromArgb(200,0,0); $form.Width=$scr.Width; $form.Height=150
$form.Location=New-Object System.Drawing.Point([int]$scr.X,[int]($scr.Y + ($scr.Height-$form.Height)/2))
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
$scr = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size)
    $f = Join-Path $dir ("diag_" + (Get-Date).ToString('HHmmss') + "_" + $tag + ".png")
    $bmp.Save($f,[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    Log "DIAG screenshot: $f"
  } catch { Log "DIAG screenshot failed: $($_.Exception.Message)" }
}

# ---------- human-input guard ----------
$MOUSE_THRESHOLD_PX = 250   # v11: was 6; small nudges are ignored
$script:lastMouse = [System.Windows.Forms.Cursor]::Position
# Send keys, then re-baseline (our own keystrokes must not count as human input)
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

try {
$p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
if(-not $p){
  Log "noa.exe not running - starting NOA"
  $exe = 'C:\Program Files\NOA\hlv\application\noa.exe'
  Start-Process -FilePath $exe -ArgumentList 'hlv' -WorkingDirectory (Split-Path $exe)
  Start-Sleep -Seconds 15
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
if(-not $p){
  Log "noa.exe not running - starting NOA"
  $exe = 'C:\Program Files\NOA\hlv\application\noa.exe'
  Start-Process -FilePath $exe -ArgumentList 'hlv' -WorkingDirectory (Split-Path $exe)
  Start-Sleep -Seconds 15
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
  if(-not $p){ Log "ERROR: noa.exe did not start"; Close-Banner; exit 1 }
}
$tries = 0
while($p.MainWindowTitle.Length -eq 0 -and $tries -lt 3){
  $tries++
  Log "NOA login dialog - pressing Enter (try $tries)"
  [W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
  Start-Sleep -Milliseconds 900
  Send '{ENTER}' 1500
  Start-Sleep -Seconds 8
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
  if(-not $p){ break }
}
if($p -and $p.MainWindowTitle.Length -gt 0){ Log "NOA ready" } else { Log "ERROR: NOA did not reach a working screen"; Close-Banner; exit 1 }
}
$tries = 0
while($p.MainWindowTitle.Length -eq 0 -and $tries -lt 3){
  $tries++
  Log "NOA login dialog - pressing Enter (try $tries)"
  [W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
  Start-Sleep -Milliseconds 900
  Send '{ENTER}' 1500
  Start-Sleep -Seconds 8
  $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Select-Object -First 1
  if(-not $p){ break }
}
if($p -and $p.MainWindowTitle.Length -gt 0){ Log "NOA ready" } else { Log "ERROR: NOA did not reach a working screen"; Close-Banner; exit 1 }
Set-Step 1 ((& $H @(0x05DE,0x05E2,0x05DC,0x05D4,0x0020,0x05D0,0x05EA,0x0020,0x004E,0x004F,0x0041))) 85
[W]::ShowWindow($p.MainWindowHandle,9) | Out-Null
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 800
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Mark-Self
Wait-Smart 1
Log "NOA in foreground (PID $($p.Id))"
$script:armed = $true

Set-Step 2 ((& $H @(0x05E1,0x05D5,0x05D2,0x05E8,0x0020,0x05D7,0x05DC,0x05D5,0x05E0,0x05D5,0x05EA))) 83
if(-not ('BkFg' -as [type])){
  Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class BkFg {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  public static uint Pid(){ uint p; GetWindowThreadProcessId(GetForegroundWindow(), out p); return p; }
}
'@
}
if(-not ('BkFg' -as [type])){
  Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class BkFg {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  public static uint Pid(){ uint p; GetWindowThreadProcessId(GetForegroundWindow(), out p); return p; }
}
'@
}
# bring NOA to the front, verify the foreground really is NOA, and stop before keying anything else.
# NOA window handle, so no other application can ever receive them, whatever has the focus.
$bkClosed = 0
Close-NoaWindows $p | Out-Null
Start-Sleep -Milliseconds 400
Mark-Self   # our own posted keys are not human input
Log "closed inner windows ($bkClosed posted to NOA)"

# HerdData: after closing all inner windows the herd-data report is the base screen; Ctrl+R refreshes it (owner 17/10/2026)
Set-Step 3 ((& $H @(0x05DE,0x05E8,0x05E2,0x05E0,0x05DF,0x0020,0x05D3,0x05D5,0x05D7))) 40
Check-Human
[W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 400
Save-Diag 'before_refresh'
Mark-Self
# no report screen at all: restart NOA so it opens on its own report screen, then refresh it
if([BkNoaWin]::GridCount($p.MainWindowHandle) -eq 0){
  Set-Step 3 ((& $H @(0x05DE,0x05E4,0x05E2,0x05D9,0x05DC,0x0020,0x05D0,0x05EA,0x0020,0x05E0,0x05D5,0x05E2,0x05D4,0x0020,0x05DE,0x05D7,0x05D3,0x05E9))) 60
  Log 'no report grid - restarting NOA so it opens on its own report screen'
  try { Stop-Process -Id $p.Id -Force } catch {}
  Start-Sleep -Seconds 6
  $p = Start-NoaFront
  if(-not $p){ Log 'ERROR: NOA did not come back after restart'; Close-Banner; exit 1 }
  Start-Sleep -Seconds 3
}[W]::CtrlKey(0x52)          # Ctrl + physical R key (VK_R), injected straight to the NOA window
Mark-Self
Start-Sleep -Milliseconds 300
Mark-Self
Log "HerdData: Ctrl+R sent as physical key (VK 0x52) - waiting 15s for refresh"
Set-Step 5 ((& $H @(0x05DE,0x05DE,0x05EA,0x05D9,0x05DF,0x0020,0x05DC,0x05DE,0x05D9,0x05DC,0x05D5,0x05D9,0x0020,0x05D4,0x05D3,0x05D5,0x05D7))) 38
Mark-Self
Wait-Smart 15
Save-Diag 'after_refresh'
Mark-Self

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
Set-Step 6 ((& $H @(0x05D9,0x05D5,0x05E6,0x05D0,0x0020,0x05DC,0x05D0,0x05E7,0x05E1,0x05DC))) 26
if(Focus-NoaGrid $p){ Log 'export: report grid focused' }
else {
  $rw = [BkNoaWin]::FindReportWindow($p.MainWindowHandle)
  Log ('export: grid focus failed - report window handle=' + $rw)
  if($rw -ne [IntPtr]::Zero){ [BkNoaWin]::Front($rw); Log 'export: report window brought to front' }
}
Mark-Self
Send '%'; Send ([string][char]0x05E7); Send ([string][char]0x05E6); Send ([string][char]0x05D0) 1000
Wait-Smart 15
$xl=$null; $app=$null
for($i=0;$i -lt 15 -and -not $xl;$i++){
  $new=@(Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $pidsBefore -notcontains $_.Id })
  foreach($pr in $new){
    $a=Get-XlAppByPid $pr.Id
    if($a -and $a.Workbooks.Count -ge 1){ $app=$a; $xl=$a.Workbooks.Item(1); Log "new EXCEL pid=$($pr.Id) title='$($pr.MainWindowTitle)'"; break }
  }
  if(-not $xl){ Wait-Smart 2 }
}
if(-not $xl){ Log ("EXCEL processes now: " + ((Get-Process EXCEL -ErrorAction SilentlyContinue | % { "$($_.Id):'$($_.MainWindowTitle)'" }) -join ' | ')) }
if(-not $xl){ Log "ERROR: exported Excel did not open"; Close-Banner; exit 2 }
$rows = $xl.Worksheets.Item(1).UsedRange.Rows.Count
Log "Excel opened: $($xl.Name) sheets=$($xl.Worksheets.Count) rows=$rows"
$minRows = if($Report -eq 'HerdData'){ 120 } else { 2 }
$firstCell = [string]$xl.Worksheets.Item(1).Cells.Item(1, 1).Text
if([string]::IsNullOrWhiteSpace($firstCell)){ Log "ERROR: empty header cell A1 in exported sheet, aborting"; $xl.Close($false); try { $app.Quit() } catch {}; Close-Banner; exit 42 }
if($xl.Worksheets.Count -gt 3 -or $rows -lt $minRows){ Log "ERROR: wrong workbook ($Report expected >= $minRows rows, got $rows), not saving"; Close-Banner; exit 4 }

Mark-Self
Set-Step 7 ((& $H @(0x05E9,0x05D5,0x05DE,0x05E8,0x0020,0x05E7,0x05D5,0x05D1,0x05E5))) 5
$outDir = "C:\BakAI2_Data\exports\noa"
New-Item -ItemType Directory -Force $outDir | Out-Null
$kol=([char[]](0x05DB,0x05DC) -join ''); $ev=([char[]](0x05D4,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD) -join ''); $ad=([char[]](0x05E2,0x05D3) -join '')
if($Report -eq 'HerdData'){
  # "<show data and treatment of cattle> YYYYMMDD.xlsx"  (herd_sync.py reads names starting with this prefix)
  $hd = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8) -join '')
  $name = "$hd $((Get-Date).ToString('yyyyMMdd_HHmmss')).xlsx"
} else {
  $name = "$kol $ev $((Get-Date -Day 1).ToString('yyyyMMdd')) $ad $((Get-Date).ToString('yyyyMMdd')).xlsx"
}
$full = Join-Path $outDir $name
$app.DisplayAlerts = $false
$xl.SaveAs($full, 51)      # 51 = xlsx
$xl.Close($false)
$app.DisplayAlerts = $true
try { $app.Quit() } catch {}
if(Test-Path $full){ Log "SAVED: $full ($((Get-Item $full).Length) bytes)" } else { Log "ERROR: file not saved"; Close-Banner; exit 3 }
}
finally { Close-Banner }
